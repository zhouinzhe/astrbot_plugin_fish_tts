"""Fish Audio TTS 客户端（POST /v1/tts）。

用 aiohttp（AstrBot 自带）异步请求：超时或取消时请求会真正中断，不会像线程里的 urllib 那样在后台继续跑。
不依赖 AstrBot 本体，方便单独测试。api_base 可以换成任意兼容的接口地址（需原样转发请求头，含 model）。

带「语音缓存」：同样的文字 + 同样的音色和参数直接复用上次的音频，不重复扣 Fish 的字数。
"""

import asyncio
import contextlib
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp

DEFAULT_BASE = "https://api.fish.audio"
DEFAULT_USER_AGENT = (
    "astrbot_plugin_fish_tts"  # 有些 CDN 会拦截默认的 Python UA；版本号由调用方补上
)
_FORMATS = ("mp3", "wav", "opus")
_LATENCIES = ("normal", "balanced", "low")
_FILE_PREFIX = "fish_tts_"  # 一次性语音：fish_tts_<时间>_<随机>.<格式>
_CACHE_PREFIX = "fish_tts_c_"  # 缓存语音：fish_tts_c_<哈希>.<格式>
_KEEP_SECONDS = 3600  # 一次性语音保留多久；发出去之后就没用了
_CACHE_KEEP_SECONDS = 7 * 86400  # 缓存语音多久没被用到就删
_CACHE_MAX_FILES = 500  # 缓存最多留多少条，超出删最久没用的
_CLEAN_EVERY = 600  # 最多每 10 分钟清理一次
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
    api_base: str = DEFAULT_BASE
    reference_id: str = ""
    model: str = "s2.1-pro"
    format: str = "mp3"
    temperature: float = 0.0  # 0 = 不传，用 Fish 的默认值
    top_p: float = 0.0  # 0 = 不传
    speed: float = 1.0  # 1.0 = 不传
    volume: float = 0.0  # 0 = 不传（单位 dB）
    latency: str = "normal"  # normal 不传
    normalize: bool = True  # True 不传
    extra_body: dict = field(default_factory=dict)  # 原样并入请求体（不能覆盖 text）
    retries: int = 1  # 网络错误 / 5xx 时额外重试几次
    timeout: float = 30.0  # 总预算（秒），0 = 不限时
    cache: bool = True  # 相同请求复用上次的音频


def endpoint(api_base: str) -> str:
    """把 api_base 补全成 /v1/tts 的完整地址；带或不带 /v1 都能用。"""
    base = (api_base or DEFAULT_BASE).strip().rstrip("/")
    if base.endswith("/v1/tts"):
        return base
    if base.endswith("/v1"):
        return base + "/tts"
    return base + "/v1/tts"


def build_payload(text: str, cfg: FishConfig) -> dict:
    """只发有必要的字段：没改过的参数不传，让 Fish 用自己的默认值。"""
    fmt = cfg.format if cfg.format in _FORMATS else "mp3"
    payload: dict = {"text": text, "format": fmt}
    if cfg.reference_id:
        payload["reference_id"] = cfg.reference_id
    if cfg.temperature > 0:
        payload["temperature"] = min(1.0, cfg.temperature)
    if cfg.top_p > 0:
        payload["top_p"] = min(1.0, cfg.top_p)
    prosody: dict = {}
    if abs(cfg.speed - 1.0) > 1e-6:
        prosody["speed"] = max(0.5, min(2.0, cfg.speed))
    if abs(cfg.volume) > 1e-6:
        prosody["volume"] = cfg.volume
    if prosody:
        payload["prosody"] = prosody
    if cfg.latency in _LATENCIES and cfg.latency != "normal":
        payload["latency"] = cfg.latency
    if not cfg.normalize:
        payload["normalize"] = False
    for key, value in (cfg.extra_body or {}).items():
        if key not in (
            "text",
            "format",
        ):  # 正文只能由插件决定；格式决定文件后缀，也不让覆盖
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


