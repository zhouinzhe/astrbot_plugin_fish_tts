"""走真实的插件入口与本地文件，模拟 AstrBot 和 Fish 请求。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import astrbot.api.message_components as Comp
import pytest

from .. import main, proactive


class Event:
    unified_msg_origin = "qq:GroupMessage:222_111"

    def __init__(self, text="你好"):
        self.extras = {}
        self.get_extra = self.extras.get
        self.set_extra = self.extras.__setitem__
        self.reply(text)

    def reply(self, text):
        self.result = NS(chain=[Comp.Plain(text=text)], is_llm_result=lambda: True)

    def get_result(self):
        return self.result

    def clear_result(self):
        self.result = None

    def get_group_id(self):
        return "111"

    def get_platform_id(self):
        return "qq"

    def get_platform_name(self):
        return "aiocqhttp"


class Config(dict):
    def save_config(self):
        pass


def test_upgrade_keeps_voice_and_settings_without_old_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "get_astrbot_data_path", lambda: str(tmp_path))
    root = tmp_path / "plugin_data" / main.PLUGIN_NAME
    root.mkdir(parents=True)
    vid = "a" * 32
    voices = main.VoiceLibrary(root / "voice_library.json")
    voices.add("轻声", vid, "旧版备注")
    voices.use("轻声")
    voices.save()
    config = Config(
        fish_advanced={"cache": True, "speed": 1.2}, emotion={"tag_mode": "any"}
    )
    plugin = main.FishTTSPlugin(NS(register_web_api=Mock()), config)
    assert plugin.cfg.fish.reference_id == vid and plugin.cfg.fish.speed == 1.2
    assert (
        plugin.cfg.emotion.mode == "any"
        and plugin.voices.get("轻声")[1].note == "旧版备注"
    )
    assert not hasattr(plugin.cfg.fish, "cache")
    assert not (root / "tts_cache").exists()


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "get_astrbot_data_path", lambda: str(tmp_path))
    cfg = Config(fish={"api_key": "test-key"}, memory={"persist": False})
    obj = main.FishTTSPlugin(NS(register_web_api=Mock()), cfg)
    obj.speech.client._request = AsyncMock(return_value=b"ID3audio")
    return obj


@pytest.mark.asyncio
async def test_entry_and_distinct_turns(plugin):
    assert plugin.context.register_web_api.call_count == 10
    assert plugin.speech.client.user_agent.endswith("/4.1.1")
    previous = plugin.cfg
    for _ in range(2):
        e = Event("[happy] 你好 https://a.com")
        await asyncio.gather(plugin.gate_tts(e), plugin.gate_tts(e))
        record, link = e.result.chain
        path = Path(record.file)
        assert path.exists() and link.text == "https://a.com"
        await plugin.after_reply(e)
        assert not path.exists()
    assert plugin.speech.client._request.await_count == 2
    assert plugin.cfg is previous
    assert len(plugin.memory.memory.recent("qq:g:111", 10, 30)) == 2
    await plugin.terminate()


@pytest.mark.parametrize(
    "first,second",
    [
        ("价格1.5元", "价格15元"),
        ("气温-5度", "气温5度"),
        ("看 https://a.cn", "看 https://b.cn"),
    ],
)
@pytest.mark.asyncio
async def test_distinct_same_turn(plugin, first, second):
    e = Event(first)
    await plugin.gate_tts(e)
    await plugin.after_reply(e)
    e.reply(second)
    await plugin.gate_tts(e)
    assert isinstance(e.result.chain[0], Comp.Record)
    await plugin.after_reply(e)
    assert plugin.speech.client._request.await_count == 2


@pytest.mark.asyncio
async def test_tool_success_and_shared_dedupe(plugin):
    tool = NS(name=proactive.TOOL)
    e = Event()
    original = [{"type": "plain", "text": "[happy] 你好"}]
    args = {"messages": original}
    await plugin.gate_tool_message(e, tool, args)
    path = Path(args["messages"][0]["path"])
    assert path.exists() and not plugin.memory.memory.recent("qq:g:111", 1, 60)
    result = NS(content=[NS(text="Message sent to session " + e.unified_msg_origin)])
    await plugin.restore_tool_message(e, tool, args, result)
    assert args["messages"] is original and not path.exists()
    assert plugin.memory.memory.recent("qq:g:111", 1, 60)[0].text == "你好"
    await plugin.gate_tool_message(e, tool, args)
    assert args["messages"] == [{"type": "plain", "text": "你好"}]
    await plugin.restore_tool_message(e, tool, args, result)
    await plugin.gate_tts(e)
    assert e.result is None and plugin.speech.client._request.await_count == 1
    args["session"] = "qq:GroupMessage:112"
    await plugin.gate_tool_message(e, tool, args)
    assert args["messages"][0]["type"] == "record"


@pytest.mark.asyncio
async def test_tool_error_releases_claim(plugin):
    e = Event()
    tool = NS(name=proactive.TOOL)
    args = {"messages": [{"type": "plain", "text": "你好"}]}
    await plugin.gate_tool_message(e, tool, args)
    await plugin.restore_tool_message(
        e, tool, args, NS(content=[NS(text="error: failed")])
    )
    assert not plugin.memory.memory.recent("qq:g:111", 1, 60)
    await plugin.gate_tts(e)
    assert isinstance(e.result.chain[0], Comp.Record)


@pytest.mark.asyncio
async def test_synthesis_error_falls_back(plugin):
    e = Event("[happy] 你好")
    plugin.speech.client._request.side_effect = [TimeoutError(), b"ok"]
    await plugin.gate_tts(e)
    assert e.result.chain[0].text == "你好"
    await plugin.gate_tts(e)
    assert isinstance(e.result.chain[0], Comp.Record)


@pytest.mark.asyncio
async def test_settings_voice_and_preview(plugin):
    api = plugin.console
    old = plugin.cfg
    api._web_body = AsyncMock(return_value={"values": {"basic": {"max_chars": 123}}})
    assert (await api.web_settings_save())["saved"]
    assert plugin.cfg.max_chars == 123 and old.max_chars == 80
    vid = "abc12345" * 4
    api._web_body.return_value = {"name": "Test", "id": vid}
    await api.web_voice_save()
    await api.web_voice_use()
    assert plugin.cfg.fish.reference_id == vid
    await api.web_voice_default()
    assert not plugin.cfg.fish.reference_id
    api._web_body.return_value = {"text": "［happy］ <Whisper>你好</Whisper> [注意]"}
    assert (await api.web_voice_test())["audio"]
    sent_body = plugin.speech.client._request.await_args.args[2].decode("utf-8")
    assert '"[happy] <whisper>你好</whisper> 注意"' in sent_body
    assert not list(plugin.speech.client.out_dir.iterdir())
    api._web_body.return_value = {"values": {"fish": {"backend": "astrbot"}}}
    await api.web_settings_save()
    assert (await api.web_voice_test())["status_code"] == 400
    assert plugin.speech.client._request.await_count == 1


@pytest.mark.asyncio
async def test_builtin_file_not_deleted(plugin, tmp_path):
    path = tmp_path / "builtin.wav"
    path.write_bytes(b"wav")
    plugin.config["fish"]["backend"] = "astrbot"
    plugin.refresh_settings()
    plugin.context.get_using_tts_provider_async = AsyncMock(
        return_value=NS(get_audio=AsyncMock(return_value=str(path)))
    )
    e = Event()
    await plugin.gate_tts(e)
    await plugin.after_reply(e)
    assert path.exists() and not plugin.speech.client._request.called


@pytest.mark.asyncio
async def test_multi_voice_binding_runtime_and_console(plugin):
    import json

    api = plugin.console
    v_global = "00001111" * 4
    v_group = "22223333" * 4
    v_persona = "44445555" * 4

    # 模拟 AstrBot 人设与平台管理器
    personas = {"qq:GroupMessage:222_111": "猫娘", "qq:GroupMessage:999": "猫娘"}
    plugin.context.persona_manager = NS(
        get_all_personas=AsyncMock(
            return_value=[NS(persona_id="default"), NS(persona_id="猫娘")]
        ),
        get_default_persona_v3=lambda umo=None: {"name": personas.get(umo, "default")},
    )
    plugin.context.platform_manager = NS(
        get_insts=lambda: [NS(meta=lambda: NS(id="qq", name="aiocqhttp"))]
    )

    for name, vid in (("默认声", v_global), ("群声", v_group), ("猫娘声", v_persona)):
        api._web_body = AsyncMock(return_value={"name": name, "id": vid})
        await api.web_voice_save()
    api._web_body = AsyncMock(return_value={"name": "默认声"})
    await api.web_voice_use()

    # 绑定人设「猫娘」和群「111」
    api._web_body = AsyncMock(
        return_value={"scope": "persona", "target": "猫娘", "voice": "猫娘声"}
    )
    await api.web_voice_bind()
    api._web_body = AsyncMock(
        return_value={
            "scope": "group",
            "target": "111",
            "voice": "群声",
            "note": "主群",
        }
    )
    state = await api.web_voice_bind()
    assert len(state["bindings"]) == 2
    assert "猫娘" in state["targets"]["personas"]
    assert state["targets"]["platforms"][0]["id"] == "qq"

    def last_ref():
        payload = json.loads(plugin.speech.client._request.await_args.args[2])
        return payload.get("reference_id", "")

    # 1. 群 111 同时满足群绑定和猫娘人设：群聊绑定优先
    e1 = Event("早上好")
    await plugin.gate_tts(e1)
    await plugin.after_reply(e1)
    assert last_ref() == v_group

    # 2. 主动工具发往群 999（未绑群，但人设是猫娘）：命中人设绑定
    tool = NS(name=proactive.TOOL)
    args = {
        "session": "qq:GroupMessage:999",
        "messages": [{"type": "plain", "text": "喵呜"}],
    }
    await plugin.gate_tool_message(e1, tool, args)
    assert last_ref() == v_persona
    await plugin.restore_tool_message(
        e1,
        tool,
        args,
        NS(content=[NS(text="Message sent to session qq:GroupMessage:999")]),
    )

    # 3. 重命名音色自动更新绑定，解除绑定后回退到人设/全局音色
    api._web_body = AsyncMock(
        return_value={"name": "主群新名", "id": v_group, "old_name": "群声"}
    )
    renamed = await api.web_voice_save()
    assert any(b["voice"] == "主群新名" for b in renamed["bindings"])

    api._web_body = AsyncMock(return_value={"scope": "group", "target": "111"})
    await api.web_voice_unbind()
    e2 = Event("下午好")
    await plugin.gate_tts(e2)
    await plugin.after_reply(e2)
    assert last_ref() == v_persona
