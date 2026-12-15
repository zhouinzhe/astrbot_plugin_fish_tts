"""语音记忆的生命周期和引用上下文；只把说明附加到本轮临时消息。"""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

import astrbot.api.message_components as Comp
from astrbot.api import logger
from astrbot.api.agents import TextPart

from .messages import chat_key
from .voice_memory import VoiceMemory

if TYPE_CHECKING:
    from .settings import Settings

_SAVE_DELAY = 3.0
_SPACES = re.compile(r"\s+")
_UNSURE = (
    "（系统补充：用户这条消息引用的是你之前发出的一条语音，但没能确定是哪一条。"
    "可能的语音（由旧到新）：\n{list}\n请结合上下文判断，不要编造语音里没有的内容。）"
)
_UNKNOWN = (
    "（系统补充：用户这条消息引用的是你之前发出的一条语音，但这条语音的内容没有被记录下来。"
    "请不要凭空猜测它说了什么，需要的话可以问用户。）"
)


def _clean_id(value) -> str:
    text = str(value or "").strip()
    return "" if text in ("0", "None") else text


def _shorten(text: str) -> str:
    text = _SPACES.sub(" ", text).strip()
    return text if len(text) <= 300 else text[:300] + "…"


def _ago(seconds: float) -> str:
    if seconds < 45:
        return "刚刚"
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} 分钟前"
    if seconds < 86400:
        return f"{round(seconds / 3600)} 小时前"
    return f"{round(seconds / 86400)} 天前"


def _fmt_list(records) -> str:
    now = time.time()
    return "\n".join(f"- {_ago(now - r.ts)}：「{_shorten(r.text)}」" for r in records)


def _quote_text(req, reply, chain) -> str | None:
    quoted = "".join(c.text or "" for c in chain if isinstance(c, Comp.Plain)).strip()
    quoted = quoted or str(getattr(reply, "message_str", "") or "")
    key = _SPACES.sub("", quoted)[:24]
    texts = [
        req.prompt,
        req.system_prompt,
        *(getattr(p, "text", None) for p in req.extra_user_content_parts),
    ]
    if not key or any(key in _SPACES.sub("", t) for t in texts if isinstance(t, str)):
        return None
    return (
        f"（系统补充：用户这条消息引用的是你之前发出的这句话：「{_shorten(quoted)}」）"
    )


async def _get_msg(event, mid: str) -> dict:
    call = getattr(getattr(event, "bot", None), "call_action", None)
    if not callable(call):
        return {}
    try:
        value = int(mid) if mid.lstrip("-").isdigit() else mid
        data = await asyncio.wait_for(call("get_msg", message_id=value), 5.0)
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001 - 外部平台接口失败时不影响对话
        logger.debug(f"[fish_tts] get_msg 失败: {exc}")
        return {}


