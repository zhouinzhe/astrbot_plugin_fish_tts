"""Fish TTS：只在入口注册 AstrBot 钩子，具体逻辑由各模块负责。"""

import inspect
import re
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star
from astrbot.api.util import get_astrbot_data_path

from . import messages, proactive
from .console_api import Console
from .fish_client import FishTTS
from .memory_context import MemoryContext
from .settings import PLUGIN_NAME, build_settings
from .speech import Speech, finish
from .voice_library import VoiceLibrary

_PENDING = "_fish_tts_reply_pending"
_MAX_RECENT_CHATS = 40


def _user_agent():
    text = Path(__file__).with_name("metadata.yaml").read_text(encoding="utf-8")
    match = re.search(r'^version:\s*["\']?([^"\'\s]+)', text, re.MULTILINE)
    return f"{PLUGIN_NAME}/{match[1]}" if match else PLUGIN_NAME


async def _maybe_await(value):
    return await value if inspect.isawaitable(value) else value


class FishTTSPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        root = Path(get_astrbot_data_path())
        data = root / "plugin_data" / PLUGIN_NAME
        self.voices = VoiceLibrary(data / "voice_library.json")
        self.voices.load()
        self.cfg = build_settings(config, self.voices.active_id)
        self.memory = MemoryContext(data / "voice_memory.json", self.cfg)
        self._recent_chats: OrderedDict[tuple[str, str, str], dict] = OrderedDict()
        self._seed_recent_chats()
        client = FishTTS(root / "temp" / PLUGIN_NAME, user_agent=_user_agent())
        self.speech = Speech(context, client, resolve_voice=self.resolve_voice_id)
        self.console = Console(self)
        try:
            self.console.register(context)
        except Exception as exc:  # noqa: BLE001 - 控制台不可用不影响消息处理
            logger.warning(f"[fish_tts] 注册控制台失败，语音功能仍可用: {exc}")
        self._check_key()

    def _seed_recent_chats(self) -> None:
        """从已加载的语音记忆键（如 qq:g:123456）预热最近聊天，重启后控制台也能一键点选。"""
        chats = getattr(self.memory.memory, "_chats", {})
        for chat in list(chats.keys())[-_MAX_RECENT_CHATS:]:
            parts = str(chat).split(":", 2)
            if len(parts) == 3 and parts[1] in ("g", "p") and parts[2]:
                scope = "group" if parts[1] == "g" else "private"
                self._record_chat(scope, parts[2], parts[0], "", "")

    def _record_chat(
        self,
        scope: str,
        chat_id: str,
        platform_id: str,
        platform_name: str,
        sender_name: str = "",
    ) -> None:
        chat_id = str(chat_id or "").strip()
        if not chat_id:
            return
        platform_id = str(platform_id or "").strip()
        key = (scope, platform_id.casefold(), chat_id.casefold())
        existing = self._recent_chats.get(key) or {}
        self._recent_chats[key] = {
            "scope": scope,
            "id": chat_id,
            "platform": platform_id,
            "platform_type": str(platform_name or "").strip()
            or existing.get("platform_type", ""),
            "name": str(sender_name or "").strip() or existing.get("name", ""),
        }
        self._recent_chats.move_to_end(key)
        while len(self._recent_chats) > _MAX_RECENT_CHATS:
            self._recent_chats.popitem(last=False)

    def _note_event_chat(self, event: AstrMessageEvent) -> None:
        pid = messages._call_str(event, "get_platform_id")
        pname = messages._call_str(event, "get_platform_name")
        gid = messages._call_str(event, "get_group_id")
        if gid:
            self._record_chat("group", gid, pid, pname)
            return
        uid = messages._call_str(event, "get_sender_id")
        if uid:
            sname = messages._call_str(event, "get_sender_name")
            self._record_chat("private", uid, pid, pname, sname)

    def recent_chats(self) -> list[dict]:
        return list(reversed(list(self._recent_chats.values())))

    def platform_type(self, platform_id: str) -> str:
        """从 AstrBot platform_manager 反查实例 ID 对应的适配器名（如 qq -> aiocqhttp）。"""
        if not platform_id:
            return ""
        pm = getattr(self.context, "platform_manager", None)
        get_insts = getattr(pm, "get_insts", None)
        if not callable(get_insts):
            return ""
        try:
            for inst in get_insts() or ():
                meta_fn = getattr(inst, "meta", None)
                meta = meta_fn() if callable(meta_fn) else None
                iid = str(getattr(meta, "id", "") or getattr(inst, "id", "") or "")
                if iid and iid.casefold() == platform_id.casefold():
                    return str(
                        getattr(meta, "name", "") or getattr(inst, "name", "") or ""
                    )
        except Exception:  # noqa: BLE001
            return ""
        return ""

    async def resolve_persona_id(self, session: str) -> str:
        """查询当前会话生效的 AstrBot 人设 ID / 名称；不可用时安静返回空串。"""
        pm = getattr(self.context, "persona_manager", None)
        get_default = getattr(pm, "get_default_persona_v3", None)
        if callable(get_default):
            try:
                persona = await _maybe_await(get_default(session or None))
                if isinstance(persona, dict):
                    name = persona.get("persona_id") or persona.get("name") or ""
                else:
                    name = (
                        getattr(persona, "persona_id", "")
                        or getattr(persona, "name", "")
                        or ""
                    )
                name = str(name).strip()
                if name and name != "[%None]":
                    return name
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[fish_tts] 读取会话人设失败: {exc}")

        cm = getattr(self.context, "conversation_manager", None)
        get_cid = getattr(cm, "get_curr_conversation_id", None)
        get_conv = getattr(cm, "get_conversation", None)
        if session and callable(get_cid) and callable(get_conv):
            try:
                cid = await _maybe_await(get_cid(session))
                if cid:
                    conv = await _maybe_await(get_conv(session, cid))
                    name = str(getattr(conv, "persona_id", "") or "").strip()
                    if name and name != "[%None]":
                        return name
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[fish_tts] 读取对话人设失败: {exc}")
        return ""

    async def resolve_voice_id(self, event, session: str, cfg) -> str:
        """按「群聊/私聊 → 人设 → 平台 → 全局默认」解析本次合成使用的 reference_id。"""
        if not self.voices.has_bindings:
            return cfg.fish.reference_id

        origin = str(getattr(event, "unified_msg_origin", "") or "")
        ev_pid = messages._call_str(event, "get_platform_id")
        ev_pname = messages._call_str(event, "get_platform_name")

        is_group = False
        chat_id = ""
        platform_id = ev_pid
        platform_name = ev_pname

        if not session or session == origin:
            gid = messages._call_str(event, "get_group_id")
            if gid:
                is_group, chat_id = True, gid
            else:
                uid = messages._call_str(event, "get_sender_id")
                if uid:
                    is_group, chat_id = False, uid
        if not chat_id and session:
            tchat = messages.target_chat(event, session)
            parts = tchat.split(":", 2)
            if len(parts) == 3:
                platform_id = parts[0]
                is_group = parts[1] == "g"
                chat_id = parts[2]
                if ev_pid and platform_id.casefold() == ev_pid.casefold():
                    platform_name = ev_pname
                else:
                    platform_name = self.platform_type(platform_id)

        # 1. 精确群聊 / 私聊绑定优先级最高：若已命中，无需查询人设管理器
        chat_hit = self.voices.match_chat_binding(
            is_group=is_group,
            chat_id=chat_id,
            platform_id=platform_id,
            platform_name=platform_name,
        )
        if chat_hit is not None:
            return chat_hit[1].id

        # 2. 人设绑定 → 3. 平台绑定
        persona_id = (
            await self.resolve_persona_id(session or origin)
            if self.voices.has_scope("persona")
            else ""
        )
        hit = self.voices.match_binding(
            is_group=is_group,
            chat_id=chat_id,
            platform_id=platform_id,
            platform_name=platform_name,
            persona_id=persona_id,
        )
        return hit[1].id if hit is not None else cfg.fish.reference_id

    def _check_key(self):
        if (
            self.cfg.enabled
            and self.cfg.backend == "fish"
            and not self.cfg.fish.api_key
        ):
            logger.warning("[fish_tts] 还没有填写 Fish API Key，保持文字")

    def refresh_settings(self):
        self.cfg = build_settings(self.config, self.voices.active_id)
        self.memory.configure(self.cfg)
        self._check_key()

    def refresh_voice(self):
        default = (self.config.get("fish") or {}).get("reference_id") or ""
        reference = self.voices.active_id or str(default).strip()
        self.cfg = replace(
            self.cfg, fish=replace(self.cfg.fish, reference_id=reference)
        )

    def _skipped(self, *names: str) -> bool:
        if not self.cfg.skip_platforms:
            return False
        skipped = {p.casefold() for p in self.cfg.skip_platforms}
        return any(n and n.casefold() in skipped for n in names)

    def _enabled(self, event):
        return self.cfg.enabled and not self._skipped(
            messages._call_str(event, "get_platform_name"),
            messages._call_str(event, "get_platform_id"),
        )

    @filter.on_decorating_result(priority=-100)
    async def gate_tts(self, event: AstrMessageEvent):
        cfg = self.cfg
        if not self._enabled(event):
            return
        self._note_event_chat(event)
        result = event.get_result()
        if (
            not result
            or not result.chain
            or (cfg.only_llm and not result.is_llm_result())
        ):
            return
        pending = event.get_extra(_PENDING)
        if pending and pending[0] is result:
            return
        claim = (result, None)
        event.set_extra(_PENDING, claim)
        delivery = None
        try:
            delivery = await self.speech.convert(
                event, result.chain, str(event.unified_msg_origin), cfg
            )
            if delivery is not None:
                result.chain = messages.build_chain(result.chain, delivery)
                if not result.chain:
                    event.clear_result()
                if delivery:
                    event.set_extra(_PENDING, (result, delivery))
                return
        except Exception as exc:  # noqa: BLE001 - 第三方消息组件出错时必须保留文字
            if delivery:
                finish(event, delivery, False, self.memory, "")
            logger.warning(f"[fish_tts] 生成语音消息失败，保留文字: {exc}")
        finally:
            if event.get_extra(_PENDING) is claim:
                event.set_extra(_PENDING, None)
        if cfg.emotion and cfg.strip_tags_in_text:
            messages.strip_chain_tags(event, result, cfg)

    @filter.after_message_sent()
    async def after_reply(self, event: AstrMessageEvent):
        pending = event.get_extra(_PENDING)
        if pending and pending[0] is event.get_result() and pending[1]:
            event.set_extra(_PENDING, None)
            finish(event, pending[1], True, self.memory, messages.chat_key(event))

    @filter.on_using_llm_tool()
    async def gate_tool_message(self, event: AstrMessageEvent, tool, tool_args=None):
        if (
            getattr(tool, "name", "") == proactive.TOOL
            and self.cfg.enabled
            and self.cfg.proactive
        ):
            try:
                await proactive.prepare(
                    event,
                    tool_args,
                    self.cfg,
                    self.speech,
                    platform_type=self.platform_type,
                )
            except Exception as exc:  # noqa: BLE001 - 工具调用必须能够继续
                logger.warning(f"[fish_tts] 主动消息保持原样: {exc}")

    @filter.on_llm_tool_respond()
    async def restore_tool_message(
        self, event: AstrMessageEvent, tool, tool_args=None, tool_result=None
    ):
        if getattr(tool, "name", "") == proactive.TOOL:
            proactive.restore(event, tool_args, tool_result, self.memory)

    @filter.on_llm_request()
    async def inject_voice_context(self, event: AstrMessageEvent, req):
        if not self._enabled(event):
            return
        self._note_event_chat(event)
        cfg = self.cfg
        if cfg.emotion and cfg.inject_emotion_prompt:
            system = req.system_prompt or ""
            if cfg.emotion_prompt not in system:
                req.system_prompt = (
                    f"{system.rstrip()}\n\n{cfg.emotion_prompt}"
                    if system.strip()
                    else cfg.emotion_prompt
                )
        await self.memory.inject(event, req)

    async def terminate(self):
        try:
            await self.memory.close()
        finally:
            await self.speech.client.close()
