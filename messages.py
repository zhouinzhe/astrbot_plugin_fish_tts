"""两种发送路径共用的文本预处理、长度判定、去重依据和消息组装。"""

import re
from dataclasses import dataclass

import astrbot.api.message_components as Comp
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from . import emotion
from .settings import Settings

_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]*)>?[^)]*\)")
_MD_LINK = re.compile(r"\[([^\]]*)\]\(\s*<?([^)\s>]*)>?[^)]*\)")
# 只匹配 ASCII 的 URL 字符：URL 后面紧跟中文时不会把中文吞掉；允许内嵌成对圆括号（如维基百科），末尾标点不算进链接
_URL = re.compile(
    r"(?:https?://|ftp://|www\.)"
    r"(?:[A-Za-z0-9\-._~:/?#@!$&'*+,;=%]|\([A-Za-z0-9\-._~:/?#@!$&'*+,;=%]*\))*"
    r"(?:[A-Za-z0-9\-_~/#=&%]|\([A-Za-z0-9\-._~:/?#@!$&'*+,;=%]*\))",
    re.IGNORECASE,
)
_URL_HEAD = re.compile(r"^(?:https?://|ftp://|www\.)", re.IGNORECASE)
_MD_QUOTE = re.compile(r"(?m)^\s*(?:>\s?)+")
# 清理 Markdown 标记，但保留 15~22 里的单波浪号、2*3 里的乘号和 C#/F# 里的井号
_MD_MARK = re.compile(r"`+|~~+|(?<!\d)\*+|\*+(?!\d)|(?<![A-Za-z])#+")
_EMOJI = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\u20e3]+"
)
_SPACES = re.compile(r"\s+")
_SPEAKABLE = re.compile(r"\w")  # 至少有一个字母/数字/汉字，否则没东西可读
# 朗读字数：一个汉字 / 假名 / 谚文算 1，一个英文单词或一串数字算 1，标点和空格不算
_SPEECH_UNIT = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]"
    r"|[A-Za-z0-9]+(?:['’.\-][A-Za-z0-9]+)*"
    r"|[^\W_]+"
)

# 文本形式的 @：@123456（QQ 号）、AstrBot 的 [At:123456]、OneBot 的 [CQ:at,qq=123456]。
# 前面不能紧跟字母数字或 . / : 等，避免误伤邮箱（a@b.com）和链接（/@user）。
# 不匹配 "@昵称"：昵称没有固定边界，容易把 "@了@了" 这类正常句子误判成艾特。
_AT_TEXT = re.compile(
    r"\[At:[^\]]*\]"
    r"|\[CQ:at,[^\]]*\]"
    r"|(?<![A-Za-z0-9_.\-/+%:])[@＠]\d{5,12}(?!\d)",
    re.IGNORECASE,
)

# 消息链里真正的 @ 组件（At / AtAll）
_AT_TYPES = (Comp.At, Comp.AtAll)
# 重排消息链时要留在最前面的组件：引用 + @
_HEAD_TYPES = (Comp.Reply, *_AT_TYPES)


def _speech_len(text: str) -> int:
    """朗读字数：比 len() 更接近实际读出来的长短，英文不会因为字母多就被当成长文。"""
    return len(_SPEECH_UNIT.findall(text or ""))


@dataclass
class _Plan:
    """决定转语音之后的材料：原文、朗读文本、提取到的链接。

    spoken 是送去合成的文本（带情绪标签）；plain 是去掉标签后的文本，用来算长度、去重、记语音记忆；
    raw 是去掉标签后的原文（keep_text 时跟在语音后面发出去）。
    """

    raw: str
    spoken: str
    plain: str
    urls: list

    def key(self, session: str) -> tuple:
        # 只忽略句末语气标点和多余空白。小数点、正负号及不同链接必须分别保留。
        text = _SPACES.sub(" ", self.raw).strip().rstrip("。！？!?…")
        return (session, text, tuple(self.urls))


# ---------- 文本处理 ----------
def _prepare(raw: str, cfg: Settings) -> tuple:
    """把原文整理成适合朗读的文本。

    返回 (送去合成的文本, 去掉情绪标签的文本, 提取到的链接, 原文是否含代码块, 正文里是否有文本形式的 @)。
    长度判断基于去掉标签的文本，所以很长的链接、情绪标签都不会让短回复变成"长文本"。
    """
    urls: list = []
    text = raw

    has_code = bool(_CODE_FENCE.search(text))
    text = _CODE_FENCE.sub(" ", text)

    # Markdown 图片 / 链接：图片整体丢弃，链接只读文字部分
    def _md_image(m: re.Match) -> str:
        if _URL_HEAD.match(m.group(1)):
            urls.append(m.group(1))
        return " "

    def _md_link(m: re.Match) -> str:
        if _URL_HEAD.match(m.group(2)):
            urls.append(m.group(2))
        return m.group(1)

    if cfg.filter_url:
        text = _MD_IMAGE.sub(_md_image, text)
        text = _MD_LINK.sub(_md_link, text)
        urls.extend(_URL.findall(text))
        text = _URL.sub("", text)

    # 先检测再过滤：检测结果交给上层决定要不要整条发文字
    has_at = bool(_AT_TEXT.search(text))
    if cfg.strip_at_text:
        text = _AT_TEXT.sub("", text)

    if cfg.cleanup_markdown:
        text = _MD_QUOTE.sub("", text)
        text = _MD_MARK.sub("", text)
    if cfg.strip_emoji:
        text = _EMOJI.sub("", text)

    for pattern in cfg.patterns:
        text = pattern.sub("", text)

    text = _SPACES.sub(" ", text).strip()
    if cfg.emotion is not None:
        tagged = emotion.unwrap_non_tags(
            emotion.normalize(text, cfg.emotion), cfg.emotion
        )
        tagged = _SPACES.sub(" ", tagged).strip()
        plain = _SPACES.sub(" ", emotion.strip(text, cfg.emotion)).strip()
    else:
        tagged = plain = text
    return tagged, plain, list(dict.fromkeys(urls)), has_code, has_at


