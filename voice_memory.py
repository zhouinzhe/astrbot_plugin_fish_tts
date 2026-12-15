"""语音记忆：记下机器人以语音形式发出的内容，被人引用时能找回来。

纯 Python，不依赖 AstrBot，方便单独测试。这里只管三件事：
1. 按会话存最近的语音文本（内存 + JSON 落盘，重启不丢）；
2. 按「消息 ID」或「发送时间」找回某条语音；
3. 找不到或拿不准时老实说拿不准，绝不乱猜。
"""

import contextlib
import json
import os
import re
import tempfile
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

_WS = re.compile(r"\s+")
_MAX_TEXT = 500  # 单条语音文本最多存多少字，防止 max_chars=0 时存进超长文本
_FILE_VERSION = 1


@dataclass
class VoiceRecord:
    text: str  # 实际朗读出去的文本（已过滤链接、表情等）
    ts: float  # 本机记录时间（秒）
    msg_id: str = ""  # 平台消息 ID；第一次被引用并识别成功后才会填上
    persistent: bool = True  # 关闭持久化期间的记录只在内存中使用


@dataclass
class Match:
    kind: str  # "id" 按消息 ID 命中 | "time" 按时间命中 | "ambiguous" 有多条拿不准 | "none" 没找到
    record: "VoiceRecord | None" = None
    candidates: list = field(default_factory=list)


