import asyncio
import copy
import os
import time
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from .. import fish_client as fc
from .. import settings as settings_mod
from ..settings import build_settings


def cfg(**kw):
    return replace(build_settings({}).fish, api_key="k" * 16, **kw)


def test_endpoint():
    assert fc.endpoint("") == "https://api.fish.audio/v1/tts"
    assert fc.endpoint("https://w.example.com/v1/") == "https://w.example.com/v1/tts"
    assert fc.endpoint("https://w.example.com/v1/tts") == "https://w.example.com/v1/tts"


def test_payload_only_changed_fields():
    assert fc.build_payload("hi", cfg(latency="balanced")) == {
        "text": "hi",
        "format": "mp3",
    }
    p = fc.build_payload(
        "hi",
        cfg(
            latency="balanced",
            speed=1.2,
            extra_body={"text": "x", "format": "wav", "foo": 1},
        ),
    )
    assert p == {"text": "hi", "format": "mp3", "prosody": {"speed": 1.2}, "foo": 1}


def test_extra_body_cannot_replace_voice():
    extra = {"reference_id": "other"}
    voice = cfg(reference_id="selected", extra_body=extra)
    assert fc.build_payload("hi", voice)["reference_id"] == "selected"
    assert "reference_id" not in fc.build_payload("hi", cfg(extra_body=extra))


def test_payload_latency_s3_pro_default():
    assert "latency" not in fc.build_payload("hi", cfg(latency="balanced"))
    assert fc.build_payload("hi", cfg(latency="low"))["latency"] == "low"
    assert fc.build_payload("hi", cfg(latency="normal"))["latency"] == "normal"
    s3_payload = fc.build_payload("hi", cfg(model="s3-pro", temperature=0.7, top_p=0.8))
    assert "temperature" not in s3_payload and "top_p" not in s3_payload
    s2_payload = fc.build_payload(
        "hi", cfg(model="s2.1-pro", temperature=0.7, top_p=0.8)
    )
    assert s2_payload["temperature"] == 0.7 and s2_payload["top_p"] == 0.8


def test_payload_language():
    assert "language" not in fc.build_payload("hi", cfg(language=""))
    assert "language" not in fc.build_payload("hi", cfg(language="   "))
    assert fc.build_payload("hi", cfg(language="ja"))["language"] == "ja"
    assert fc.build_payload("hi", cfg(language="  zh-TW  "))["language"] == "zh-TW"


def test_payload_normalize_loudness():
    assert "prosody" not in fc.build_payload(
        "hi", cfg(latency="balanced", normalize_loudness=True)
    )
    p = fc.build_payload("hi", cfg(latency="balanced", normalize_loudness=False))
    assert p["prosody"] == {"normalize_loudness": False}
    p_combo = fc.build_payload(
        "hi", cfg(latency="balanced", speed=1.25, volume=-2.0, normalize_loudness=False)
    )
    assert p_combo["prosody"] == {
        "speed": 1.25,
        "volume": -2.0,
        "normalize_loudness": False,
    }


def test_payload_quality_guard():
    assert "features" not in fc.build_payload("hi", cfg(quality_guard=False))
    assert fc.build_payload("hi", cfg(quality_guard=True))["features"] == [
        "quality-guard"
    ]


def test_payload_pronunciation_dictionary():
    for empty in (None, {}, []):
        assert "pronunciation_dictionary" not in fc.build_payload(
            "hi", cfg(pronunciation_dictionary=empty)
        )
    ref = {"id": "dict_123"}
    assert (
        fc.build_payload("hi", cfg(pronunciation_dictionary=ref))[
            "pronunciation_dictionary"
        ]
        == ref
    )
    rules = [{"word": "AstrBot", "pronunciation": "阿斯特机器人"}]
    assert (
        fc.build_payload("hi", cfg(pronunciation_dictionary=rules))[
            "pronunciation_dictionary"
        ]
        == rules
    )


def test_headers_s3_pro_models():
    h_pro = fc.build_headers(cfg(model="s3-pro"))
    assert h_pro["model"] == "s3-pro"
    assert h_pro["Authorization"] == f"Bearer {'k' * 16}"
    h_free = fc.build_headers(cfg(model="s3-pro-free"))
    assert h_free["model"] == "s3-pro-free"


def test_fish_config_backwards_compatible_defaults():
    legacy = fc.FishConfig(
        api_key="k" * 16,
        api_base=fc.DEFAULT_BASE,
        reference_id="",
        model="s3-pro",
        format="mp3",
        temperature=0.0,
        top_p=0.0,
        speed=1.0,
        volume=0.0,
        latency="balanced",
        normalize=True,
        extra_body={},
        retries=1,
        timeout=30.0,
    )
    assert legacy.language == ""
    assert legacy.normalize_loudness is True
    assert legacy.quality_guard is False
    assert legacy.pronunciation_dictionary is None


def test_settings_s3_pro_parsing(monkeypatch):
    schema = copy.deepcopy(settings_mod.SCHEMA)
    adv = schema["fish_advanced"]["items"]
    adv.setdefault("language", {"type": "string", "default": ""})
    adv.setdefault("normalize_loudness", {"type": "bool", "default": True})
    adv.setdefault("quality_guard", {"type": "bool", "default": False})
    adv.setdefault("pronunciation_dictionary", {"type": "text", "default": ""})
    monkeypatch.setattr(settings_mod, "SCHEMA", schema)

    s_empty = build_settings(
        {"fish_advanced": {"language": "  ", "pronunciation_dictionary": "  "}}
    )
    assert s_empty.fish.language == ""
    assert s_empty.fish.pronunciation_dictionary is None

    s_dict = build_settings(
        {
            "fish_advanced": {
                "language": " zh-TW ",
                "normalize_loudness": False,
                "quality_guard": True,
                "pronunciation_dictionary": '{"id": "dict_1"}',
            }
        }
    )
    assert s_dict.fish.language == "zh-TW"
    assert s_dict.fish.normalize_loudness is False
    assert s_dict.fish.quality_guard is True
    assert s_dict.fish.pronunciation_dictionary == {"id": "dict_1"}

    s_list = build_settings(
        {
            "fish_advanced": {
                "pronunciation_dictionary": '[{"word": "TTS", "pronunciation": "语音"}]'
            }
        }
    )
    assert s_list.fish.pronunciation_dictionary == [
        {"word": "TTS", "pronunciation": "语音"}
    ]

    for empty_json in ("{}", "[]"):
        s_zero = build_settings(
            {"fish_advanced": {"pronunciation_dictionary": empty_json}}
        )
        assert s_zero.fish.pronunciation_dictionary is None

    for bad in ("{not json", '"just a string"', "123", "null"):
        s_bad = build_settings({"fish_advanced": {"pronunciation_dictionary": bad}})
        assert s_bad.fish.pronunciation_dictionary is None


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
