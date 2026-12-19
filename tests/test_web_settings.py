from pathlib import Path

from .. import web_settings as ws

SCHEMA = ws.load_schema(Path(__file__).resolve().parents[1] / "_conf_schema.json")


def _find_item(groups, path):
    return next(i for g in groups for i in g["items"] if i["path"] == path)


def test_describe_hides_key():
    groups = ws.describe(SCHEMA, {"fish": {"api_key": "sk-1234567890abcd"}})
    item = _find_item(groups, "fish.api_key")
    assert item["value"] == "" and item["is_set"] and item["preview"].endswith("abcd")


def test_apply_all_or_nothing():
    config = {}
    result = ws.apply(
        SCHEMA, config, {"basic": {"max_chars": 100, "trigger_probability": 5}}
    )
    assert "basic.trigger_probability" in result.errors and config == {}


def test_apply_and_rollback():
    config = {"basic": {"max_chars": 80}}
    result = ws.apply(
        SCHEMA,
        config,
        {"basic": {"max_chars": 120}, "fish_advanced": {"normalize": False}},
    )
    assert (
        not result.errors
        and config["basic"]["max_chars"] == 120
        and config["fish_advanced"]["normalize"] is False
    )
    ws.rollback(config, result.changed)
    assert config == {"basic": {"max_chars": 80}, "fish_advanced": {}}


def test_tag_mode_options():
    result = ws.apply(SCHEMA, {}, {"emotion": {"tag_mode": "english"}})
    assert not result.errors
    result = ws.apply(SCHEMA, {}, {"emotion": {"tag_mode": "nope"}})
    assert result.errors


def test_validate_limits_including_partial_updates():
    config = {"basic": {"max_chars": 30}}
    assert ws.apply(SCHEMA, config, {"basic": {"min_chars": 40}}).errors
    assert config == {"basic": {"max_chars": 30}}
    assert not ws.apply(
        SCHEMA, config, {"basic": {"min_chars": 40, "max_chars": 0}}
    ).errors


def test_s3_pro_defaults():
    values = ws.runtime_values(SCHEMA, {})
    assert values["fish"]["model"] == "s3-pro"
    assert values["fish_advanced"]["latency"] == "balanced"
    assert values["fish_advanced"]["language"] == ""
    assert values["fish_advanced"]["normalize_loudness"] is True
    assert values["fish_advanced"]["quality_guard"] is False
    assert values["fish_advanced"]["pronunciation_dictionary"] == ""


def test_fish_model_options_and_legacy_free_migration():
    for model in ("s3-pro", "s3-pro-free", "drama-3", "s2.1-pro", "s2-pro"):
        config = {}
        result = ws.apply(SCHEMA, config, {"fish": {"model": model}})
        assert not result.errors

    assert ws.apply(SCHEMA, {}, {"fish": {"model": "s1"}}).errors
    assert ws.apply(SCHEMA, {}, {"fish": {"model": "s2.1-pro-free"}}).errors

    legacy_cfg = {"fish": {"model": "s2.1-pro-free"}}
    assert ws.runtime_values(SCHEMA, legacy_cfg)["fish"]["model"] == "s3-pro-free"
    item = _find_item(ws.describe(SCHEMA, legacy_cfg), "fish.model")
    assert item["value"] == "s3-pro-free"

    s1_cfg = {"fish": {"model": "s1"}}
    assert _find_item(ws.describe(SCHEMA, s1_cfg), "fish.model")["value"] == "s3-pro"

    res = ws.apply(SCHEMA, {}, {"reading": {"custom_filter_patterns": ["<[^>]+>"]}})
    assert not res.errors and any("<whisper>" in w for w in res.warnings)


def test_language_validation():
    for valid in ("", "  ", "ja", "zh-CN", "zh_TW", "en-US", "a" * 35):
        config = {}
        result = ws.apply(SCHEMA, config, {"fish_advanced": {"language": valid}})
        assert not result.errors

    config = {}
    result = ws.apply(SCHEMA, config, {"fish_advanced": {"language": "  zh-CN  "}})
    assert not result.errors and config["fish_advanced"]["language"] == "zh-CN"

    for invalid in ("zh CN", "zh/CN", "中文", "en!", "a" * 36):
        result = ws.apply(SCHEMA, {}, {"fish_advanced": {"language": invalid}})
        assert "fish_advanced.language" in result.errors

    assert (
        ws.runtime_values(SCHEMA, {"fish_advanced": {"language": "bad lang!"}})[
            "fish_advanced"
        ]["language"]
        == ""
    )
    assert (
        ws.runtime_values(SCHEMA, {"fish_advanced": {"language": "  ja  "}})[
            "fish_advanced"
        ]["language"]
        == "ja"
    )


def test_pronunciation_dictionary_validation():
    for valid in (
        "",
        "   ",
        '{"id": "dict_123"}',
        '[{"id": "dict_123"}]',
        '[{"type": "alias", "grapheme": "AstrBot", "alias": "阿斯特"}]',
    ):
        result = ws.apply(
            SCHEMA, {}, {"fish_advanced": {"pronunciation_dictionary": valid}}
        )
        assert not result.errors

    for invalid in ("{bad json", '"just a string"', "123", "true", "null"):
        result = ws.apply(
            SCHEMA, {}, {"fish_advanced": {"pronunciation_dictionary": invalid}}
        )
        assert "fish_advanced.pronunciation_dictionary" in result.errors


def test_normalize_loudness_and_quality_guard_booleans():
    config = {}
    result = ws.apply(
        SCHEMA,
        config,
        {"fish_advanced": {"normalize_loudness": False, "quality_guard": True}},
    )
    assert not result.errors
    assert config["fish_advanced"]["normalize_loudness"] is False
    assert config["fish_advanced"]["quality_guard"] is True

    bad = ws.apply(
        SCHEMA,
        {},
        {"fish_advanced": {"normalize_loudness": "no", "quality_guard": 1}},
    )
    assert "fish_advanced.normalize_loudness" in bad.errors
    assert "fish_advanced.quality_guard" in bad.errors
