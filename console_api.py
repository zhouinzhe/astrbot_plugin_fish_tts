"""控制台接口。保存后发布新的运行时快照，旧快照供在途任务使用。"""

import asyncio
import base64
import contextlib
import time
from dataclasses import replace

from astrbot.api import logger
from astrbot.api.star import Context
from astrbot.api.web import error_response, json_response
from astrbot.api.web import request as web_request

from . import web_settings
from .settings import PLUGIN_NAME, SCHEMA
from .voice_library import MAX_VOICES, VoiceLibraryError, parse_voice_id

_TEST_TEXT = "你好，这是一条试听语音。"  # 网页里试听时没写文字就用这句
_TEST_MAX_CHARS = 200  # 试听文字上限：Fish 按字数计费，别一不小心合成一大段


class Console:
    def __init__(self, plugin):
        self.plugin = plugin
        self.config = plugin.config
        self.voices = plugin.voices
        self._test_lock = asyncio.Lock()
        self._edit_lock = asyncio.Lock()

    async def _voice_apply(self, action) -> str:
        """在内存里改音色库（action 返回提示语），再落盘。输入有问题时 action 抛 VoiceLibraryError。"""
        async with (
            self._edit_lock
        ):  # 修改 + 落盘作为一个整体排队，落盘的线程读到的内容不会被下一个请求中途改掉
            message = action()
            self.plugin.refresh_voice()
            try:
                await asyncio.to_thread(self.voices.save)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[fish_tts] 保存音色库失败: {exc}")
                return f"{message}\n⚠️ 但没能写入磁盘，重启后会丢失：{exc}"
            return message

    def _remove_voice(self, key) -> str:
        was_active = self.voices.active_name
        name = self.voices.remove(key)
        return f"已删除「{name}」" + (
            "，它是当前音色，已改回默认音色" if name == was_active else ""
        )

    def _clear_voice(self) -> str:
        self.voices.clear_active()
        return "已改回默认音色（设置页里的音色 ID；没填就是 Fish 默认音色）"

    # ---------- 插件页面（WebUI）接口 ----------
    def register(self, context: Context) -> None:
        """给控制台页面（views/console）用的后端接口。

        接口由 Dashboard 按登录用户鉴权（能进 Dashboard 的就是管理员），这些接口不涉及会话数据，这里不再单独判断权限。
        """
        routes = (
            ("settings", self.web_settings_get, "GET", "设置：全部设置项和当前值"),
            (
                "settings/save",
                self.web_settings_save,
                "POST",
                "设置：保存修改（整批校验，有错就都不保存）",
            ),
            ("voices", self.web_voices, "GET", "音色库：列表和当前状态"),
            (
                "voices/save",
                self.web_voice_save,
                "POST",
                "音色库：添加或修改音色（名称、音色 ID、备注）",
            ),
            ("voices/use", self.web_voice_use, "POST", "音色库：切换音色"),
            ("voices/remove", self.web_voice_remove, "POST", "音色库：删除音色"),
            ("voices/default", self.web_voice_default, "POST", "音色库：改回默认音色"),
            (
                "voices/test",
                self.web_voice_test,
                "POST",
                "音色库：试听（合成一小段语音）",
            ),
        )
        for path, handler, method, desc in routes:
            context.register_web_api(f"/{PLUGIN_NAME}/{path}", handler, [method], desc)

    def _voice_state(self) -> dict:
        cfg = self.plugin.cfg
        active = self.voices.active_name
        return {
            "voices": [
                {
                    "name": name,
                    "id": voice.id,
                    "note": voice.note,
                    "active": name == active,
                }
                for name, voice in self.voices.items()
            ],
            "active": active,
            "default_id": (self.config.get("fish") or {}).get("reference_id", ""),
            "backend": cfg.backend,
            "has_key": bool(cfg.fish.api_key),
            "max_voices": MAX_VOICES,
            "test_max_chars": _TEST_MAX_CHARS,
        }

    async def _web_edit(self, action):
        try:
            message = await self._voice_apply(action)
        except VoiceLibraryError as exc:
            return error_response(str(exc), status_code=400)
        return json_response({"message": message, **self._voice_state()})

    @staticmethod
    async def _web_body() -> dict:
        body = await web_request.json(default={})
        return body if isinstance(body, dict) else {}

    async def web_voices(self):
        return json_response(self._voice_state())

    async def web_voice_save(self):
        body = await self._web_body()

        def action() -> str:
            saved, replaced = self.voices.add(
                body.get("name"), body.get("id"), body.get("note")
            )
            return f"{'已更新' if replaced else '已保存'}「{saved}」"

        return await self._web_edit(action)

    async def web_voice_use(self):
        body = await self._web_body()
        return await self._web_edit(
            lambda: f"已切换到「{self.voices.use(body.get('name'))}」，下一条语音起生效"
        )

    async def web_voice_remove(self):
        body = await self._web_body()
        return await self._web_edit(lambda: self._remove_voice(body.get("name")))

    async def web_voice_default(self):
        return await self._web_edit(self._clear_voice)

    # ---------- 插件页面：全部设置 ----------
    async def web_settings_get(self):
        try:
            groups = web_settings.describe(SCHEMA, self.config)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[fish_tts] 读取设置项失败: {exc}")
            return error_response(f"读取设置项失败：{exc}", status_code=500)
        return json_response({"groups": groups})

    async def web_settings_save(self):
        """保存设置。body: {"values": {组: {项: 新值}}}，只需要带改过的项。

        整批校验：有任何一项不合法就一项都不保存，返回 saved=false 和每一项的原因（页面据此标红）。
        保存后立刻生效，不需要重载插件。
        """
        body = await self._web_body()
        values = body.get("values")
        if not isinstance(values, dict) or not values:
            return error_response("没有要保存的修改", status_code=400)

        async with self._edit_lock:
            try:
                result = web_settings.apply(SCHEMA, self.config, values)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[fish_tts] 校验设置失败: {exc}")
                return error_response(f"校验设置失败：{exc}", status_code=500)
            if result.errors:
                return json_response(
                    {
                        "saved": False,
                        "message": f"有 {len(result.errors)} 项设置不合法，这次什么都没有保存",
                        "errors": result.errors,
                        "warnings": [],
                    }
                )
            if result.changed:
                try:
                    await asyncio.to_thread(self.config.save_config)
                except Exception as exc:  # noqa: BLE001
                    web_settings.rollback(
                        self.config, result.changed
                    )  # 磁盘写不进去：内存里也退回去，别出现「看着改了、重启就没了」
                    logger.warning(f"[fish_tts] 写入配置文件失败，修改已撤销: {exc}")
                    return error_response(
                        f"写入配置文件失败，修改没有生效：{exc}", status_code=500
                    )
                self.plugin.refresh_settings()

        count = len(result.changed)
        return json_response(
            {
                "saved": True,
                "message": f"已保存 {count} 项设置，立即生效"
                if count
                else "没有需要保存的修改",
                "errors": {},
                "warnings": result.warnings,
                "groups": web_settings.describe(SCHEMA, self.config),
                "voice": self._voice_state(),
            }
        )

    async def web_voice_test(self):
        """试听：合成一小段语音，以 base64 返回给页面播放。可以试音色库里的音色（name）、还没保存的 ID（id），或当前在用的音色。"""
        body = await self._web_body()
        text = " ".join(str(body.get("text") or "").split()) or _TEST_TEXT
        if len(text) > _TEST_MAX_CHARS:
            return error_response(
                f"试听文字太长了（最多 {_TEST_MAX_CHARS} 个字）", status_code=400
            )
        cfg = self.plugin.cfg
        if cfg.backend != "fish":
            return error_response("试听需要先切换到 Fish 直连", status_code=400)
        if not cfg.fish.api_key:
            return error_response(
                "还没有填写 Fish API Key（插件设置 → Fish 语音合成）", status_code=400
            )
        try:
            if body.get("name"):
                label, voice = self.voices.get(body["name"])
                reference_id = voice.id
            elif body.get("id"):
                reference_id = parse_voice_id(body["id"])
                label = f"{reference_id[:8]}…"
            else:
                reference_id = cfg.fish.reference_id
                label = self.voices.active_name or "当前音色"
        except VoiceLibraryError as exc:
            return error_response(str(exc), status_code=400)
        if self._test_lock.locked():
            return error_response("上一条试听还没完成，稍等一下再点", status_code=429)

        async with self._test_lock:
            started = time.monotonic()
            try:
                # 试听固定用 mp3：浏览器都能播，不受设置页里「音频格式」的影响
                path = await self.plugin.speech.fish_audio(
                    text, replace(cfg.fish, reference_id=reference_id, format="mp3")
                )
                try:
                    audio = await asyncio.to_thread(path.read_bytes)
                finally:
                    with contextlib.suppress(OSError):
                        path.unlink()
            except TimeoutError:
                return error_response(
                    f"超过 {cfg.tts_timeout:g} 秒没有返回", status_code=504
                )
            except Exception as exc:  # noqa: BLE001  含 FishError
                logger.warning(f"[fish_tts] 网页试听失败: {exc}")
                return error_response(f"合成失败：{exc}", status_code=502)
        return json_response(
            {
                "audio": base64.b64encode(audio).decode("ascii"),
                "mime": "audio/mpeg",
                "voice": label,
                "seconds": round(time.monotonic() - started, 1),
            }
        )
