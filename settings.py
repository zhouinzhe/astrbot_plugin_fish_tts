"""配置快照：启动、控制台保存或切换音色时更新，不在消息里重复解析。"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from astrbot.api import logger

from . import emotion, web_settings
from .fish_client import FishConfig

PLUGIN_NAME = "astrbot_plugin_fish_tts"
SCHEMA = web_settings.load_schema(Path(__file__).with_name("_conf_schema.json"))


@dataclass(frozen=True)
class Settings:
    """一次处理里用到的全部配置，读一遍、转好类型，后面不再反复 config.get。"""

    enabled: bool
    backend: str  # fish：插件直接调用 Fish API；astrbot：沿用 AstrBot 当前的 TTS 提供商
    fish: FishConfig
    emotion: "emotion.EmotionRules | None"  # None = 不识别情绪标签（和 v2.x 一样原样处理方括号）
    strip_tags_in_text: bool
    inject_emotion_prompt: bool
    emotion_prompt: str
    skip_platforms: tuple
    only_llm: bool
    proactive: bool  # 处理 send_message_to_user 工具发出的主动消息（定时任务等）
    max_chars: int
    min_chars: int
    prob: float
    filter_url: bool
    url_action: str
    skip_if_code: bool
    skip_if_at: bool
    strip_at_text: bool
    strip_emoji: bool
    cleanup_markdown: bool
    patterns: tuple  # 已编译的自定义过滤正则
    tts_timeout: float
    keep_text: bool
    dedupe: str
    # 语音记忆
    memory: bool
    memory_persist: bool
    memory_size: int
    memory_keep_hours: int
    inject_quote: bool
    match_tolerance: float
    recent_mode: str
    recent_count: int
    recent_minutes: int
    recent_keywords: tuple
    quote_note: str
    recent_note: str


def build_settings(config, active_id: str = "") -> Settings:
    sections = web_settings.runtime_values(SCHEMA, config)
    b, f, a = sections["basic"], sections["fish"], sections["fish_advanced"]
    e, r, m = sections["emotion"], sections["reading"], sections["memory"]
    try:
        body = json.loads(a["extra_body"] or "{}")
        if not isinstance(body, dict):
            raise TypeError("必须是 JSON 对象")
    except (TypeError, ValueError) as exc:
        logger.warning(f"[fish_tts] 已忽略无效的额外请求参数: {exc}")
        body = {}
    a["extra_body"] = body
    raw_dict = a.get("pronunciation_dictionary")
    if isinstance(raw_dict, str):
        raw_dict = raw_dict.strip()
    if not raw_dict:
        pdict = None
    elif isinstance(raw_dict, (dict, list)):
        pdict = raw_dict
    else:
        try:
            parsed = json.loads(raw_dict)
            if not isinstance(parsed, (dict, list)):
                raise TypeError("必须是 JSON 对象或数组")
            pdict = parsed or None
        except (TypeError, ValueError) as exc:
            logger.warning(f"[fish_tts] 已忽略无效的发音词典配置: {exc}")
            pdict = None
    a["pronunciation_dictionary"] = pdict
    a["language"] = (a.get("language") or "").strip()
    backend = f.pop("backend")
    f["reference_id"] = active_id or f["reference_id"]
    patterns = []
    for pattern in r.pop("custom_filter_patterns"):
        try:
            patterns.append(re.compile(pattern))
        except re.error as exc:
            logger.warning(f"[fish_tts] 忽略无效的朗读过滤规则: {exc}")
    return Settings(
        enabled=b["enabled"],
        backend=backend,
        fish=FishConfig(**f, **a, timeout=b["tts_timeout"]),
        emotion=emotion.make_rules(e["tag_mode"], e["extra_tags"], e["max_tags"])
        if e["enabled"]
        else None,
        strip_tags_in_text=e["strip_in_text"],
        inject_emotion_prompt=e["inject_prompt"],
        emotion_prompt=e["prompt"],
        skip_platforms=b["skip_platforms"],
        only_llm=b["only_llm_result"],
        proactive=b["proactive_messages"],
        max_chars=b["max_chars"],
        min_chars=b["min_chars"],
        prob=b["trigger_probability"],
        tts_timeout=b["tts_timeout"],
        patterns=tuple(patterns),
        dedupe=r.pop("dedupe_same_event"),
        memory=m.pop("enabled"),
        memory_persist=m.pop("persist"),
        memory_size=m.pop("size"),
        memory_keep_hours=m.pop("keep_hours"),
        **r,
        **m,
    )
