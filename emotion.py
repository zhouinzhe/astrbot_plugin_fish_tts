"""Fish Audio S2/S3 Pro 情绪与作用域标签：识别、整理、去除。

纯 Python，不依赖 AstrBot，方便单独测试。S2/S3 Pro 用方括号写情绪/语气，例如
``[happy] 今天天气真好``、``[sad][whispering] 我想你了``；S3 Pro 还新增了 7 个成对作用域标签
（``<whisper>...</whisper>`` 等），用于包裹一段词句。这个模块负责三件事：

1. 认出哪些方括号是情绪标签、哪些尖括号是 S3 作用域标签（不误伤 ``[CQ:at,...]``、``[1]``、
   ``arr[i]``、``<div>``、``<|speaker:0|>`` 之类）；
2. 送去合成前整理标签（全角方括号换成半角、成对作用域标签转小写、清理孤立标签、限制总数量）；
3. 不转语音、发文字时把标签去掉并保留作用域内的朗读文本（代码块和行内代码不动）。
"""

import re
from dataclasses import dataclass

# ---------- Fish Audio 文档里列出的标签（小写） ----------
_BASIC = [
    "happy",
    "sad",
    "angry",
    "excited",
    "calm",
    "nervous",
    "confident",
    "surprised",
    "satisfied",
    "delighted",
    "scared",
    "worried",
    "upset",
    "frustrated",
    "depressed",
    "empathetic",
    "embarrassed",
    "disgusted",
    "moved",
    "proud",
    "relaxed",
    "grateful",
    "curious",
    "sarcastic",
]
_ADVANCED = [
    "disdainful",
    "unhappy",
    "anxious",
    "hysterical",
    "indifferent",
    "uncertain",
    "doubtful",
    "confused",
    "disappointed",
    "regretful",
    "guilty",
    "ashamed",
    "jealous",
    "envious",
    "hopeful",
    "optimistic",
    "pessimistic",
    "nostalgic",
    "lonely",
    "bored",
    "contemptuous",
    "sympathetic",
    "compassionate",
    "determined",
    "resigned",
]
_TONES = (
    "in a hurry tone",
    "shouting",
    "screaming",
    "whispering",
    "soft tone",
    "emphasis",
)
_EFFECTS = (
    "laughing",
    "chuckling",
    "sobbing",
    "crying loudly",
    "sighing",
    "groaning",
    "panting",
    "gasping",
    "yawning",
    "snoring",
    "clear throat",
)
_SPECIAL = (
    "audience laughing",
    "background laughter",
    "crowd laughing",
    "break",
    "long-break",
)
# 文档示例里出现过的其他写法
_SEEN = (
    "friendly",
    "narrator",
    "mysterious",
    "relieved",
    "enthusiastic",
    "encouraging",
    "urgent",
    "furious",
    "terrified",
    "ecstatic",
    "interested",
)
# 文档里的强度修饰：[slightly sad] [very excited] [extremely angry]
_MODIFIERS = ("slightly", "very", "extremely", "a bit", "somewhat")

KNOWN_TAGS = frozenset((*_BASIC, *_ADVANCED, *_TONES, *_EFFECTS, *_SPECIAL, *_SEEN))

# Fish Audio S3 Pro 新增的 7 个成对作用域标签（包裹一段词句）
SCOPED_TAGS = frozenset(
    {"whisper", "emphasis", "soft", "fast", "slow", "stress", "forceful"}
)

MODES = ("any", "english", "whitelist")

# 方括号（半角或全角）里 1~40 个字符，不含嵌套括号和换行。
# 前面不能紧跟字母/数字/下划线/右圆括号（排除 arr[i]、f(x)[0]），后面不能紧跟 "("（排除 Markdown 链接）。
# 前面紧跟 "]" 的情况在 _tags() 里单独判断：只有它前面是上一个标签时才算（[sad][whispering]），m[i][j] 不算。
_TAG = re.compile(r"(?<![A-Za-z0-9_\)])[\[［]([^\[\]［］\r\n]{1,40})[\]］](?!\()")
# 只精确匹配 SCOPED_TAGS 里的 <tag> / </tag>（不区分大小写），避免误伤 <div>、<br>、<|speaker:0|>、<https://...>
_SCOPED_TAG = re.compile(
    r"<(/?)(" + "|".join(sorted(SCOPED_TAGS)) + r")>",
    re.IGNORECASE,
)
_HAS_LETTER = re.compile(r"[^\W\d_]")  # 至少有一个字母/汉字，排除 [1]、[2-3]、[...]
# english 模式下标签的样子：英文单词（可带空格、连字符、撇号、逗号），例如 [speaking softly]、[tired, sighing]。
_EN_TAG = re.compile(r"[A-Za-z][A-Za-z' ,\-]*[A-Za-z]")
_CODE_SPLIT = re.compile(r"(```.*?```|`[^`\n]+`)", re.DOTALL)


