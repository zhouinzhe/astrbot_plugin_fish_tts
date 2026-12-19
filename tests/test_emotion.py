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
        "<div>hello</div>",
        "<span>hi</span>",
        "line1<br>line2",
        "<|speaker:0|> 你好",
        "<https://example.com>",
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
    assert (
        e.unwrap_non_tags("访问 m[i][j] 和 a[0][1]", rules) == "访问 m[i][j] 和 a[0][1]"
    )


# ---------- Fish Audio S3 Pro 成对作用域标签 ----------


def test_scoped_tags_export():
    assert e.SCOPED_TAGS == frozenset(
        {"whisper", "emphasis", "soft", "fast", "slow", "stress", "forceful"}
    )


def test_has_tags_bracket_and_scoped():
    rules = e.make_rules("english")
    assert e.has_tags("[happy] 你好", rules) is True
    assert e.has_tags("普通文字", rules) is False
    assert (
        e.has_tags("<div>hi</div> <br> <|speaker:0|> <https://a.com>", rules) is False
    )
    assert e.has_tags("[TODO] [1] [注意]", rules) is False
    for tag in e.SCOPED_TAGS:
        assert e.has_tags(f"<{tag}>测试</{tag}>", rules) is True
        assert e.has_tags(f"<{tag.upper()}>孤立", rules) is True
        assert e.has_tags(f"孤立</{tag.title()}>", rules) is True


def test_strip_all_scoped_tags_keeps_inner_text():
    for tag in e.SCOPED_TAGS:
        for mode in e.MODES:
            rules = e.make_rules(mode)
            assert e.strip(f"<{tag}>小声说</{tag}>", rules) == "小声说"
            assert e.strip(f"<{tag.upper()}>Go on</{tag.title()}>", rules) == "Go on"


def test_strip_combined_and_nested_scoped_tags():
    rules = e.make_rules("english")
    assert e.strip("[happy] <whisper>你好</whisper>", rules) == "你好"
    assert e.strip("<soft><slow>晚安</slow></soft>", rules) == "晚安"
    assert (
        e.strip("<whisper>嘘</whisper> <emphasis>听好了</emphasis>", rules)
        == "嘘 听好了"
    )
    assert e.strip("前面 <forceful>重点</forceful> 后面", rules) == "前面 重点 后面"
    assert e.strip("<whisper>孤立开头", rules) == "孤立开头"
    assert e.strip("孤立结尾</emphasis>", rules) == "孤立结尾"


def test_strip_outside_code_scoped_tags():
    rules = e.make_rules("english")
    text = "用 `<whisper>x</whisper>` 和\n```\n<emphasis>y</emphasis>\n```\n<slow>慢慢说</slow>"
    out = e.strip_outside_code(text, rules)
    assert "`<whisper>x</whisper>`" in out
    assert "```\n<emphasis>y</emphasis>\n```" in out
    assert out.endswith("\n慢慢说")


def test_normalize_scoped_tags_case_and_nesting():
    rules = e.make_rules("english", max_tags=6)
    for tag in e.SCOPED_TAGS:
        assert (
            e.normalize(f"<{tag.title()}>hello</{tag.upper()}>", rules)
            == f"<{tag}>hello</{tag}>"
        )
    assert (
        e.normalize("<Soft><Slow>晚安</Slow></Soft>", rules)
        == "<soft><slow>晚安</slow></soft>"
    )
    assert (
        e.normalize("<Whisper>嘘</Whisper> <EMPHASIS>听好了</EMPHASIS>", rules)
        == "<whisper>嘘</whisper> <emphasis>听好了</emphasis>"
    )
    assert (
        e.normalize("[happy] <Whisper>你好</Whisper>", rules)
        == "[happy] <whisper>你好</whisper>"
    )


def test_normalize_scoped_tags_max_tags_budget():
    rules = e.make_rules("english", max_tags=2)
    assert (
        e.normalize("[happy] <whisper>你好</whisper> <emphasis>世界</emphasis>", rules)
        == "[happy] <whisper>你好</whisper> 世界"
    )
    rules_one = e.make_rules("english", max_tags=1)
    assert (
        e.normalize("<soft><slow>晚安</slow></soft>", rules_one) == "<soft>晚安</soft>"
    )
    assert (
        e.normalize("<whisper>嘘</whisper> [happy] 听好了", rules_one)
        == "<whisper>嘘</whisper>  听好了"
    )
    # max_tags=0 不限制
    rules_unlim = e.make_rules("english", max_tags=0)
    text = "[happy] <soft><slow>晚安</slow></soft> <emphasis>早睡</emphasis>"
    assert e.normalize(text, rules_unlim) == text


def test_normalize_strips_orphan_and_crossed_scoped_tags():
    rules = e.make_rules("english", max_tags=1)
    # 孤立标签被去掉，且不占用 max_tags 名额
    assert e.normalize("<whisper>未闭合 [happy] 你好", rules) == "未闭合 [happy] 你好"
    assert e.normalize("你好</emphasis> [happy] 呀", rules) == "你好 [happy] 呀"
    # 嵌套内的孤立标签与交叉标签
    rules_all = e.make_rules("english", max_tags=6)
    assert e.normalize("<soft><whisper>晚安</soft>", rules_all) == "<soft>晚安</soft>"
    assert e.normalize("<soft>a </whisper> b</soft>", rules_all) == "<soft>a  b</soft>"
    assert (
        e.normalize("<soft>a <slow>b</soft> c</slow>", rules_all)
        == "<soft>a b</soft> c"
    )


def test_normalize_and_unwrap_preserve_unknown_angle_tokens():
    rules = e.make_rules("english", max_tags=6)
    text = "<|speaker:0|> <div>[注意] <Whisper>你好</Whisper></div> <https://a.com>"
    norm = e.normalize(text, rules)
    assert (
        norm
        == "<|speaker:0|> <div>[注意] <whisper>你好</whisper></div> <https://a.com>"
    )
    unwrapped = e.unwrap_non_tags(norm, rules)
    assert (
        unwrapped
        == "<|speaker:0|> <div>注意 <whisper>你好</whisper></div> <https://a.com>"
    )


def test_count_includes_matched_scoped_pairs_only():
    rules = e.make_rules("english")
    assert e.count("[happy] <whisper>你好</whisper>", rules) == 2
    assert e.count("<soft><slow>晚安</slow></soft>", rules) == 2
    assert e.count("<whisper>孤立 [happy] 呀</emphasis>", rules) == 1