class VoiceMemory:
    def __init__(self, path: "Path | None" = None, max_chats: int = 500):
        self.path = path
        self.max_chats = max_chats
        self.keep_seconds = 7 * 86400
        self.dirty = False
        self._chats: OrderedDict[str, list[VoiceRecord]] = OrderedDict()

    # ---------- 写入 ----------
    def add(
        self,
        chat: str,
        text: str,
        *,
        ts: "float | None" = None,
        per_chat: int = 30,
        keep_seconds: float | None = None,
        persistent: bool = True,
    ) -> "VoiceRecord | None":
        text = _WS.sub(" ", text or "").strip()
        if not chat or not text:
            return None
        if len(text) > _MAX_TEXT:
            text = text[:_MAX_TEXT] + "…"
        now = time.time() if ts is None else ts
        if keep_seconds is not None:
            self.keep_seconds = keep_seconds
        rec = VoiceRecord(text=text, ts=now, persistent=persistent)
        records = self._chats.setdefault(chat, [])
        records.append(rec)
        self._chats.move_to_end(chat)
        self._trim(records, per_chat, self.keep_seconds, now)
        while len(self._chats) > self.max_chats:
            self._chats.popitem(last=False)
        self.dirty = True
        return rec

    def bind(self, rec: VoiceRecord, msg_id: str) -> None:
        """把平台消息 ID 记到这条语音上，以后再被引用就能按 ID 精确命中。"""
        msg_id = str(msg_id or "")
        if msg_id and rec.msg_id != msg_id:
            rec.msg_id = msg_id
            self.dirty = True

    @staticmethod
    def _trim(records: list, per_chat: int, keep_seconds: float, now: float) -> None:
        records[:] = [r for r in records if now - r.ts <= keep_seconds][
            -max(1, per_chat) :
        ]

    # ---------- 查询 ----------
    def _live(self, chat: str, now: float) -> list[VoiceRecord]:
        # 不能只在启动和新增语音时清理：一个长期沉默的群也可能收到引用。
        return [r for r in self._chats.get(chat, ()) if now - r.ts <= self.keep_seconds]

    def recent(
        self, chat: str, limit: int, within_seconds: float, now: "float | None" = None
    ) -> list:
        """最近 within_seconds 秒内的语音，由旧到新，最多 limit 条。"""
        now = time.time() if now is None else now
        records = [r for r in self._live(chat, now) if now - r.ts <= within_seconds]
        return records[-max(1, limit) :]

    def find(
        self,
        chat: str,
        *,
        msg_id: str = "",
        ts: "float | None" = None,
        tolerance: float = 30.0,
        min_gap: float = 3.0,
    ) -> Match:
        """找被引用的那条语音。

        1. 消息 ID 已经绑定过：精确命中；
        2. 否则按「被引用消息的发送时间」找最近的一条（只在还没绑定 ID 的记录里找）；
           如果最近的两条差距太小（< min_gap 秒），说明分不清，返回 ambiguous 而不是瞎猜。
        """
        now = time.time()
        records = self._live(chat, now)
        msg_id = str(msg_id or "")
        if msg_id:
            for rec in reversed(records):
                if rec.msg_id == msg_id:
                    return Match("id", rec)
        if ts is None or now - ts > self.keep_seconds:
            return Match("none")
        near = sorted(
            (
                (abs(r.ts - ts), r)
                for r in records
                if not r.msg_id and abs(r.ts - ts) <= tolerance
            ),
            key=lambda pair: pair[0],
        )
        if not near:
            return Match("none")
        if len(near) > 1 and near[1][0] - near[0][0] < min_gap:
            return Match("ambiguous", None, [r for _, r in near])
        return Match("time", near[0][1])

    # ---------- 落盘 ----------
    def snapshot(self) -> dict:
        now = time.time()
        chats = {}
        for chat in self._chats:
            items = [
                {"t": r.text, "ts": r.ts, "id": r.msg_id}
                for r in self._live(chat, now)
                if r.persistent
            ]
            if items:
                chats[chat] = items
        return {"version": _FILE_VERSION, "chats": chats}

    @staticmethod
    def stage(path: Path, snapshot: dict) -> Path:
        """先写临时文件，允许调用方在提交前再次检查保存开关。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, filename = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
        tmp = Path(filename)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, ensure_ascii=False)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return tmp

    @staticmethod
    def write(path: Path, snapshot: dict) -> None:
        tmp = VoiceMemory.stage(path, snapshot)
        try:
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    def save(self) -> None:
        if self.path is None:
            return
        snapshot = self.snapshot()
        self.write(self.path, snapshot)
        self.dirty = False

    def load(self, merge: bool = False) -> int:
        """从磁盘读回记录，返回读到的条数。文件损坏时挪到 .bad，从空白开始。

        merge=True：内存里已有的记录保留，和磁盘上的合并（按时间排序）；默认是用磁盘内容替换内存。
        """
        if self.path is None or not self.path.exists():
            return 0
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            chats = data["chats"]
            loaded: OrderedDict[str, list[VoiceRecord]] = OrderedDict()
            for chat, items in chats.items():
                records = []
                for item in items:
                    text = _WS.sub(" ", str(item["t"])).strip()
                    if text:
                        records.append(
                            VoiceRecord(
                                text=text,
                                ts=float(item["ts"]),
                                msg_id=str(item.get("id") or ""),
                            )
                        )
                if records:
                    loaded[str(chat)] = records
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            with contextlib.suppress(OSError):
                os.replace(self.path, self.path.with_name(self.path.name + ".bad"))
            return 0
        from_disk = sum(len(v) for v in loaded.values())
        if merge:
            for chat, records in self._chats.items():
                merged = loaded.setdefault(chat, [])
                merged.extend(records)
                merged.sort(key=lambda r: r.ts)
            self.dirty = True  # 合并后的内容要写回磁盘
        self._chats = loaded
        return from_disk

    def prune(self, per_chat: int, keep_seconds: float) -> None:
        """根据最新的保留策略裁剪现有记录。"""
        self.keep_seconds = keep_seconds
        now = time.time()
        for chat in list(self._chats):
            before = len(self._chats[chat])
            self._trim(self._chats[chat], per_chat, keep_seconds, now)
            if len(self._chats[chat]) != before:
                self.dirty = True
            if not self._chats[chat]:
                del self._chats[chat]
        while len(self._chats) > self.max_chats:
            self._chats.popitem(last=False)
            self.dirty = True
