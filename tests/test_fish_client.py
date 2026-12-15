import asyncio
import os
import time
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from .. import fish_client as fc
from ..settings import build_settings


def cfg(**kw):
    return replace(build_settings({}).fish, api_key="k" * 16, **kw)


def test_endpoint():
    assert fc.endpoint("") == "https://api.fish.audio/v1/tts"
    assert fc.endpoint("https://w.example.com/v1/") == "https://w.example.com/v1/tts"
    assert fc.endpoint("https://w.example.com/v1/tts") == "https://w.example.com/v1/tts"


def test_payload_only_changed_fields():
    assert fc.build_payload("hi", cfg()) == {"text": "hi", "format": "mp3"}
    p = fc.build_payload(
        "hi", cfg(speed=1.2, extra_body={"text": "x", "format": "wav", "foo": 1})
    )
    assert p == {"text": "hi", "format": "mp3", "prosody": {"speed": 1.2}, "foo": 1}


def test_extra_body_cannot_replace_voice():
    extra = {"reference_id": "other"}
    voice = cfg(reference_id="selected", extra_body=extra)
    assert fc.build_payload("hi", voice)["reference_id"] == "selected"
    assert "reference_id" not in fc.build_payload("hi", cfg(extra_body=extra))


def test_each_synthesis_gets_its_own_audio(tmp_path):
    tts = fc.FishTTS(tmp_path)
    tts._request = AsyncMock(side_effect=[b"first", b"second", b"third"])

    async def run():
        first = await tts.synthesize("晚安", cfg())
        pair = await asyncio.gather(*(tts.synthesize("晚安", cfg()) for _ in range(2)))
        return [first, *pair]

    paths = asyncio.run(run())
    assert tts._request.await_count == len(set(paths)) == 3
    assert all(p.parent == tmp_path and p.suffix == ".mp3" for p in paths)
    assert [p.read_bytes() for p in paths] == [b"first", b"second", b"third"]
    assert set(tmp_path.iterdir()) == set(paths)


def test_short_timeout_still_attempts_request(tmp_path):
    tts = fc.FishTTS(tmp_path)
    tts._once = AsyncMock(return_value=b"audio")
    path = asyncio.run(tts.synthesize("短句", cfg(timeout=0.25)))
    assert path.read_bytes() == b"audio"
    assert 0 < tts._once.await_args.args[-1] <= 0.25


def test_cleanup_old_audio_only(tmp_path):
    tts = fc.FishTTS(tmp_path)
    old = tmp_path / "fish_tts_old.wav"
    other = tmp_path / "unrelated.mp3"
    fresh = tmp_path / "fish_tts_fresh.opus"
    fresh.touch()
    timestamp = time.time() - 3601
    for path in (old, other):
        path.touch()
        os.utime(path, (timestamp, timestamp))
    tts._cleanup()
    assert set(tmp_path.iterdir()) == {fresh, other}


def test_failed_write_leaves_no_file(tmp_path):
    tts = fc.FishTTS(tmp_path)
    with pytest.raises(TypeError):
        tts._save("mp3", None)  # 模拟创建文件之后写入失败
    assert not list(tmp_path.iterdir())


def test_cancelled_write_removes_completed_audio(tmp_path, monkeypatch):
    tts = fc.FishTTS(tmp_path)
    tts._request = AsyncMock(return_value=b"audio")

    async def run():
        loop = asyncio.get_running_loop()
        pending = loop.create_future()
        with monkeypatch.context() as patch:
            patch.setattr(loop, "run_in_executor", lambda *args: pending)
            task = asyncio.create_task(tts.synthesize("取消", cfg()))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        path = tts._save("mp3", b"audio")
        pending.set_result(path)
        await asyncio.sleep(0)
        assert not path.exists()

    asyncio.run(run())


def test_real_http_paths(tmp_path):
    """用本地 aiohttp 服务器走一遍真实请求：5xx 重试成功、200 却返回 JSON 时报错、超时。"""
    from aiohttp import web

    hits = {"n": 0}

    async def tts(request):
        hits["n"] += 1
        body = await request.json()
        assert request.headers["Authorization"].startswith("Bearer ")
        if body["text"] == "json":
            return web.json_response({"error": "x"})
        if body["text"] == "slow":
            await asyncio.sleep(3)
        if hits["n"] == 1:
            return web.Response(status=503, text="busy")
        return web.Response(body=b"ID3", content_type="audio/mpeg")

    async def run():
        app = web.Application()
        app.router.add_post("/v1/tts", tts)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        client = fc.FishTTS(tmp_path)
        try:
            path = await client.synthesize("hi", cfg(api_base=base))
            assert path.read_bytes() == b"ID3" and hits["n"] == 2
            with pytest.raises(fc.FishError, match="不是音频"):
                await client.synthesize("json", cfg(api_base=base))
            with pytest.raises(fc.FishError, match="超时"):
                await client.synthesize(
                    "slow", cfg(api_base=base, timeout=1.5, retries=0)
                )
            assert list(tmp_path.iterdir()) == [path]
        finally:
            await client.close()
            await runner.cleanup()

    asyncio.run(run())