@dataclass(frozen=True)
class EmotionRules:
    # any：任何语言的短方括号都当标签（S2/S3 支持各种语言的自然语言描述，如 [低声说]）；
    # english：只认英文的短方括号，[注意]、[重点] 这类中文方括号当普通文字；whitelist：只认已知标签。
    # 三种模式都不把单个字符（[A]、[我]）和全大写缩写（[TODO]、[NEW]）当标签。
    mode: str = "any"
    extra: frozenset = frozenset()  # 白名单模式下额外认可的标签（小写）
    max_tags: int = 6  # 一条语音最多保留几个标签；0 = 不限制


def make_rules(mode: str = "any", extra=(), max_tags: int = 6) -> EmotionRules:
    mode = mode if mode in MODES else "any"
    cleaned = set()
    for item in extra or ():
        tag = str(item).strip().strip("[]［］").strip().lower()
        if tag:
            cleaned.add(" ".join(tag.split()))
    try:
        limit = max(0, int(max_tags))
    except (TypeError, ValueError):
        limit = 6
    return EmotionRules(mode=mode, extra=frozenset(cleaned), max_tags=limit)


def is_tag(inner: str, rules: EmotionRules) -> bool:
    """方括号里的内容是不是情绪标签。"""
    text = " ".join((inner or "").split())
    if not text or not _HAS_LETTER.search(text):
        return False
    low = text.lower()
    if low.startswith(("cq:", "at:", "www.")) or "://" in low:
        return False
    if len(text) < 2 or (text.isupper() and " " not in text):
        return False  # [A]、[我]、[TODO]、[NEW]：选项编号和缩写，不是语气
    if rules.mode == "any":
        return True
    if rules.mode == "english":
        return bool(_EN_TAG.fullmatch(text))
    known = KNOWN_TAGS | rules.extra  # 只算一次，别在循环里反复合并
    if low in known:
        return True
    return any(
        low.startswith(mod + " ") and low[len(mod) + 1 :] in known for mod in _MODIFIERS
    )


def _tags(text: str, rules: EmotionRules):
    prev_end = -1  # 上一个被认出的标签的结尾位置
    for m in _TAG.finditer(text):
        if m.start() > 0 and text[m.start() - 1] in "]］" and m.start() != prev_end:
            continue  # 紧跟在一个不是标签的 "]" 后面，比如 m[i][j]
        if is_tag(m.group(1), rules):
            prev_end = m.end()
            yield m


def _all_tokens(text: str, rules: EmotionRules) -> list:
    """按位置返回不重叠的标签列表：[(start, end, kind, value), ...]。

    kind 为 'bracket'（方括号标签）、'open'（<tag>）或 'close'（</tag>）。
    """
    raw = []
    if "[" in text or "［" in text:
        for m in _tags(text, rules):
            raw.append((m.start(), m.end(), "bracket", " ".join(m.group(1).split())))
    if "<" in text:
        for m in _SCOPED_TAG.finditer(text):
            kind = "close" if m.group(1) else "open"
            raw.append((m.start(), m.end(), kind, m.group(2).lower()))
    if not raw:
        return raw
    raw.sort(key=lambda t: (t[0], -t[1]))
    tokens, prev_end = [], -1
    for tok in raw:
        if tok[0] >= prev_end:
            tokens.append(tok)
            prev_end = tok[1]
    return tokens


def _match_scoped_pairs(tokens: list) -> dict:
    """为成对作用域标签做栈匹配，返回 {open_idx: close_idx}；未配对的孤立标签不入表。"""
    pairs: dict = {}
    stack: list = []
    for idx, (_, _, kind, name) in enumerate(tokens):
        if kind == "open":
            stack.append((idx, name))
        elif kind == "close":
            for pos in range(len(stack) - 1, -1, -1):
                if stack[pos][1] == name:
                    pairs[stack[pos][0]] = idx
                    del stack[pos:]
                    break
    return pairs


