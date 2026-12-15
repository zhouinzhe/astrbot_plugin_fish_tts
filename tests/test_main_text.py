"""朗读字数、过滤、语音判断与默认配置。"""

from dataclasses import replace

from .. import messages as main
from ..fish_client import FishConfig
from ..settings import build_settings


def settings(**kw):
    return replace(build_settings({}), **kw)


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
    assert main.decide(chain, cfg) is not None
    chain = [main.Comp.Plain(text="字" * 21)]
    assert main.decide(chain, cfg) is None


def test_defaults():
    cfg = settings()
    assert isinstance(cfg.fish, FishConfig)
    assert cfg.emotion.mode == "english"
