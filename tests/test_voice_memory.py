import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch

import astrbot.api.message_components as Comp

from .. import memory_context
from ..memory_context import MemoryContext
from ..voice_memory import VoiceMemory


def config(**changes):
    values = {
        "memory": True,
        "memory_persist": True,
        "memory_size": 30,
        "memory_keep_hours": 1,
        "inject_quote": True,
        "recent_mode": "keywords",
        "recent_keywords": ("语音",),
        "recent_count": 3,
        "recent_minutes": 120,
        "match_tolerance": 30,
        "quote_note": "引用：{text}",
        "recent_note": "最近：{list}",
    }
    return SimpleNamespace(**{**values, **changes})


def test_find_by_time_and_id():
    mem = VoiceMemory()
    start = time.time() - 100
    a = mem.add("c", "第一条", ts=start)
    mem.add("c", "第二条", ts=start + 100)
    hit = mem.find("c", ts=start + 5)
    assert hit.kind == "time" and hit.record is a
    mem.bind(a, "m1")
    assert mem.find("c", msg_id="m1").record is a


def test_ambiguous():
    mem = VoiceMemory()
    start = time.time() - 1
    mem.add("c", "一", ts=start)
    mem.add("c", "二", ts=start + 1)
    assert mem.find("c", ts=start + 0.5).kind == "ambiguous"


def test_persist_merge(tmp_path):
    path = tmp_path / "m.json"
    mem = VoiceMemory(path)
    mem.add("c", "旧的", ts=1e12)
    mem.save()
    mem2 = VoiceMemory(path)
    mem2.add("c", "新的", ts=1e12 + 1)
    assert mem2.load(merge=True) == 1
    assert [r.text for r in mem2.recent("c", 10, float("inf"), now=1e12 + 2)] == [
        "旧的",
        "新的",
    ]


def test_expired_records_are_not_recalled():
    mem = VoiceMemory()
    old = time.time() - 3601
    rec = mem.add("c", "已绑定", ts=old, keep_seconds=3600)
    mem.bind(rec, "id")
    mem.add("c", "未绑定", ts=old, keep_seconds=3600)
    assert mem.find("c", msg_id="id").kind == "none"
    assert mem.find("c", ts=old).kind == "none"
    assert not mem.recent("c", 3, float("inf"))
    assert not mem.snapshot()["chats"]


def test_disable_cancels_pending_save(tmp_path):
    async def run():
        path = tmp_path / "memory.json"
        ctx = MemoryContext(path, config())
        ctx.remember("c", "保存前")
        timer = ctx._timer
        ctx.configure(config(memory_persist=False))
        assert timer.cancelled()
        ctx.remember("c", "仅内存")
        await ctx.close()
        assert not path.exists()

    asyncio.run(run())


def test_disable_during_write_keeps_previous_file(tmp_path, monkeypatch):
    async def run():
        path = tmp_path / "memory.json"
        original = VoiceMemory(path)
        original.add("c", "已保存")
        original.save()
        ctx = MemoryContext(path, config())
        loop = asyncio.get_running_loop()
        stage = VoiceMemory.stage

        def disable_before_commit(path, snapshot):
            tmp = stage(path, snapshot)
            loop.call_soon_threadsafe(ctx.configure, config(memory_persist=False))
            return tmp

        monkeypatch.setattr(VoiceMemory, "stage", staticmethod(disable_before_commit))
        ctx.remember("c", "未提交")
        await ctx.close()
        assert VoiceMemory(path).load() == 1
        assert list(tmp_path.iterdir()) == [path]

    asyncio.run(run())


def test_enable_persistence_merges_old_data_without_saving_private_records(tmp_path):
    async def run():
        path = tmp_path / "memory.json"
        old = VoiceMemory(path)
        old.add("c", "旧的")
        old.save()
        ctx = MemoryContext(path, config(memory_persist=False))
        ctx.remember("c", "仅内存")
        ctx.configure(config())
        ctx.remember("c", "新的")
        await ctx.close()
        loaded = VoiceMemory(path)
        assert loaded.load() == 2
        assert [r.text for r in loaded.recent("c", 10, 60)] == ["旧的", "新的"]

    asyncio.run(run())


def test_inject_quote_and_recent_respect_new_retention():
    async def run():
        ctx = MemoryContext(None, config(memory_keep_hours=2))
        timestamp = time.time() - 4000
        ctx.memory.add("c", "历史语音", ts=timestamp, keep_seconds=7200)
        reply = Comp.Reply(
            id="mid", sender_id="bot", chain=[Comp.Record()], time=timestamp
        )
        event = SimpleNamespace(
            message_obj=SimpleNamespace(message=[reply]),
            message_str="语音",
            get_self_id=lambda: "bot",
            get_platform_name=lambda: "test",
        )
        req = SimpleNamespace(extra_user_content_parts=[])
        with patch.object(memory_context, "chat_key", return_value="c"):
            await ctx.inject(event, req)
            await ctx.inject(event, req)
            assert [p.text for p in req.extra_user_content_parts] == ["引用：历史语音"]
            assert ctx.memory.find("c", msg_id="mid").kind == "id"
            ctx.configure(config(memory_keep_hours=1))
            req.extra_user_content_parts.clear()
            await ctx.inject(event, req)
            assert "没有被记录" in req.extra_user_content_parts[0].text
            event.message_obj.message.clear()
            req.extra_user_content_parts.clear()
            await ctx.inject(event, req)
            assert not req.extra_user_content_parts
            ctx.remember("c", "新语音")
            await ctx.inject(event, req)
            assert "新语音" in req.extra_user_content_parts[0].text
        await ctx.close()

    asyncio.run(run())