class MemoryContext:
    def __init__(self, path: Path | None, cfg: Settings):
        self.memory = VoiceMemory(path)
        self._loaded = False
        self._closed = False
        self._persist = False
        self._generation = 0
        self._timer: asyncio.TimerHandle | None = None
        self._saving: asyncio.Task | None = None
        self.configure(cfg)

    def configure(self, cfg: Settings) -> None:
        self._cfg = cfg
        self._persist = bool(cfg.memory and cfg.memory_persist and self.memory.path)
        if not self._persist:
            self._generation += 1
            self._cancel_timer()
        elif not self._loaded:
            try:
                self.memory.load(merge=self.memory.dirty)
                self._loaded = True
            except OSError as exc:
                self._persist = False  # 暂时无法读取旧文件时，不能用空白记录覆盖它
                logger.warning(f"[fish_tts] 读取语音记录失败，暂不保存: {exc}")
        self.memory.prune(cfg.memory_size, cfg.memory_keep_hours * 3600)
        self._schedule()

    def remember(self, chat: str, text: str) -> None:
        cfg = self._cfg
        if self._closed or not cfg.memory:
            return
        self.memory.add(
            chat,
            text,
            per_chat=cfg.memory_size,
            persistent=self._persist,
        )
        self._schedule()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _schedule(self) -> None:
        if self._closed or not self._persist or not self.memory.dirty or self._timer:
            return
        if self._saving and not self._saving.done():
            return  # 进行中的写入完成后会再次检查 dirty
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # 同步初始化时可能尚无事件循环，稍后在 remember / close 时写回
        self._timer = loop.call_later(_SAVE_DELAY, self._start_save)

    def _start_save(self) -> None:
        self._timer = None
        self._saving = asyncio.create_task(self._flush())

    async def _flush(self) -> None:
        path = self.memory.path
        while path and self._persist and self.memory.dirty:
            generation = self._generation
            snapshot = self.memory.snapshot()
            self.memory.dirty = False
            try:
                # 线程写临时文件，回到事件循环后再原子提交。停用和重启期间的旧快照不可提交。
                tmp = await asyncio.to_thread(VoiceMemory.stage, path, snapshot)
                try:
                    if self._persist and generation == self._generation:
                        tmp.replace(path)
                    else:
                        self.memory.dirty = True
                finally:
                    tmp.unlink(missing_ok=True)
            except (OSError, ValueError) as exc:
                self.memory.dirty = True
                logger.warning(f"[fish_tts] 保存语音记录失败，下次再试: {exc}")
                return

    async def close(self) -> None:
        self._closed = True
        self._cancel_timer()
        if self._saving:
            await self._saving
        await self._flush()

    async def inject(self, event, req) -> None:
        cfg = self._cfg
        if self._closed or not cfg.memory:
            return
        try:
            chat = chat_key(event)
            note = (
                await self._quote_note(event, req, chat, cfg)
                if cfg.inject_quote
                else None
            )
            if self._closed or self._cfg is not cfg:
                return
            if not note and cfg.recent_mode != "off":
                text = (event.message_str or "").lower()
                if cfg.recent_mode == "keywords" and not any(
                    k.lower() in text for k in cfg.recent_keywords
                ):
                    return
                recent = self.memory.recent(
                    chat, cfg.recent_count, cfg.recent_minutes * 60
                )
                if recent:
                    note = cfg.recent_note.replace("{list}", _fmt_list(recent))
            parts = req.extra_user_content_parts
            if note and not any(getattr(p, "text", None) == note for p in parts):
                parts.append(TextPart(text=note).mark_as_temp())
        except Exception as exc:  # noqa: BLE001 - 上下文是可选的
            logger.warning(f"[fish_tts] 补充语音上下文失败（已忽略）: {exc}")

    async def _quote_note(self, event, req, chat: str, cfg: Settings) -> str | None:
        components = event.message_obj.message or []
        reply = next((c for c in components if isinstance(c, Comp.Reply)), None)
        if reply is None:
            return None
        mid = _clean_id(getattr(reply, "id", None))
        self_id = _clean_id(event.get_self_id())
        sender = _clean_id(getattr(reply, "sender_id", None))
        if sender and self_id and sender != self_id:
            return None
        if mid:
            hit = self.memory.find(chat, msg_id=mid)
            if hit.kind == "id":
                return cfg.quote_note.replace("{text}", hit.record.text)

        chain = getattr(reply, "chain", None) or []
        voice = any(isinstance(c, Comp.Record) for c in chain)
        if chain and not voice:
            return (
                _quote_text(req, reply, chain)
                if self_id and sender == self_id
                else None
            )

        # OneBot 的 Reply.time 不一定是原消息的发送时间，优先反查。
        if event.get_platform_name() == "aiocqhttp":
            info = await _get_msg(event, mid) if mid else {}
            if self._closed or self._cfg is not cfg:
                return None
            author = info.get("sender")
            uid = author.get("user_id") if isinstance(author, dict) else None
            sender = _clean_id(uid or info.get("user_id")) or sender
            raw_ts = info.get("time")
            body = info.get("message")
            if isinstance(body, list):
                voice = voice or any(
                    isinstance(s, dict) and s.get("type") == "record" for s in body
                )
            else:
                voice = voice or "[CQ:record" in str(body or "")
        else:
            raw_ts = getattr(reply, "time", None)
        if not self_id or sender != self_id or not voice:
            return None
        ts = float(raw_ts) if isinstance(raw_ts, (float, int)) and raw_ts > 0 else None
        match = self.memory.find(chat, msg_id=mid, ts=ts, tolerance=cfg.match_tolerance)
        if match.kind in ("id", "time"):
            if match.kind == "time" and mid:
                self.memory.bind(match.record, mid)
                self._schedule()
            return cfg.quote_note.replace("{text}", match.record.text)
        candidates = []
        if match.kind == "ambiguous":
            candidates = sorted(match.candidates, key=lambda r: r.ts)[
                -cfg.recent_count :
            ]
        elif ts is None:
            candidates = self.memory.recent(chat, cfg.recent_count, float("inf"))
        if candidates:
            return _UNSURE.replace("{list}", _fmt_list(candidates))
        return _UNKNOWN
