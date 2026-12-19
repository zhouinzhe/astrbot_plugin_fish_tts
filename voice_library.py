"""Fish 音色库与多音色绑定：存多个「名称 → 音色 ID + 备注」，支持按群聊/私聊/人设/平台绑定音色。

纯 Python，不依赖 AstrBot，方便单独测试。这里只管：
1. 名称、音色 ID、备注及绑定目标的整理和校验（音色 ID 可以直接贴音色页面地址）；
2. 按名称增、删、修改、改名和切换全局默认音色，不分大小写；
3. 按「群聊 / 私聊 → 人设 → 平台 → 全局默认」优先级解析音色；
4. JSON 落盘（先写临时文件再替换）、读回（兼容 v1 文件，文件损坏时挪到 .bad 从空白开始）。
"""

import contextlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

MAX_VOICES = 50
MAX_BINDINGS = 200
BINDING_SCOPES = ("group", "private", "persona", "platform")
_SCOPE_LABELS = {
    "group": "群聊",
    "private": "私聊",
    "persona": "人设",
    "platform": "平台",
}
_NAME_MAX = 24
_NOTE_MAX = 60
_TARGET_MAX = 120
_ID_PATTERN = re.compile(
    r"[A-Za-z0-9_\-]{16,64}"
)  # Fish 的音色 ID 是 32 位字母数字，这里放宽一点，只拦明显的手误
_FILE_VERSION = 2


class VoiceLibraryError(ValueError):
    """输入有问题（名称 / 音色 ID / 备注 / 绑定目标不合法、找不到、库满了）。消息可以直接回给用户。"""


@dataclass
class Voice:
    id: str
    note: str = ""


@dataclass
class VoiceBinding:
    scope: str  # "group" | "private" | "persona" | "platform"
    target: str  # 规范化后的目标标识（如 "123456"、"qq:123456"、"猫娘"、"telegram"）
    voice: str  # 音色库中的音色名称
    note: str = ""


def parse_voice_id(text) -> str:
    """取出音色 ID：可以直接给 ID，也可以贴整个音色页面地址（https://fish.audio/m/<ID>）。"""
    value = str(text or "").strip().strip("<>\"'")
    value = re.split(r"[?#]", value, maxsplit=1)[0].rstrip("/").rsplit("/", 1)[-1]
    if not _ID_PATTERN.fullmatch(value):
        raise VoiceLibraryError(
            "音色 ID 看起来不对：应该是音色页面地址末尾那串 32 位字母数字，也可以直接贴整个地址"
        )
    return value


def clean_name(text) -> str:
    name = str(text or "").strip()
    if not name:
        raise VoiceLibraryError("名称不能为空")
    if len(name) > _NAME_MAX:
        raise VoiceLibraryError(f"名称太长了（最多 {_NAME_MAX} 个字）")
    if any(ch.isspace() for ch in name):
        raise VoiceLibraryError("名称里不能有空格")
    if name.isdigit():
        raise VoiceLibraryError("名称不能是纯数字")
    return name


def clean_note(text) -> str:
    note = " ".join(str(text or "").split())  # 换行、连续空格都压成一个空格
    if len(note) > _NOTE_MAX:
        raise VoiceLibraryError(f"备注太长了（最多 {_NOTE_MAX} 个字）")
    return note


def clean_scope(scope) -> str:
    value = str(scope or "").strip().lower()
    if value not in BINDING_SCOPES:
        raise VoiceLibraryError("绑定类型不支持，请选择群聊、私聊、人设或平台")
    return value


