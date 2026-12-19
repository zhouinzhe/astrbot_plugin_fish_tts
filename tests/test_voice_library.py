import json

import pytest

from ..voice_library import (
    VoiceLibrary,
    VoiceLibraryError,
    clean_target,
    parse_voice_id,
)

VID = "0123456789abcdef0123456789abcdef"
VID2 = "fedcba9876543210fedcba9876543210"
VID3 = "11112222333344445555666677778888"


def test_parse_url():
    assert parse_voice_id(f"https://fish.audio/m/{VID}/?x=1") == VID
    with pytest.raises(VoiceLibraryError):
        parse_voice_id("short")


def test_add_use_remove_roundtrip(tmp_path):
    lib = VoiceLibrary(tmp_path / "v.json")
    assert lib.add("小克", VID, "备注") == ("小克", False)
    assert lib.add("小克", VID) == ("小克", True)
    assert lib.get("小克")[1].note == "备注"  # 不传备注沿用原来的
    with pytest.raises(VoiceLibraryError):
        lib.use("1")
    lib.add("小克", VID, "新备注")
    assert lib.get("小克")[1].note == "新备注"
    lib.use("小克")
    assert lib.active_id == VID
    lib.save()
    lib2 = VoiceLibrary(tmp_path / "v.json")
    assert lib2.load() == 1 and lib2.active_name == "小克"
    lib2.remove("小克")
    assert lib2.active_id == ""


def test_bad_file_moved_aside(tmp_path):
    path = tmp_path / "v.json"
    path.write_text("{bad", encoding="utf-8")
    assert VoiceLibrary(path).load() == 0
    assert (tmp_path / "v.json.bad").exists()


def test_name_rules():
    lib = VoiceLibrary()
    for bad in ["", "a b", "123", "x" * 30]:
        with pytest.raises(VoiceLibraryError):
            lib.add(bad, VID)


def test_clean_target_umo_normalization():
    assert clean_target("group", "qq:GroupMessage:123456") == "qq:123456"
    assert clean_target("group", "qq:g:123456") == "qq:123456"
    assert clean_target("private", "tg:FriendMessage:9988") == "tg:9988"
    assert clean_target("persona", "  猫娘   助手  ") == "猫娘 助手"
    assert clean_target("platform", "qq:GroupMessage:123") == "qq"
    with pytest.raises(VoiceLibraryError, match="群聊"):
        clean_target("private", "qq:GroupMessage:123456")
    with pytest.raises(VoiceLibraryError, match="私聊"):
        clean_target("group", "qq:FriendMessage:123456")
    with pytest.raises(VoiceLibraryError):
        clean_target("persona", "[%None]")


def test_multi_voice_binding_priority_and_persistence(tmp_path):
    path = tmp_path / "voices.json"
    lib = VoiceLibrary(path)
    lib.add("群专属", VID)
    lib.add("人设音色", VID2)
    lib.add("平台音色", VID3)

    lib.bind("platform", "aiocqhttp", "平台音色")
    lib.bind("persona", "管家", "人设音色", "温柔管家")
    lib.bind("group", "10001", "群专属", "核心群")

    # 1. 命中群聊绑定（高于人设和平台）
    hit_group = lib.match_binding(
        is_group=True,
        chat_id="10001",
        platform_id="qq",
        platform_name="aiocqhttp",
        persona_id="管家",
    )
    assert hit_group is not None and hit_group[1].id == VID

    # 2. 其他群命中人设绑定（高于平台）
    hit_persona = lib.match_binding(
        is_group=True,
        chat_id="99999",
        platform_id="qq",
        platform_name="aiocqhttp",
        persona_id="管家",
    )
    assert hit_persona is not None and hit_persona[1].id == VID2

    # 3. 未绑定人设时命中平台绑定
    hit_platform = lib.match_binding(
        is_group=True,
        chat_id="99999",
        platform_id="qq",
        platform_name="aiocqhttp",
        persona_id="default",
    )
    assert hit_platform is not None and hit_platform[1].id == VID3

    # 4. 平台限定的群号优先于通用同号群
    lib.bind("group", "tg:10001", "人设音色")
    hit_tg = lib.match_binding(
        is_group=True, chat_id="10001", platform_id="tg", platform_name="telegram"
    )
    assert hit_tg is not None and hit_tg[1].id == VID2

    # 5. 落盘与重载
    lib.save()
    reloaded = VoiceLibrary(path)
    assert reloaded.load() == 3
    assert len(reloaded.bindings()) == 4

    # 6. 编辑绑定目标（old_scope / old_target）与解绑
    reloaded.bind(
        "private",
        "8888",
        "人设音色",
        old_scope="group",
        old_target="tg:10001",
    )
    assert len(reloaded.bindings()) == 4
    assert reloaded.match_binding(is_group=False, chat_id="8888")[0].note == ""
    reloaded.unbind("private", "8888")
    assert len(reloaded.bindings()) == 3


def test_rename_and_remove_voice_syncs_bindings():
    lib = VoiceLibrary()
    lib.add("旧名", VID, "原备注")
    lib.add("另一个", VID2)
    lib.use("旧名")
    lib.bind("persona", "猫娘", "旧名", "绑定备注")
    lib.bind("group", "12345", "旧名")

    # 重命名冲突拦截
    with pytest.raises(VoiceLibraryError, match="已经有"):
        lib.add("另一个", VID, old_name="旧名")

    # 正常重命名：保留顺序、激活态、原备注及所有关联绑定
    saved, replaced = lib.add("新名", VID, old_name="旧名")
    assert saved == "新名" and replaced is True
    assert [name for name, _ in lib.items()] == ["新名", "另一个"]
    assert lib.active_name == "新名"
    assert lib.get("新名")[1].note == "原备注"
    assert all(b.voice == "新名" for b in lib.bindings())

    # 删除音色时自动清理其关联绑定
    lib.remove("新名")
    assert lib.active_name == ""
    assert lib.bindings() == []


def test_load_v1_file_without_bindings(tmp_path):
    path = tmp_path / "v1.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "active": "小克",
                "voices": [{"name": "小克", "id": VID, "note": "v1"}],
            }
        ),
        encoding="utf-8",
    )
    lib = VoiceLibrary(path)
    assert lib.load() == 1
    assert lib.active_name == "小克"
    assert lib.bindings() == []