def cache_key(payload: dict, cfg: FishConfig) -> str:
    """缓存键：请求体 + 模型 + 接口地址。API Key 不参与（换 Key 不影响声音）。"""
    blob = json.dumps(
        {"p": payload, "m": cfg.model, "u": endpoint(cfg.api_base)},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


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
        self._session: "aiohttp.ClientSession | None" = None

    # ---------- 连接 ----------
    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        """插件卸载时调用，关掉复用的连接。"""
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    # ---------- 合成 ----------
    async def synthesize(
        self, text: str, cfg: FishConfig, *, use_cache: "bool | None" = None
    ) -> Path:
        """合成语音，返回音频文件路径。失败抛 FishError。

        use_cache 不传时按 cfg.cache；缓存命中时返回的是缓存文件，调用方不要删除它。
        """
        if not cfg.api_key:
            raise FishError("没有配置 Fish API Key")
        if self.out_dir is None:
            raise FishError("无法确定语音文件的保存目录")

        payload = build_payload(text, cfg)
        fmt = payload["format"]
        cached = cfg.cache if use_cache is None else use_cache
        cache_path = (
            self.out_dir / f"{_CACHE_PREFIX}{cache_key(payload, cfg)}.{fmt}"
            if cached
            else None
        )
        if cache_path is not None and await asyncio.to_thread(self._touch, cache_path):
            return cache_path

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        data = await self._request(
            endpoint(cfg.api_base), build_headers(cfg, self.user_agent), body, cfg
        )

        path = (
            cache_path
            or self.out_dir
            / f"{_FILE_PREFIX}{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}.{fmt}"
        )
        await asyncio.to_thread(self._save, path, data)
        return path

    async def _request(
        self, url: str, headers: dict, body: bytes, cfg: FishConfig
    ) -> bytes:
        # timeout = 0 表示“不限时”，但连接不能真的无限等下去，这里兜底 120 秒
        deadline = time.monotonic() + (cfg.timeout if cfg.timeout > 0 else _MAX_WAIT)
        attempts = 1 + max(0, cfg.retries)
        last: "FishError | None" = None
        for attempt in range(attempts):
            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                break
            try:
                return await self._once(url, headers, body, remaining)
            except FishError as exc:
                if not exc.retryable:
                    raise
                last = exc
            except asyncio.TimeoutError:
                last = FishError(f"请求超时（{remaining:.0f} 秒）", retryable=True)
            except aiohttp.ClientError as exc:
                last = FishError(f"网络错误：{exc}", retryable=True)
            if attempt + 1 < attempts:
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
    @staticmethod
    def _touch(path: Path) -> bool:
        """缓存文件存在且非空就刷新它的修改时间（清理按“多久没用到”算），返回是否命中。"""
        try:
            if path.stat().st_size <= 0:
                return False
            path.touch()
            return True
        except OSError:
            return False

    def _save(self, path: Path, data: bytes) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)  # 先写临时文件：并发命中缓存时不会读到写了一半的音频
        self._cleanup()

    def _cleanup(self) -> None:
        """顺手清掉过期的语音：一次性语音 1 小时，缓存 7 天没用到，缓存总数超限时删最久没用的。"""
        now = time.time()
        if now - self._last_clean < _CLEAN_EVERY:
            return
        self._last_clean = now
        cached: list = []
        with contextlib.suppress(OSError):
            for item in self.out_dir.glob(f"{_FILE_PREFIX}*"):
                with contextlib.suppress(OSError):
                    mtime = item.stat().st_mtime
                    is_cache = item.name.startswith(_CACHE_PREFIX)
                    keep = _CACHE_KEEP_SECONDS if is_cache else _KEEP_SECONDS
                    if now - mtime > keep:
                        item.unlink()
                    elif is_cache:
                        cached.append((mtime, item))
        if len(cached) > _CACHE_MAX_FILES:
            cached.sort(key=lambda pair: pair[0])
            for _, item in cached[: len(cached) - _CACHE_MAX_FILES]:
                with contextlib.suppress(OSError):
                    item.unlink()
