from .. import emotion as e


def strip(text, mode="english"):
    return e.strip(text, e.make_rules(mode))


def test_basic_tags_removed():
    assert strip("[happy] 你好") == "你好"
    assert strip("[sad][whispering] 嗯") == "嗯"
    assert strip("[slightly sad] 哦", "whitelist") == "哦"


def test_not_tags():
    for text in [
        "见[1]",
        "arr[i]",
        "m[i][j]",
        "选项 [A] 和 [B]",
        "[TODO] 明天",
        "[OK] 好",
        "[链接](http://a.com)",
        "[CQ:at,qq=1]",
    ]:
        for mode in e.MODES:
            assert strip(text, mode) == text, (text, mode)


def test_english_mode_keeps_chinese_brackets():
    assert strip("[注意] 这是重点", "english") == "[注意] 这是重点"
    assert strip("[注意] 这是重点", "any") == "这是重点"
    assert strip("[tired, sighing] 唉", "english") == "唉"


def test_code_untouched():
    text = "用 `arr[happy]` 和\n```\n[happy]\n```\n[happy] 好"
    out = e.strip_outside_code(text, e.make_rules("english"))
    assert "`arr[happy]`" in out and "```\n[happy]\n```" in out and out.endswith("好")


def test_normalize_limits_and_fullwidth():
    rules = e.make_rules("english", max_tags=1)
    assert e.normalize("［happy］ 好 [sad] 坏", rules) == "[happy] 好  坏"


def test_unwrap_non_tags():
    rules = e.make_rules("english")
    assert (
        e.unwrap_non_tags("[注意] 选 [A] [happy] 好", rules) == "注意 选 A [happy] 好"
    )