def has_tags(text: str, rules: EmotionRules) -> bool:
    """文本里是否包含可识别的方括号情绪标签或 S3 作用域标签。"""
    text = text or ""
    if "<" in text and _SCOPED_TAG.search(text):
        return True
    if "[" in text or "［" in text:
        return any(True for _ in _tags(text, rules))
    return False


def count(text: str, rules: EmotionRules) -> int:
    """统计可识别的标签数量：每个方括号标签算 1，每对匹配的 S3 作用域标签算 1。"""
    tokens = _all_tokens(text or "", rules)
    if not tokens:
        return 0
    pairs = _match_scoped_pairs(tokens)
    return sum(1 for _, _, kind, _ in tokens if kind == "bracket") + len(pairs)


def normalize(text: str, rules: EmotionRules) -> str:
    """送去合成的版本：方括号标签统一为半角 [xxx]，成对 S3 作用域标签统一为小写 <tag>...</tag>。

    每个方括号标签和每对匹配的作用域标签各占 1 个 max_tags 名额；超限或未配对的孤立标签会被去掉，
    保留其中的朗读文本。
    """
    text = text or ""
    tokens = _all_tokens(text, rules)
    if not tokens:
        return text
    pairs = _match_scoped_pairs(tokens)
    keep_close: set = set()
    out, pos, kept = [], 0, 0
    for idx, (start, end, kind, val) in enumerate(tokens):
        out.append(text[pos:start])
        if kind == "bracket":
            if rules.max_tags <= 0 or kept < rules.max_tags:
                kept += 1
                out.append("[" + val + "]")
        elif kind == "open":
            close_idx = pairs.get(idx)
            if close_idx is not None and (rules.max_tags <= 0 or kept < rules.max_tags):
                kept += 1
                keep_close.add(close_idx)
                out.append(f"<{val}>")
        elif idx in keep_close:
            out.append(f"</{val}>")
        pos = end
    out.append(text[pos:])
    return "".join(out)


def strip(text: str, rules: EmotionRules) -> str:
    """把方括号标签和 S3 作用域标签都去掉（保留作用域标签内的朗读文本）。

    标签位于行首 / 空白之后时，连它后面的一个空格一起去掉，避免留下多余空格。
    """
    text = text or ""
    tokens = _all_tokens(text, rules)
    if not tokens:
        return text
    out, pos, last = [], 0, ""
    for start, end, _, _ in tokens:
        seg = text[pos:start]
        if seg:
            out.append(seg)
            last = seg[-1]
        if (not last or last.isspace()) and end < len(text) and text[end] in " \t":
            end += 1
        pos = end
    out.append(text[pos:])
    return "".join(out)


def strip_outside_code(text: str, rules: EmotionRules) -> str:
    """发文字时用：代码块和行内代码里的标签保持原样，其余地方去掉标签。"""
    text = text or ""
    if "[" not in text and "［" not in text and "<" not in text:
        return text
    parts = _CODE_SPLIT.split(text)
    for i in range(0, len(parts), 2):  # 偶数位是普通文字，奇数位是代码
        parts[i] = strip(parts[i], rules)
    return "".join(parts)


def unwrap_non_tags(text: str, rules: EmotionRules) -> str:
    """送去合成前用：不是情绪标签的短方括号（[注意]、[A]）去掉括号只留内容。

    S2/S3 会把方括号里的内容当成语气指令，留着括号容易让 [注意] 这类普通文字被当成指令而不念出来；
    不影响 m[i][j] 这类连续下标，也不影响 <whisper>...</whisper> 和 <|...|> 等尖括号标记。
    """
    text = text or ""
    if "[" not in text and "［" not in text:
        return text
    out, pos, prev_tag_end = [], 0, -1
    for m in _TAG.finditer(text):
        out.append(text[pos : m.start()])
        if m.start() > 0 and text[m.start() - 1] in "]］" and m.start() != prev_tag_end:
            out.append(m.group(0))
        elif is_tag(m.group(1), rules):
            prev_tag_end = m.end()
            out.append(m.group(0))
        else:
            out.append(m.group(1))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)
