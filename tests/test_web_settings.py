from pathlib import Path

from .. import web_settings as ws

SCHEMA = ws.load_schema(Path(__file__).resolve().parents[1] / "_conf_schema.json")


def test_describe_hides_key():
    groups = ws.describe(SCHEMA, {"fish": {"api_key": "sk-1234567890abcd"}})
    item = next(i for g in groups for i in g["items"] if i["path"] == "fish.api_key")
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