def clean_target(scope: str, text) -> str:
    """校验并整理绑定目标；支持直接粘贴 AstrBot 的 unified_msg_origin（平台:消息类型:ID）。"""
    scope = clean_scope(scope)
    label = _SCOPE_LABELS[scope]
    if scope == "persona":
        value = " ".join(str(text or "").split())
        if not value:
            raise VoiceLibraryError("请填写或选择要绑定的人设名称")
        if value == "[%None]":
            raise VoiceLibraryError("不能绑定到「禁用人设」标识")
        if len(value) > _TARGET_MAX:
            raise VoiceLibraryError(f"人设名称太长了（最多 {_TARGET_MAX} 个字）")
        return value

    value = str(text or "").strip()
    if not value:
        raise VoiceLibraryError(f"请填写要绑定的{label}标识")
    if len(value) > _TARGET_MAX:
        raise VoiceLibraryError(f"{label}标识太长了（最多 {_TARGET_MAX} 个字）")
    if any(ch.isspace() for ch in value):
        raise VoiceLibraryError(f"{label}标识里不能有空格")

    if scope == "platform":
        if ":" in value:
            value = value.split(":", 1)[0].strip()
        if not value:
            raise VoiceLibraryError(
                "请填写有效的平台名（例如 qq、aiocqhttp、telegram）"
            )
        return value

    # group / private：兼容粘贴 "平台:GroupMessage:群号" 或 "平台:g:群号"
    parts = value.split(":", 2)
    if len(parts) == 3:
        plat, kind, sid = (p.strip() for p in parts)
        if not plat or not sid:
            raise VoiceLibraryError(f"{label}标识格式不对")
        low_kind = kind.lower()
        if low_kind in ("groupmessage", "g"):
            if scope != "group":
                raise VoiceLibraryError("这是群聊会话标识，请把绑定类型选为「群聊」")
            value = f"{plat}:{sid}"
        elif low_kind in ("friendmessage", "privatemessage", "othermessage", "p"):
            if scope != "private":
                raise VoiceLibraryError("这是私聊会话标识，请把绑定类型选为「私聊」")
            value = f"{plat}:{sid}"
        else:
            raise VoiceLibraryError(
                f"认不出会话类型「{kind}」，可直接填{label}号（或 平台:{label}号）"
            )
    elif len(parts) == 2:
        plat, sid = (p.strip() for p in parts)
        if not plat or not sid or ":" in sid:
            raise VoiceLibraryError(
                f"{label}标识格式应为「{label}号」或「平台:{label}号」"
            )
        value = f"{plat}:{sid}"
    return value


def _binding_key(scope: str, target: str) -> tuple[str, str]:
    return (scope, target.casefold())


