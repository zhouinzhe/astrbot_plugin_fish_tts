"""main.py 里的纯文本逻辑：朗读字数、整理朗读文本、要不要转语音。"""

import main
from fish_client import FishConfig


def settings(**kw):
    plugin = main.FishTTSPlugin.__new__(main.FishTTSPlugin)
    plugin.config = {"emotion": {"tag_mode": kw.pop("tag_mode", "english")}}
    plugin._pat_raw, plugin._pat_compiled, plugin._bad_patterns = (), (), set()
    plugin._extra_raw, plugin._extra_val, plugin._warned = None, {}, set()

    class _Voices:
        active_id = ""

    plugin.voices = _Voices()
    cfg = plugin._settings()
    return main.replace(cfg, **kw) if kw else cfg


def test_speech_len():
    assert main._speech_len("你好，世界！") == 4
    assert main._speech_len("Hello world, how are you?") == 5
    assert main._speech_len("我在2026年买了iPhone 16") == 8


def test_prepare_strips_links_and_tags():
    cfg = settings()
    spoken, plain, urls, has_code, has_at = main._prepare(
        "[happy] 看这里 https://a.com/x 😀 [注意]", cfg
    )
    assert spoken == "[happy] 看这里 注意"
    assert plain == "看这里 [注意]"
    assert urls == ["https://a.com/x"] and not has_code and not has_at


def test_decide_long_english_counts_words():
    cfg = settings(max_chars=20)
    chain = [
        main.Comp.Plain(
            text="This sentence has quite a few letters but only twelve words in it ok"
        )
    ]
    assert main.FishTTSPlugin._decide(chain, cfg) is not None
    chain = [main.Comp.Plain(text="字" * 21)]
    assert main.FishTTSPlugin._decide(chain, cfg) is None


def test_defaults():
    cfg = settings()
    assert isinstance(cfg.fish, FishConfig) and cfg.fish.cache is True
    assert cfg.emotion.mode == "english"
