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


def test_prepare_and_decide_with_scoped_tags():
    cfg = settings(max_chars=5)
    chain = [
        main.Comp.Plain(text="> [happy] <Whisper>你好</Whisper> <slow>世界</slow>")
    ]
    plan = main.decide(chain, cfg)
    assert plan is not None
    assert plan.spoken == "[happy] <whisper>你好</whisper> <slow>世界</slow>"
    assert plan.plain == "你好 世界"
    assert main._speech_len(plan.plain) == 4


def test_decide_only_scoped_tags_returns_none():
    cfg = settings()
    chain = [main.Comp.Plain(text="<whisper></whisper>")]
    assert main.decide(chain, cfg) is None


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


def test_markdown_and_parenthesized_url_preserved():
    cfg = settings()
    spoken, plain, urls, _, _ = main._prepare(
        "### 标题\n明天 **15~22** 度，推荐 ~~旧版~~ 学习 C#，2*3=6，详见 https://en.wikipedia.org/wiki/Python_(programming_language) 。",
        cfg,
    )
    assert "15~22" in plain and "1522" not in plain
    assert "C#" in plain and "2*3=6" in plain
    assert "**" not in plain and "~~" not in plain and "###" not in plain
    assert urls == ["https://en.wikipedia.org/wiki/Python_(programming_language)"]
    assert "programming_language" not in spoken
