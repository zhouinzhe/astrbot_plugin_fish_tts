"""Fish Audio TTS 客户端（POST /v1/tts）。

用 aiohttp（AstrBot 自带）异步请求：超时或取消时请求会真正中断，不会像线程里的 urllib 那样在后台继续跑。
不依赖 AstrBot 本体，方便单独测试。api_base 可以换成任意兼容的接口地址（需原样转发请求头，含 model）。

每次合成都生成独立的临时音频，供平台发送或网页试听。
"""

import asyncio
import contextlib
import contextvars
import json
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import aiohttp

DEFAULT_BASE = "https://api.fish.audio"
DEFAULT_USER_AGENT = (
    "astrbot_plugin_fish_tts"  # 有些 CDN 会拦截默认的 Python UA；版本号由调用方补上
)
_FORMATS = ("mp3", "wav", "opus")
_LATENCIES = ("normal", "balanced", "low")
_FILE_PREFIX = "fish_tts_"
_KEEP_SECONDS = 3600  # 未能确认发送完成时，给平台留足读取时间
_CLEAN_EVERY = 600  # 每隔一段时间顺便清理上次运行遗留的文件
_BODY_PREVIEW = 300
_MAX_WAIT = 120.0  # 配置为“不限时”时的兜底等待上限（秒）


class FishError(Exception):
    """Fish 接口返回了错误，或者没拿到可用的音频。"""

    def __init__(self, message: str, status: int = 0, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass(frozen=True)
class FishConfig:
    api_key: str
    api_base: str
    reference_id: str
    model: str
    format: str
    temperature: float
    top_p: float
    speed: float
    volume: float
    latency: str
    normalize: bool
    extra_body: dict
    retries: int
    timeout: float
    language: str = ""
    normalize_loudness: bool = True
    quality_guard: bool = False
    pronunciation_dictionary: "dict | list | None" = None


def endpoint(api_base: str) -> str:
    """把 api_base 补全成 /v1/tts 的完整地址；带或不带 /v1 都能用。"""
    base = (api_base or DEFAULT_BASE).strip().rstrip("/")
    if base.endswith("/v1/tts"):
        return base
    if base.endswith("/v1"):
        return base + "/tts"
    return base + "/v1/tts"


_S3_MANAGED_SAMPLING = frozenset({"s3-pro", "s3-pro-free", "drama-3"})


def build_payload(text: str, cfg: FishConfig) -> dict:
    """只发有必要的字段：没改过的参数不传，让 Fish 用自己的默认值。"""
    fmt = cfg.format if cfg.format in _FORMATS else "mp3"
    payload: dict = {"text": text, "format": fmt}
    if cfg.reference_id:
        payload["reference_id"] = cfg.reference_id
    if cfg.model not in _S3_MANAGED_SAMPLING:
        if cfg.temperature > 0:
            payload["temperature"] = min(1.0, cfg.temperature)
        if cfg.top_p > 0:
            payload["top_p"] = min(1.0, cfg.top_p)
    prosody: dict = {}
    if abs(cfg.speed - 1.0) > 1e-6:
        prosody["speed"] = max(0.5, min(2.0, cfg.speed))
    if abs(cfg.volume) > 1e-6:
        prosody["volume"] = cfg.volume
    if not cfg.normalize_loudness:
        prosody["normalize_loudness"] = False
    if prosody:
        payload["prosody"] = prosody
    if cfg.latency in _LATENCIES and cfg.latency != "balanced":
        payload["latency"] = cfg.latency
    if not cfg.normalize:
        payload["normalize"] = False
    lang = (cfg.language or "").strip()
    if lang:
        payload["language"] = lang
    if cfg.quality_guard:
        payload["features"] = ["quality-guard"]
    if (
        isinstance(cfg.pronunciation_dictionary, (dict, list))
        and cfg.pronunciation_dictionary
    ):
        payload["pronunciation_dictionary"] = cfg.pronunciation_dictionary
    for key, value in (cfg.extra_body or {}).items():
        if key not in ("text", "format", "reference_id"):
            payload[key] = value
    return payload


def build_headers(cfg: FishConfig, user_agent: str = DEFAULT_USER_AGENT) -> dict:
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
        "User-Agent": user_agent,
    }
    if cfg.model:
        headers["model"] = cfg.model
    return headers