class VoiceLibrary:
    def __init__(self, path: "Path | None" = None):
        self.path = path
        self._voices: dict[str, Voice] = {}  # 名称 -> 音色（保持添加顺序）
        self._active = ""  # 全局默认使用的名称；空 = 没选
        self._bindings: dict[tuple[str, str], VoiceBinding] = {}

    # ---------- 查询 ----------
    @property
    def active_name(self) -> str:
        return self._active if self._active in self._voices else ""

    @property
    def active_id(self) -> str:
        """当前选中的全局默认音色 ID；没选就是空字符串（调用方再退回到设置页里的默认音色）。"""
        voice = self._voices.get(self._active)
        return voice.id if voice else ""

    @property
    def has_bindings(self) -> bool:
        return bool(self._bindings)

    def has_scope(self, scope: str) -> bool:
        return any(b.scope == scope for b in self._bindings.values())

    def items(self) -> "list[tuple[str, Voice]]":
        return list(self._voices.items())

    def bindings(self) -> "list[VoiceBinding]":
        return [b for b in self._bindings.values() if b.voice in self._voices]

    def get(self, key) -> "tuple[str, Voice]":
        name = self._resolve(key)
        return name, self._voices[name]

    def __len__(self) -> int:
        return len(self._voices)

    def _find_name(self, key: str) -> str:
        key = str(key or "").strip()
        if key in self._voices:
            return key
        low = key.casefold()
        for name in self._voices:
            if name.casefold() == low:
                return name
        return ""

    def _resolve(self, key) -> str:
        """按名称匹配，保留原来的大小写。"""
        found = self._find_name(key)
        if found:
            return found
        raise VoiceLibraryError(
            f"音色库里没有「{str(key or '').strip()}」，刷新控制台看看是不是已经被删了"
        )

    def match_binding(
        self,
        *,
        is_group: bool = False,
        chat_id: str = "",
        platform_id: str = "",
        platform_name: str = "",
        persona_id: str = "",
    ) -> "tuple[VoiceBinding, Voice] | None":
        """按「群聊/私聊（含平台限定优先） → 人设 → 平台」顺序查找匹配的绑定。"""
        if not self._bindings:
            return None

        candidates: list[tuple[str, str]] = []
        chat = str(chat_id or "").strip()
        pid = str(platform_id or "").strip()
        pname = str(platform_name or "").strip()
        persona = " ".join(str(persona_id or "").split())

        if chat:
            chat_scope = "group" if is_group else "private"
            if pid:
                candidates.append(_binding_key(chat_scope, f"{pid}:{chat}"))
            if pname and pname.casefold() != pid.casefold():
                candidates.append(_binding_key(chat_scope, f"{pname}:{chat}"))
            candidates.append(_binding_key(chat_scope, chat))

        if persona and persona != "[%None]":
            candidates.append(_binding_key("persona", persona))

        if pid:
            candidates.append(_binding_key("platform", pid))
        if pname and pname.casefold() != pid.casefold():
            candidates.append(_binding_key("platform", pname))

        for key in candidates:
            binding = self._bindings.get(key)
            if binding is not None:
                voice = self._voices.get(binding.voice)
                if voice is not None:
                    return binding, voice
        return None

    def match_chat_binding(
        self,
        *,
        is_group: bool = False,
        chat_id: str = "",
        platform_id: str = "",
        platform_name: str = "",
    ) -> "tuple[VoiceBinding, Voice] | None":
        """仅检查最高优先级的群聊/私聊绑定（命中时无需再去查人设管理器）。"""
        if not chat_id or not self._bindings:
            return None
        return self.match_binding(
            is_group=is_group,
            chat_id=chat_id,
            platform_id=platform_id,
            platform_name=platform_name,
        )

    # ---------- 修改（内存里改，调用方负责 save） ----------
    def add(self, name, voice, note=None, *, old_name=None) -> "tuple[str, bool]":
        """保存或修改音色。

        - old_name 不传：同名（不分大小写）就覆盖，返回 (名称, 是不是覆盖)；
        - old_name 传入：编辑原音色（支持直接改名，保持原有排序、激活态与全部绑定）。
        note 不传（None）：新音色没有备注，覆盖/编辑时沿用原来的备注；传空字符串 = 清空备注。
        """
        name = clean_name(name)
        voice_id = parse_voice_id(voice)
        note = None if note is None else clean_note(note)

        if old_name is not None and str(old_name).strip():
            prev_name = self._resolve(old_name)
            conflict = self._find_name(name)
            if conflict and conflict != prev_name:
                raise VoiceLibraryError(f"已经有名为「{conflict}」的音色了，换个名字吧")
            old = self._voices[prev_name]
            updated = Voice(voice_id, old.note if note is None else (note or ""))
            if name == prev_name:
                self._voices[prev_name] = updated
            else:
                self._voices = {
                    (name if k == prev_name else k): (updated if k == prev_name else v)
                    for k, v in self._voices.items()
                }
                if self._active == prev_name:
                    self._active = name
                for b in self._bindings.values():
                    if b.voice == prev_name:
                        b.voice = name
            return name, True

        existing = self._find_name(name)
        if existing:
            name = existing  # 已有同名：沿用原来的写法，避免出现只差大小写的两条
        elif len(self._voices) >= MAX_VOICES:
            raise VoiceLibraryError(f"音色库最多存 {MAX_VOICES} 个，先删掉不用的")
        old = self._voices.get(name)
        self._voices[name] = Voice(
            voice_id, old.note if old and note is None else (note or "")
        )
        return name, old is not None

    def use(self, key) -> str:
        name = self._resolve(key)
        self._active = name
        return name

    def clear_active(self) -> None:
        self._active = ""

    def remove(self, key) -> str:
        name = self._resolve(key)
        del self._voices[name]
        if self._active == name:
            self._active = ""
        for bkey in [k for k, b in self._bindings.items() if b.voice == name]:
            del self._bindings[bkey]
        return name

    # ---------- 绑定管理 ----------
    def bind(
        self,
        scope,
        target,
        voice_key,
        note=None,
        *,
        old_scope=None,
        old_target=None,
    ) -> "tuple[VoiceBinding, bool]":
        """新增或更新一条音色绑定。支持编辑时修改绑定类型或目标（传入 old_scope / old_target）。"""
        scope = clean_scope(scope)
        target = clean_target(scope, target)
        voice_name = self._resolve(voice_key)
        cleaned_note = None if note is None else clean_note(note)
        key = _binding_key(scope, target)

        old_key = None
        old_binding = None
        if old_scope is not None and old_target is not None and str(old_target).strip():
            prev_scope = clean_scope(old_scope)
            prev_target = clean_target(prev_scope, old_target)
            candidate_key = _binding_key(prev_scope, prev_target)
            if candidate_key in self._bindings:
                old_key = candidate_key
                old_binding = self._bindings[old_key]

        existing = self._bindings.get(key)
        if existing is None and old_key is None and len(self._bindings) >= MAX_BINDINGS:
            raise VoiceLibraryError(f"最多添加 {MAX_BINDINGS} 条绑定规则，先删掉不用的")

        base = existing or old_binding
        final_note = (
            base.note if base and cleaned_note is None else (cleaned_note or "")
        )
        record = VoiceBinding(
            scope=scope, target=target, voice=voice_name, note=final_note
        )

        if old_key is not None and old_key != key:
            if key in self._bindings:
                del self._bindings[old_key]
                self._bindings[key] = record
            else:
                self._bindings = {
                    (key if k == old_key else k): (record if k == old_key else v)
                    for k, v in self._bindings.items()
                }
            return record, True

        replaced = existing is not None
        self._bindings[key] = record
        return record, replaced

    def unbind(self, scope, target) -> VoiceBinding:
        scope = clean_scope(scope)
        raw_target = str(target or "").strip()
        key = _binding_key(scope, raw_target)
        if key not in self._bindings:
            target_clean = clean_target(scope, raw_target)
            key = _binding_key(scope, target_clean)
        binding = self._bindings.pop(key, None)
        if binding is None:
            raise VoiceLibraryError("没有找到这条绑定规则，可能已经被删除了")
        return binding

    # ---------- 落盘 ----------
    def save(self) -> None:
        if self.path is None:
            return
        voices = list(
            self._voices.items()
        )  # 先拿一份快照：save 常在线程里跑，别在遍历字典的时候被别处改了
        valid_names = {name for name, _ in voices}
        bindings = [
            {
                "scope": b.scope,
                "target": b.target,
                "voice": b.voice,
                "note": b.note,
            }
            for b in list(self._bindings.values())
            if b.voice in valid_names
        ]
        data = {
            "version": _FILE_VERSION,
            "active": self.active_name,
            "voices": [
                {"name": name, "id": v.id, "note": v.note} for name, v in voices
            ],
            "bindings": bindings,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # 写到一半断电也不会弄坏旧文件

    def load(self) -> int:
        """读回已保存的音色与绑定，返回音色条数。兼容 v1 文件；文件损坏时挪到 .bad，从空白开始。"""
        if self.path is None or not self.path.exists():
            return 0
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            voices = {
                clean_name(item["name"]): Voice(
                    parse_voice_id(item["id"]), str(item.get("note") or "")[:_NOTE_MAX]
                )
                for item in data["voices"]
            }
            active = str(data.get("active") or "")
            raw_bindings = data.get("bindings") or []
            if not isinstance(raw_bindings, list):
                raise TypeError("bindings must be a list")
            name_map = {name.casefold(): name for name in voices}
            bindings: dict[tuple[str, str], VoiceBinding] = {}
            for entry in raw_bindings:
                if not isinstance(entry, dict):
                    continue
                with contextlib.suppress(VoiceLibraryError, KeyError, TypeError):
                    scope = clean_scope(entry.get("scope"))
                    target = clean_target(scope, entry.get("target"))
                    vname = name_map.get(
                        str(entry.get("voice") or "").strip().casefold()
                    )
                    if vname and len(bindings) < MAX_BINDINGS:
                        note = clean_note(entry.get("note") or "")
                        bindings[_binding_key(scope, target)] = VoiceBinding(
                            scope=scope, target=target, voice=vname, note=note
                        )
        except Exception:  # noqa: BLE001
            with contextlib.suppress(OSError):
                os.replace(self.path, self.path.with_name(self.path.name + ".bad"))
            return 0
        self._voices = voices
        self._active = name_map.get(active.strip().casefold(), "")
        self._bindings = bindings
        return len(voices)
