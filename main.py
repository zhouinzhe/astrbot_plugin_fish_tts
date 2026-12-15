"""Fish TTS：只在入口注册 AstrBot 钩子，具体逻辑由各模块负责。"""

import re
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


def _user_agent():
    text = Path(__file__).with_name("metadata.yaml").read_text(encoding="utf-8")
    match = re.search(r'^version:\s*["\']?([^"\'\s]+)', text, re.MULTILINE)
    return f"{PLUGIN_NAME}/{match[1]}" if match else PLUGIN_NAME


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
        client = FishTTS(root / "temp" / PLUGIN_NAME, user_agent=_user_agent())
        self.speech = Speech(context, client)
        self.console = Console(self)
        try:
            self.console.register(context)
        except Exception as exc:  # noqa: BLE001 - 控制台不可用不影响消息处理
            logger.warning(f"[fish_tts] 注册控制台失败，语音功能仍可用: {exc}")
        self._check_key()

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

    def _enabled(self, event):
        return (
            self.cfg.enabled
            and event.get_platform_name() not in self.cfg.skip_platforms
        )

    @filter.on_decorating_result(priority=-100)
    async def gate_tts(self, event: AstrMessageEvent):
        cfg = self.cfg
        if not self._enabled(event):
            return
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
            and self._enabled(event)
            and self.cfg.proactive
        ):
            try:
                await proactive.prepare(event, tool_args, self.cfg, self.speech)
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