def _remove_file(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def _discard_write(future: asyncio.Future) -> None:
    # 请求取消不会中断后台文件写入；等文件关闭后再删除。
    if not future.cancelled() and future.exception() is None:
        _remove_file(future.result())


def _preview(data: bytes) -> str:
    return (
        data[:_BODY_PREVIEW]
        .decode("utf-8", errors="replace")
        .replace("\n", " ")
        .strip()
    )


class FishTTS:
    def __init__(self, out_dir: "Path | None", user_agent: str = DEFAULT_USER_AGENT):
        self.out_dir = out_dir
        self.user_agent = user_agent
        self._last_clean = 0.0
        self._session: aiohttp.ClientSession | None = None

    # ---------- 连接 ----------
    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(trust_env=True)
        return self._session

    async def close(self) -> None:
        """插件卸载时调用，关掉复用的连接。"""
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    # ---------- 合成 ----------
    async def synthesize(self, text: str, cfg: FishConfig) -> Path:
        """每次重新合成，返回独立的临时文件；调用方确认用完后可立即删除。"""
        if not cfg.api_key:
            raise FishError("没有配置 Fish API Key")
        if self.out_dir is None:
            raise FishError("无法确定语音文件的保存目录")

        payload = build_payload(text, cfg)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        data = await self._request(
            endpoint(cfg.api_base), build_headers(cfg, self.user_agent), body, cfg
        )

        loop = asyncio.get_running_loop()
        writing = loop.run_in_executor(None, self._save, payload["format"], data)
        try:
            path = await asyncio.shield(writing)
        except asyncio.CancelledError:
            writing.add_done_callback(_discard_write)
            raise
        # 不让延迟清理的定时器保留网页请求或消息上下文。
        loop.call_later(
            _KEEP_SECONDS, _remove_file, path, context=contextvars.Context()
        )
        return path

    async def _request(
        self, url: str, headers: dict, body: bytes, cfg: FishConfig
    ) -> bytes:
        # timeout = 0 表示“不限时”，但连接不能真的无限等下去，这里兜底 120 秒
        deadline = time.monotonic() + (cfg.timeout if cfg.timeout > 0 else _MAX_WAIT)
        attempts = 1 + max(0, cfg.retries)
        last: FishError | None = None
        for attempt in range(attempts):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                return await self._once(url, headers, body, remaining)
            except FishError as exc:
                if not exc.retryable:
                    raise
                last = exc
            except TimeoutError:
                last = FishError(f"请求超时（{remaining:.2g} 秒）", retryable=True)
            except aiohttp.ClientError as exc:
                last = FishError(f"网络错误：{exc}", retryable=True)
            if attempt + 1 < attempts:
                if deadline - time.monotonic() <= 0.5:
                    break  # 剩余预算连重试间隔都不够，直接返回本次错误
                await asyncio.sleep(0.5)
        raise last or FishError("请求超时或没有可用的重试时间")

    async def _once(
        self, url: str, headers: dict, body: bytes, timeout: float
    ) -> bytes:
        session = self._get_session()
        async with session.post(
            url,
            data=body,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            data = await resp.read()
            ctype = resp.headers.get("Content-Type", "") or ""
            status = resp.status
        if status != 200:
            retryable = status >= 500 or status == 429
            raise FishError(
                f"HTTP {status}：{_preview(data)}", status=status, retryable=retryable
            )
        if ctype.lower().startswith(("application/json", "text/")):
            # 200 但返回的是文字：多半是中间的代理或网关返回的错误页，不是音频
            raise FishError(
                f"返回的不是音频（{ctype}）：{_preview(data)}", status=status
            )
        if not data:
            raise FishError("返回了空的音频", status=status, retryable=True)
        return data

    # ---------- 文件 ----------
    def _save(self, fmt: str, data: bytes) -> Path:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup()
        path = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=self.out_dir, prefix=_FILE_PREFIX, suffix=f".{fmt}", delete=False
            ) as audio:
                path = Path(audio.name)
                audio.write(data)
        except BaseException:
            if path is not None:
                _remove_file(path)
            raise
        return path

    def _cleanup(self) -> None:
        """补清理进程退出时尚未到期的临时音频。"""
        now = time.time()
        if now - self._last_clean < _CLEAN_EVERY:
            return
        self._last_clean = now
        with contextlib.suppress(OSError):
            for item in self.out_dir.glob(f"{_FILE_PREFIX}*"):
                with contextlib.suppress(OSError):
                    if (
                        item.suffix[1:] in _FORMATS
                        and now - item.stat().st_mtime >= _KEEP_SECONDS
                    ):
                        _remove_file(item)
