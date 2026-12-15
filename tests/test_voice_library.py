import pytest

from ..voice_library import VoiceLibrary, VoiceLibraryError, parse_voice_id

VID = "0123456789abcdef0123456789abcdef"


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
