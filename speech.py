"""普通回复和主动工具共享的合成、去重与发送后处理。"""

import asyncio
import random
from dataclasses import dataclass, replace
from pathlib import Path

from astrbot.api import logger

from .fish_client import FishConfig, FishTTS
from .messages import decide
from .settings import Settings

_SEEN = "_fish_tts_seen"


@dataclass
class Delivery:
    text: str
    path: str
    follow_up: str
    key: tuple | None
    temporary: bool


class Speech:
    def __init__(self, context, client: FishTTS, resolve_voice=None):
        self.context = context
        self.client = client
        self.resolve_voice = resolve_voice

    async def fish_audio(self, text: str, cfg: FishConfig) -> Path:
        return await asyncio.wait_for(
            self.client.synthesize(text, cfg), cfg.timeout or None
        )

    async def _builtin(self, session: str, text: str):
        provider = await self.context.get_using_tts_provider_async(umo=session)
        return await provider.get_audio(text) if provider else None

    async def convert(
        self, event, chain, session: str, cfg: Settings
    ) -> Delivery | None | bool:
        """返回待发送语音，None 保持文字，False 表示应丢弃重复正文。"""
        plan = decide(chain, cfg)
        if not plan:
            return None
        seen = event.get_extra(_SEEN)
        if seen is None:
            seen = set()
            event.set_extra(_SEEN, seen)
        key = plan.key(session) if cfg.dedupe != "off" else None
        if key in seen:
            return False if cfg.dedupe == "drop" else None
        if cfg.prob <= 0 or (cfg.prob < 1 and random.random() >= cfg.prob):
            return None
        if key:
            seen.add(key)
        path = None
        try:
            if cfg.backend == "fish":
                if not cfg.fish.api_key:
                    return None
                fish_cfg = cfg.fish
                if self.resolve_voice is not None:
                    ref_id = await self.resolve_voice(event, session, cfg)
                    if ref_id != fish_cfg.reference_id:
                        fish_cfg = replace(fish_cfg, reference_id=ref_id)
                path = await self.fish_audio(plan.spoken, fish_cfg)
            else:
                path = await asyncio.wait_for(
                    self._builtin(session, plan.spoken), cfg.tts_timeout or None
                )
        except TimeoutError:
            logger.warning(f"[fish_tts] 合成超过 {cfg.tts_timeout:g} 秒，保持文字")
        except Exception as exc:  # noqa: BLE001 - 不同 TTS 提供商没有统一异常类型
            logger.warning(f"[fish_tts] 合成失败，保持文字: {exc}")
        finally:
            if not path:
                seen.discard(key)
        if not path:
            return None
        follow_up = (
            plan.raw
            if cfg.keep_text
            else "\n".join(plan.urls)
            if cfg.url_action == "append_links"
            else ""
        )
        return Delivery(plan.plain, str(path), follow_up, key, cfg.backend == "fish")


def finish(event, delivery: Delivery, sent: bool, memory, chat: str):
    """仅处理本插件生成的临时文件，不碰其他提供商的文件。"""
    if delivery.temporary:
        try:
            Path(delivery.path).unlink(missing_ok=True)
        except OSError as exc:
            logger.debug(f"[fish_tts] 临时音频稍后清理: {exc}")
    if not sent:
        if delivery.key:
            event.get_extra(_SEEN).discard(delivery.key)
        return
    if chat:
        memory.remember(chat, delivery.text)
