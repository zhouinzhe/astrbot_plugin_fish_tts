import asyncio

import fish_client as fc


def cfg(**kw):
    return fc.FishConfig(api_key="k" * 16, **kw)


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


def test_cache_key_ignores_api_key():
    p = fc.build_payload("hi", cfg())
    assert fc.cache_key(p, cfg()) == fc.cache_key(p, fc.FishConfig(api_key="z" * 16))
    assert fc.cache_key(p, cfg()) != fc.cache_key(p, cfg(model="s2-pro"))


def test_cache_hit_skips_request(tmp_path):
    tts = fc.FishTTS(tmp_path)
    calls = []

    async def fake_request(url, headers, body, config):
        calls.append(body)
        return b"ID3audio"

    tts._request = fake_request
    first = asyncio.run(tts.synthesize("晚安", cfg()))
    second = asyncio.run(tts.synthesize("晚安", cfg()))
    third = asyncio.run(tts.synthesize("晚安", cfg(), use_cache=False))
    assert first == second and len(calls) == 2
    assert third != first and third.read_bytes() == b"ID3audio"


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
            path = await client.synthesize("hi", cfg(api_base=base, cache=False))
            assert path.read_bytes() == b"ID3" and hits["n"] == 2
            try:
                await client.synthesize("json", cfg(api_base=base, cache=False))
                raise AssertionError("应该报错")
            except fc.FishError as exc:
                assert "不是音频" in str(exc)
            try:
                await client.synthesize(
                    "slow", cfg(api_base=base, cache=False, timeout=1.5, retries=0)
                )
                raise AssertionError("应该超时")
            except fc.FishError as exc:
                assert "超时" in str(exc)
        finally:
            await client.close()
            await runner.cleanup()

    asyncio.run(run())
