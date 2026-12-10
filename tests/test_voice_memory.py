from voice_memory import VoiceMemory


def test_find_by_time_and_id():
    mem = VoiceMemory()
    a = mem.add("c", "第一条", ts=100)
    mem.add("c", "第二条", ts=200)
    hit = mem.find("c", ts=105)
    assert hit.kind == "time" and hit.record is a
    mem.bind(a, "m1")
    assert mem.find("c", msg_id="m1").record is a


def test_ambiguous():
    mem = VoiceMemory()
    mem.add("c", "一", ts=100)
    mem.add("c", "二", ts=101)
    assert mem.find("c", ts=100.5).kind == "ambiguous"


def test_persist_merge(tmp_path):
    path = tmp_path / "m.json"
    mem = VoiceMemory(path)
    mem.add("c", "旧的", ts=1e12)
    mem.save()
    mem2 = VoiceMemory(path)
    mem2.add("c", "新的", ts=1e12 + 1)
    assert mem2.load(merge=True) == 1
    assert [r.text for r in mem2.recent("c", 10, float("inf"), now=1e12 + 2)] == [
        "旧的",
        "新的",
    ]