# ---------- 引用 / 语音记忆的小工具 ----------
def _call_str(obj, name: str) -> str:
    fn = getattr(obj, name, None)
    if not callable(fn):
        return ""
    try:
        return str(fn() or "")
    except Exception:  # noqa: BLE001
        return ""


def chat_key(event: AstrMessageEvent) -> str:
    """按「聊天」记语音：群聊用群号，私聊用对方 ID。

    不直接用 unified_msg_origin：开了「群聊会话隔离」后它会带上发言人，
    A 触发的语音被 B 引用时就查不到了。
    """
    platform = _call_str(event, "get_platform_id")
    group = _call_str(event, "get_group_id")
    if group:
        return f"{platform}:g:{group}"
    return f"{platform}:p:{_call_str(event, 'get_sender_id')}"


def target_chat(event, session: str) -> str:
    """从目标会话（平台:消息类型:会话ID）算出和 chat_key 一致的「聊天」标识；认不出来返回空串。"""
    parts = str(session or "").split(":", 2)
    if len(parts) != 3 or not all(parts):
        return ""
    platform, kind, sid = parts
    if kind == "GroupMessage" and platform == _call_str(event, "get_platform_id"):
        if _call_str(event, "get_platform_name") == "aiocqhttp":
            sid = sid.rsplit("_", 1)[-1]
        elif session == str(event.unified_msg_origin) and _call_str(
            event, "get_group_id"
        ):
            return chat_key(event)
    return f"{platform}:{'g' if kind == 'GroupMessage' else 'p'}:{sid}"


def decide(chain, cfg: Settings) -> "_Plan | None":
    """返回 None 表示保持文字；否则返回朗读材料。"""
    # 已经有语音段（别的插件或内置 TTS 处理过）就不再处理
    if any(isinstance(c, Comp.Record) for c in chain):
        return None

    # 消息链里带 @ 组件：语音没法 @ 人，整条发文字
    if cfg.skip_if_at and any(isinstance(c, _AT_TYPES) for c in chain):
        logger.debug("[fish_tts] 消息链含 @ 组件，直接发文字")
        return None

    raw = "".join(
        (getattr(c, "text", "") or "") for c in chain if isinstance(c, Comp.Plain)
    )
    spoken, plain, urls, has_code, has_at = _prepare(raw, cfg)

    if cfg.skip_if_at and has_at:
        logger.debug("[fish_tts] 正文含 @ 文本，直接发文字")
        return None
    if has_code and cfg.skip_if_code:
        logger.debug("[fish_tts] 含代码块，直接发文字")
        return None
    if urls and cfg.url_action == "send_text":
        logger.debug("[fish_tts] 含链接且 url_action=send_text，直接发文字")
        return None
    if not _SPEAKABLE.search(
        plain
    ):  # 去掉标签后没有可读的字（比如只有 [laughing]）就不转
        return None

    length = _speech_len(plain)
    if cfg.max_chars > 0 and length > cfg.max_chars:
        logger.debug(f"[fish_tts] {length} > {cfg.max_chars} 字，直接发文字")
        return None
    if length < cfg.min_chars:
        return None
    shown = (
        emotion.strip_outside_code(raw, cfg.emotion) if cfg.emotion is not None else raw
    )
    return _Plan(raw=shown, spoken=spoken, plain=plain, urls=urls)


def build_chain(chain, delivery) -> list:
    """引用 / @ 留在最前面（保持原有顺序），然后是语音，其余组件（如图片）跟在后面。"""
    head = [c for c in chain if isinstance(c, _HEAD_TYPES)]
    rest = [
        c for c in chain if not isinstance(c, (Comp.Plain, Comp.Record) + _HEAD_TYPES)
    ]
    if not delivery:
        return head + rest if rest else []
    head.append(Comp.Record.fromFileSystem(delivery.path))
    if delivery.follow_up:
        head.append(Comp.Plain(text=delivery.follow_up, convert=False))
    return head + rest


def strip_chain_tags(event: AstrMessageEvent, result, cfg: Settings) -> None:
    """发文字时去掉消息链里的情绪标签（代码块、行内代码里的方括号不动）。"""
    changed = False
    kept = []
    for comp in result.chain:
        if isinstance(comp, Comp.Plain):
            old = getattr(comp, "text", "") or ""
            new = emotion.strip_outside_code(old, cfg.emotion)
            if new != old:
                changed = True
                if not new.strip():
                    continue  # 整段只剩标签：这一段不用发了
                comp.text = new
        kept.append(comp)
    if not changed:
        return
    if kept:
        result.chain = kept
        return
    event.clear_result()  # 整条消息只有标签：没东西可发
