"""适配 AstrBot 内置 send_message_to_user；状态随事件释放。"""

import json
from dataclasses import dataclass

import astrbot.api.message_components as Comp

from . import emotion
from .messages import target_chat
from .speech import Delivery, finish

TOOL = "send_message_to_user"
_PENDING = "_fish_tts_tool_pending"


@dataclass
class Pending:
    args: dict
    original: object
    delivery: Delivery | None
    chat: str


def _clean(messages, cfg):
    if not cfg.emotion or not cfg.strip_tags_in_text:
        return messages
    cleaned = []
    for item in messages:
        if item.get("type") == "plain" and isinstance(item.get("text"), str):
            text = emotion.strip_outside_code(item["text"], cfg.emotion)
            if not text.strip():
                continue
            item = {**item, "text": text}
        cleaned.append(item)
    # 框架不允许空 messages。不能把无效工具参数写回给模型。
    return cleaned or messages


async def prepare(event, args, cfg, speech, platform_type=None):
    if not isinstance(args, dict):
        return
    original = messages = args.get("messages")
    if isinstance(messages, str):
        try:
            messages = json.loads(messages)
        except ValueError:
            return
    if (
        not isinstance(messages, list)
        or not messages
        or not all(isinstance(m, dict) for m in messages)
    ):
        return
    origin = str(event.unified_msg_origin)
    session = str(args.get("session") or origin).strip()
    if ":" not in session and origin.count(":") >= 2:
        session = ":".join([*origin.split(":", 2)[:2], session])
    if cfg.skip_platforms:
        skipped = {p.casefold() for p in cfg.skip_platforms}
        target_pid = session.split(":", 1)[0]
        target_pname = ""
        ev_pid_fn = getattr(event, "get_platform_id", None)
        ev_pname_fn = getattr(event, "get_platform_name", None)
        ev_pid = str(ev_pid_fn() or "") if callable(ev_pid_fn) else ""
        if (
            ev_pid
            and target_pid.casefold() == ev_pid.casefold()
            and callable(ev_pname_fn)
        ):
            target_pname = str(ev_pname_fn() or "")
        elif callable(platform_type):
            target_pname = str(platform_type(target_pid) or "")
        if target_pid.casefold() in skipped or (
            target_pname and target_pname.casefold() in skipped
        ):
            return
    chat = target_chat(event, session)
    delivery = None
    if chat and all(
        m.get("type") == "plain" and isinstance(m.get("text"), str) for m in messages
    ):
        chain = [Comp.Plain(text=m["text"]) for m in messages]
        delivery = await speech.convert(event, chain, session, cfg)
    if delivery:
        new = [{"type": "record", "path": delivery.path}]
        if delivery.follow_up:
            new.append({"type": "plain", "text": delivery.follow_up})
    else:
        # 工具钩子没有跳过执行的返回值。重复时只回退为原文字，不触发二次合成。
        new = _clean(messages, cfg)
        if new == original:
            return
    pending = event.get_extra(_PENDING) or []
    pending.append(Pending(args, original, delivery or None, chat))
    event.set_extra(_PENDING, pending)
    args["messages"] = new


def restore(event, args, result, memory):
    pending = event.get_extra(_PENDING)
    if not pending:
        return
    # 框架有时把工具参数浅拷贝后交给执行器；只还原确实改动过的对象。
    hit = next((p for p in pending if p.args is args), None)
    if not hit and isinstance(args, dict):
        hit = next(
            (
                p
                for p in pending
                if p.original == args.get("messages")
                and p.args.get("session") == args.get("session")
            ),
            None,
        )
    if not hit:
        return
    pending.remove(hit)
    hit.args["messages"] = hit.original
    if not hit.delivery:
        return
    # AstrBot 4.30 对发送失败也可能返回正常的文本工具结果。
    content = getattr(result, "content", ()) or ()
    text = (
        result
        if isinstance(result, str)
        else "\n".join(getattr(c, "text", "") or "" for c in content)
    )
    if text.startswith("Message prepared for session "):
        return  # 尚待上游交付，文件由临时目录延迟清理
    sent = not getattr(result, "isError", False) and text.startswith(
        "Message sent to session "
    )
    finish(event, hit.delivery, sent, memory, hit.chat)
