"""Breeze Blue 云端 TTS 客户端。

只依赖官方 HTTP API，不复制任何第三方实现：

POST {base}/text-to-speech/{voice_id}?output_format=wav&delivery=sync
header: xi-api-key
body:   text / instructions / voice_settings

返回 WAV bytes；失败返回 None，由插件降级为文字。
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import base64
import json
import math
from email.utils import parsedate_to_datetime
import re
import time
from urllib.parse import quote

import aiohttp

from astrbot.api import logger

from ..utils import audio_ops
from .cloud_errors import http_error_message


HEALTH_TIMEOUT = 8.0
VOICES_TIMEOUT = 25.0
VOICE_NAME_TIMEOUT = 10.0


def _is_wav_bytes(raw: bytes) -> bool:
    return len(raw) > 44 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"


class _Pool:
    """One event loop owns the pool. Retired sessions drain before closing."""

    def __init__(self, limit):
        self.limit = limit
        self.current = None
        self.users = {}
        self.failures = 0

    async def close(self):
        self.current = None
        self.failures = 0
        for session in list(self.users):
            if not self.users[session]:
                self.users.pop(session)
                await session.close()

    @asynccontextmanager
    async def request(self, method, url, **kwargs):
        if self.current is None or self.current.closed:
            connector = aiohttp.TCPConnector(
                limit=self.limit,
                limit_per_host=self.limit,
                ttl_dns_cache=120,
                keepalive_timeout=30,
            )
            self.current = aiohttp.ClientSession(
                connector=connector, trust_env=False, cookie_jar=aiohttp.DummyCookieJar()
            )
            self.users[self.current] = 0
            self.failures = 0
        session = self.current
        self.users[session] += 1
        try:
            async with session.request(method, url, **kwargs) as response:
                yield response
            if self.current is session:
                self.failures = 0
        except (aiohttp.ClientConnectionError, asyncio.TimeoutError, aiohttp.ClientPayloadError):
            if self.current is session:
                self.failures += 1
                if self.failures >= 2:
                    self.current = None
            raise
        finally:
            self.users[session] -= 1
            if self.current is not session and not self.users[session]:
                del self.users[session]
                await session.close()


class BreezeCloudClient:
    def __init__(
        self,
        base_url: str = "https://api.breeze.blue/v1",
        api_key: str = "",
        voice_id: str = "",
        guidance_scale: float = 4.0,
        speed: float = 1.0,
        volume: float = 1.0,
        timeout: int = 60,
    ) -> None:
        self.api_base = self._normalize_base(base_url)
        self.api_key = (api_key or "").strip()
        self.voice = (voice_id or "").strip()
        self.guidance_scale = max(1.0, min(float(guidance_scale or 1.0), 10.0))
        self.speed = max(0.5, min(float(speed or 1.0), 2.0))
        self.volume = max(0.01, min(float(volume or 1.0), 2.0))
        self.timeout = max(5, min(int(timeout or 60), 300))
        self._health_ok_until = 0.0
        self._health_fail_until = 0.0
        self._query_pool = _Pool(3)
        self._business_pool = _Pool(5)
        self._downloads = asyncio.Semaphore(2)
        self._account = 0
        self._cool_until = 0.0
        self._fail_count = 0
        self._flights = {}
        self._names = {}
        self._probe_failures = 0
        self._success_generation = 0
        self.connection_state = "unknown" if self.api_key else "config"

    @staticmethod
    def _normalize_base(base_url: str) -> str:
        base = (base_url or "https://api.breeze.blue/v1").strip().rstrip("/")
        if not base:
            base = "https://api.breeze.blue/v1"
        if not base.endswith("/v1"):
            base += "/v1"
        return base

    @property
    def base(self) -> str:
        return self.api_base

    def _headers(self) -> dict[str, str]:
        return {
            "xi-api-key": self.api_key,
            "Content-Type": "application/json",
            "Accept": "audio/*, application/json",
        }

    async def close(self) -> None:
        tasks = list(self._flights.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.gather(self._query_pool.close(), self._business_pool.close())

    async def _shared(self, key, factory):
        key = (self._account, key)
        task = self._flights.get(key)
        if task is None or task.done():
            task = asyncio.create_task(factory())
            self._flights[key] = task

            def release(done):
                if self._flights.get(key) is done:
                    self._flights.pop(key)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(release)
        return await asyncio.shield(task)

    def replace_api_key(self, key: str) -> None:
        self.api_key = key
        self._account += 1
        self._cool_until = 0.0
        self._fail_count = 0
        self._names.clear()
        self._probe_failures = 0
        self.connection_state = "unknown" if key else "config"
        self.clear_health_cache()

    def clear_health_cache(self) -> None:
        self._health_ok_until = self._health_fail_until = 0.0

    def _online(self):
        self._success_generation += 1
        self.connection_state = "online"
        self._probe_failures = 0
        self._health_ok_until = time.monotonic() + 25
        self._health_fail_until = 0.0

    @asynccontextmanager
    async def _request(self, method, url, **kwargs):
        pool = self._query_pool if method == "GET" else self._business_pool
        account = self._account
        async with pool.request(method, url, **kwargs) as response:
            if account == self._account and response.status == 401:
                self.connection_state = "config"
                self._health_ok_until = 0.0
                self._health_fail_until = time.monotonic() + 30
            yield response
            if account == self._account and response.status == 200:
                self._online()

    async def health(self, timeout: float = HEALTH_TIMEOUT) -> bool:
        if not self.api_key:
            self.connection_state = "config"
            return False
        now = time.monotonic()
        if now < self._health_ok_until:
            return True
        if now < self._health_fail_until:
            return False
        account = self._account
        ok = await self._shared("health", lambda: self._probe(account, timeout))
        return account == self._account and ok

    async def _probe(self, account, timeout):
        if account != self._account:
            return False
        generation = self._success_generation
        status = 0
        try:
            async with self._query_pool.request(
                "GET",
                f"{self.api_base}/models",
                headers=self._headers(),
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                status = resp.status
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass
        if account != self._account:
            return False
        if status == 200:
            self._online()
            return True
        if generation != self._success_generation:
            return True
        self._probe_failures += 1
        self.connection_state = (
            "config"
            if status in (401, 403)
            else "unstable" if self._probe_failures == 1 else "error"
        )
        self._health_fail_until = time.monotonic() + (
            30 if self.connection_state == "config" else 8
        )
        return False

    async def voices_page(
        self,
        *,
        search: str = "",
        voice_type: str = "all",
        page: int = 1,
        page_size: int = 10,
        token: str = "",
    ) -> dict:
        """读取一页官方音色；参数与 Breeze Blue /v1/voices 对齐。"""
        if not self.api_key:
            return {
                "voices": [],
                "page": page,
                "has_more": False,
                "next_page_token": "",
                "error": True,
            }
        params = {
            "voice_type": voice_type if voice_type in {"all", "personal", "default"} else "all",
            "page_size": max(1, min(int(page_size or 10), 50)),
            "search": (search or "").strip(),
        }
        if token:
            params["next_page_token"] = token
        else:
            params["page"] = max(1, int(page or 1))
        to = aiohttp.ClientTimeout(total=VOICES_TIMEOUT, connect=10, sock_connect=8)
        try:
            async with self._request(
                "GET",
                f"{self.api_base}/voices",
                headers=self._headers(),
                params=params,
                allow_redirects=False,
                timeout=to,
            ) as resp:
                if resp.status != 200:
                    message = http_error_message(resp.status)
                    logger.warning(
                        "[BreezeTTS][cloud] 云端音色列表 HTTP %s：%s",
                        resp.status,
                        message,
                    )
                    return {
                        "voices": [],
                        "page": page,
                        "has_more": False,
                        "next_page_token": "",
                        "error": True,
                        "error_code": f"http_{resp.status}",
                        "message": message,
                    }
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.warning("[BreezeTTS][cloud] 云端音色列表失败：%s", type(exc).__name__)
            return {
                "voices": [],
                "page": page,
                "has_more": False,
                "next_page_token": "",
                "error": True,
                "error_code": "transport",
                "message": "连接云端音色列表失败，请检查网络后重试。",
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("[BreezeTTS][cloud] 云端音色列表失败：%s", type(exc).__name__)
            return {
                "voices": [],
                "page": page,
                "has_more": False,
                "next_page_token": "",
                "error": True,
                "error_code": "invalid_response",
                "message": "云端音色列表响应异常，请稍后重试。",
            }

        items = data.get("voices") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return {"error": True, "message": "音色列表格式异常，已保留上次结果"}
        result = []
        for item in items:
            if not isinstance(item, dict):
                continue
            vid = str(item.get("voice_id") or item.get("id") or "").strip()
            if not vid:
                continue
            entry = {"id": vid}
            name = str(item.get("name") or item.get("display_name") or "").strip()
            if name:
                entry["name"] = name
            origin = str(item.get("origin") or "").strip()
            if origin:
                entry["origin"] = origin
            language = str(item.get("language_code") or "").strip()
            if language:
                entry["language"] = language
            preview = str(item.get("preview_url") or "").strip()
            if preview.startswith(("https://", "http://")):
                entry["preview_url"] = preview
            result.append(entry)
        return {
            "voices": result,
            "page": max(1, int(page or 1)),
            "has_more": bool(data.get("has_more")) if isinstance(data, dict) else False,
            "next_page_token": (
                str(data.get("next_page_token") or "") if isinstance(data, dict) else ""
            ),
            "error": False,
        }

    async def list_voices(self) -> list[dict]:
        page = await self.voices_page(page_size=50)
        return page.get("voices", [])

    async def voice_name(self, voice_id: str) -> str:
        """读取单个云端音色的显示名；失败时返回空串。"""
        vid = (voice_id or "").strip()
        if not self.api_key or not vid:
            return ""
        cached = self._names.get(vid)
        if cached and time.monotonic() < cached[0]:
            return cached[1]
        account = self._account
        name = await self._shared(("name", vid), lambda: self._read_name(account, vid))
        if account != self._account:
            return ""
        if name:
            if len(self._names) >= 128:
                self._names.pop(next(iter(self._names)))
            self._names[vid] = (time.monotonic() + 1800, name)
        return name

    async def _read_name(self, account, vid):
        if account != self._account:
            return ""
        to = aiohttp.ClientTimeout(total=VOICE_NAME_TIMEOUT, connect=8)
        try:
            async with self._request(
                "GET",
                f"{self.api_base}/voices/{quote(vid, safe='')}",
                headers=self._headers(),
                allow_redirects=False,
                timeout=to,
            ) as resp:
                if resp.status != 200:
                    return ""
                data = await resp.json(content_type=None)
        except aiohttp.ClientError:
            return ""
        except Exception:  # noqa: BLE001
            return ""
        if not isinstance(data, dict):
            return ""
        return str(data.get("name") or data.get("display_name") or "").strip()

    async def create_clone_preview(
        self,
        name: str,
        language_code: str,
        audio_bytes: bytes,
        remove_noise: bool = False,
    ) -> dict:
        """官方参考录音克隆预览：只生成临时音色，不保存。"""
        name = (name or "").strip()
        language_code = (language_code or "zh").strip().lower()
        if not name or len(name) > 80:
            raise RuntimeError("音色名称需要 1~80 个字符")
        if language_code not in {"zh", "en"}:
            raise RuntimeError("语言代码需要两位字母")
        if not audio_bytes:
            raise RuntimeError("参考音频为空")
        account = self._account
        to = aiohttp.ClientTimeout(total=180, connect=30)
        headers = {
            key: value for key, value in self._headers().items() if key.lower() != "content-type"
        }
        form = aiohttp.FormData()
        form.add_field("name", name)
        form.add_field(
            "files",
            audio_bytes,
            filename="reference.wav",
            content_type="audio/wav",
        )
        form.add_field(
            "remove_background_noise",
            "true" if remove_noise else "false",
        )
        form.add_field("reference_language_code", language_code)
        try:
            async with self._request(
                "POST",
                f"{self.api_base}/voice-previews/clone",
                data=form,
                headers=headers,
                allow_redirects=False,
                timeout=to,
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(http_error_message(resp.status))
                data = await resp.json(content_type=None)
        except asyncio.TimeoutError as exc:
            raise RuntimeError("克隆请求超时，请先检查官网状态，未自动重试") from exc
        except aiohttp.ClientError as exc:
            raise RuntimeError(f"连接官方克隆接口失败：{type(exc).__name__}") from exc

        if not isinstance(data, dict):
            raise RuntimeError("官方克隆预览响应无效")
        preview_id = str(data.get("generated_voice_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", preview_id):
            raise RuntimeError("官方没有返回有效的预览 ID")
        verification = bool(data.get("requires_verification", False))
        audio_b64 = ""
        if not verification:
            audio_b64 = (await self.preview_audio(preview_id, account=account))["audio_b64"]
        return {
            "preview_id": preview_id,
            "requires_verification": verification,
            "audio_b64": audio_b64,
            "mime": "audio/wav",
        }

    async def preview_audio(self, preview_id, *, account=None):
        """Read an existing preview only. Never issue a generation request."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", preview_id):
            raise ValueError("预览 ID 格式无效")
        if account is None:
            account = self._account
        unavailable = {"audio_b64": "", "message": "试听音频暂时不可用"}
        async with self._downloads:
            if account != self._account:
                return unavailable
            try:
                async with self._request(
                    "GET",
                    f"{self.api_base}/voice-previews/{preview_id}/stream",
                    params={"output_format": "wav"},
                    headers=self._headers(),
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=18, connect=8),
                ) as stream:
                    if stream.status in (404, 410):
                        return {**unavailable, "message": "试听链接已失效，请检查候选状态"}
                    if stream.status != 200:
                        return {**unavailable, "message": http_error_message(stream.status)}
                    raw = bytearray()
                    async for chunk in stream.content.iter_chunked(65536):
                        raw.extend(chunk)
                        if len(raw) > 15 * 1024 * 1024:
                            return unavailable
                if account != self._account or not _is_wav_bytes(raw):
                    return unavailable
                fixed = audio_ops.normalize_wav(bytes(raw))
                if fixed and _is_wav_bytes(fixed):
                    return {"audio_b64": base64.b64encode(fixed).decode("ascii")}
            except Exception as exc:
                logger.warning("[BreezeTTS][cloud] 试听下载失败 %s", type(exc).__name__)
            return unavailable

    async def create_design_preview(
        self,
        voice_description: str,
        text: str,
        language_code: str = "zh",
        guidance_scale: float = 3.0,
        preview_count: int = 3,
    ) -> list[dict]:
        """官方文字描述音色设计预览：只生成临时音色，不保存。

        这里刻意不对 POST 做重试：每次 design 都可能计费，超时或 5xx 必须
        直接返回，不能静默重发第二次。
        """
        description = (voice_description or "").strip()
        speech = (text or "").strip()
        language = (language_code or "zh").strip().lower()
        if not (3 <= len(description) <= 500):
            raise RuntimeError("音色描述需在 3~500 个字符之间")
        if not (3 <= len(speech) <= 500):
            raise RuntimeError("试听台词需在 3~500 个字符之间")
        if language not in {"zh", "en", "ja", "ko"}:
            raise RuntimeError("语言代码只支持 zh / en")
        try:
            count = max(1, min(3, int(preview_count)))
        except (TypeError, ValueError):
            count = 3
        try:
            guidance = max(1.5, min(10.0, float(guidance_scale)))
        except (TypeError, ValueError):
            guidance = 3.0

        account = self._account
        timeout = aiohttp.ClientTimeout(total=180, connect=20)
        payload = {
            "voice_description": description,
            "text": speech,
            "language_code": language,
            "guidance_scale": guidance,
            "preview_count": count,
        }
        try:
            async with self._request(
                "POST",
                f"{self.api_base}/voice-previews/design",
                params={"output_format": "wav"},
                json=payload,
                headers=self._headers(),
                allow_redirects=False,
                timeout=timeout,
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(http_error_message(resp.status))
                data = await resp.json(content_type=None)
        except asyncio.TimeoutError:
            raise RuntimeError("音色设计结果未确认，未自动重发。请先检查官方记录，避免重复计费")
        except aiohttp.ClientError as exc:
            raise RuntimeError(f"连接官方音色设计接口失败：{type(exc).__name__}") from exc

        items = data.get("previews") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            raise RuntimeError("官方没有返回音色预览")

        result: list[dict] = []
        for idx, item in enumerate(items[:count]):
            if not isinstance(item, dict):
                continue
            preview_id = str(item.get("generated_voice_id") or item.get("preview_id") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", preview_id):
                continue

            audio = b""
            encoded = str(item.get("audio_base_64") or item.get("audio_base64") or "").strip()
            if encoded and len(encoded) <= 20 * 1024 * 1024:
                try:
                    raw = base64.b64decode(encoded, validate=True)
                except Exception:  # noqa: BLE001
                    raw = b""
                if raw and len(raw) <= 15 * 1024 * 1024 and _is_wav_bytes(raw):
                    try:
                        fixed = audio_ops.normalize_wav(raw)
                    except Exception:
                        fixed = None
                    if fixed and _is_wav_bytes(fixed):
                        audio = fixed

            trait = str(item.get("trait") or item.get("label") or "").strip()
            if not trait:
                trait = ("富有表现力", "有创意", "强烈")[idx % 3]
            result.append(
                {
                    "preview_id": preview_id,
                    "audio_b64": base64.b64encode(audio).decode("ascii") if audio else "",
                    "mime": "audio/wav",
                    "audio_unavailable": not bool(audio),
                    "trait": trait,
                }
            )

        if not result:
            raise RuntimeError("官方没有返回可用的音色预览")

        async def download(item):
            audio = await self.preview_audio(item["preview_id"], account=account)
            item.update(audio_b64=audio["audio_b64"], audio_unavailable=not audio["audio_b64"])

        await asyncio.gather(*(download(item) for item in result if item["audio_unavailable"]))
        return result

    async def save_voice_preview(
        self,
        preview_id: str,
        name: str,
        language_code: str,
    ) -> str:
        """把试听满意的官方临时音色保存到账号。"""
        preview_id = (preview_id or "").strip()
        name = (name or "").strip()
        language_code = (language_code or "zh").strip().lower()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", preview_id):
            raise RuntimeError("预览 ID 格式无效")
        if not name or len(name) > 80:
            raise RuntimeError("音色名称需要 1~80 个字符")
        if language_code not in {"zh", "en"}:
            raise RuntimeError("语言代码只支持 zh / en")
        to = aiohttp.ClientTimeout(total=60, connect=10)
        try:
            async with self._request(
                "POST",
                f"{self.api_base}/voice-previews/{quote(preview_id, safe='')}/save",
                json={"voice_name": name, "language_code": language_code},
                headers=self._headers(),
                allow_redirects=False,
                timeout=to,
            ) as resp:
                if resp.status in (404, 410):
                    raise RuntimeError("该临时预览已过期或失效，请重新生成预览后再保存")
                if resp.status != 200:
                    raise RuntimeError(http_error_message(resp.status))
                data = await resp.json(content_type=None)
        except asyncio.TimeoutError as exc:
            raise RuntimeError("保存超时，请先刷新个人音色库确认是否已保存") from exc
        except aiohttp.ClientError as exc:
            raise RuntimeError(
                f"保存结果未确认，请先刷新个人音色库（{type(exc).__name__}）"
            ) from exc
        voice_id = str((data or {}).get("voice_id") or "").strip()
        if not voice_id:
            raise RuntimeError("官方没有返回保存后的 voice_id")
        return voice_id

    def _voice_settings(self, speed_ratio: int, cfg_scale: float) -> dict:
        speed = self.speed
        if speed_ratio:
            speed *= 1.0 + max(-50, min(int(speed_ratio), 100)) / 100.0
        return {
            "guidance_scale": max(1.0, min(float(cfg_scale or self.guidance_scale), 10.0)),
            "speed": max(0.5, min(speed, 2.0)),
            "volume": self.volume,
            "use_speaker_boost": False,
        }

    def cooldown_left(self):
        return max(0, math.ceil(self._cool_until - time.monotonic()))

    def _failed_request(self, account, retry=None):
        if account != self._account:
            return
        self._fail_count += 1
        if retry is not None or self._fail_count >= 2:
            self._cool_until = time.monotonic() + (retry if retry is not None else 15)
            self._fail_count = 0

    @staticmethod
    def _retry_seconds(value):
        try:
            if value and value.isdecimal():
                return min(86400, int(value))
            if value:
                return min(86400, max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time())))
        except (ValueError, TypeError, OverflowError, OSError):
            pass
        return 30

    @staticmethod
    def _error_kind(raw):
        # 只输出已知分类，不记录上游任意字段（可能含密钥、账号或朗读正文）。
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return "unknown"
        if not isinstance(data, dict):
            return "unknown"
        fields = [data, data.get("detail"), data.get("error")]
        for field in fields:
            if not isinstance(field, dict):
                continue
            for key in ("code", "status", "type", "error_code"):
                code = str(field.get(key, "")).lower()
                if code in {"rate_limit_exceeded", "too_many_requests", "rate_limited",
                            "concurrency_limit_exceeded", "concurrent_limit_exceeded",
                            "too_many_concurrent_requests", "queue_full", "quota_exceeded",
                            "insufficient_balance", "server_busy", "system_busy"}:
                    return code
        return "unknown"

    async def synth(
        self,
        text: str,
        instructions: str | None = None,
        speed_ratio: int = 0,
        cfg_scale: float | None = None,
        pitch_shift: int = 0,
        voice: str | None = None,
        pad_ms: int = 80,
        lead_ms: int = 250,
        trace: str = "-",
    ) -> bytes | None:
        if self.cooldown_left():
            logger.debug(f"[BreezeTTS][cloud] {trace} 仍在冷却，跳过提交")
            return None
        account = self._account
        started = time.monotonic()
        text = (text or "").strip()
        if not text:
            return None
        if not self.api_key:
            logger.debug("[BreezeTTS][cloud] 云端未配置 API Key，跳过语音")
            return None
        chosen_voice = (voice or self.voice or "").strip()
        if not chosen_voice:
            logger.debug("[BreezeTTS][cloud] 云端未配置 voice_id，跳过语音")
            return None

        body: dict = {
            "text": text,
            "voice_settings": self._voice_settings(speed_ratio, cfg_scale or 1.0),
        }
        chosen_instruction = (instructions or "").strip()
        if chosen_instruction:
            body["instructions"] = chosen_instruction

        url = (
            f"{self.api_base}/text-to-speech/{quote(chosen_voice, safe='')}"
            f"?output_format=wav&delivery=sync"
        )
        to = aiohttp.ClientTimeout(total=self.timeout, connect=10, sock_read=self.timeout)
        # 云端 POST 可能已计费，网络异常时不重发。
        try:
            async with self._request(
                "POST",
                url,
                json=body,
                headers=self._headers(),
                allow_redirects=False,
                timeout=to,
            ) as resp:
                if resp.status == 200:
                    raw = await resp.read()
                    if account == self._account:
                        self._fail_count = 0
                    if not raw:
                        logger.warning("[BreezeTTS][cloud] 云端返回空音频")
                        return None
                    if not self._is_wav(raw):
                        logger.warning("[BreezeTTS][cloud] 云端返回的不是 WAV")
                        return None
                    fixed = audio_ops.normalize_wav(raw, pad_ms=pad_ms, lead_ms=lead_ms)
                    wav = fixed if fixed is not None else raw
                    if pitch_shift:
                        shifted = audio_ops.process(wav, 0, pitch_shift)
                        if shifted is not None:
                            wav = shifted
                    return wav
                retry = None
                if resp.status == 429:
                    retry = self._retry_seconds(resp.headers.get("Retry-After"))
                    self._failed_request(account, retry)
                elif resp.status >= 500:
                    self._failed_request(account)
                elif account == self._account:
                    self._fail_count = 0
                raw = await resp.content.read(8192)
                logger.error(
                    f"[BreezeTTS][cloud] {trace} HTTP {resp.status} "
                    f"{http_error_message(resp.status)} code={self._error_kind(raw)} "
                    f"耗时 {time.monotonic()-started:.2f}s 冷却 {self.cooldown_left()}s"
                )
        except asyncio.TimeoutError as exc:
            kind = type(exc).__name__
            phase = {"ConnectionTimeoutError": "连接超时", "SocketTimeoutError": "读取超时",
                     "ServerTimeoutError": "连接或读取超时"}.get(kind, "请求总超时")
            self._failed_request(account)
            logger.error(f"[BreezeTTS][cloud] {trace} {phase}，耗时 {time.monotonic()-started:.2f}s "
                         f"冷却 {self.cooldown_left()}s")
        except aiohttp.ClientError as exc:
            self._failed_request(account)
            logger.error(f"[BreezeTTS][cloud] {trace} 网络异常 {type(exc).__name__} "
                         f"耗时 {time.monotonic()-started:.2f}s 冷却 {self.cooldown_left()}s")
        except Exception as exc:
            logger.error(f"[BreezeTTS][cloud] {trace} 合成异常 {type(exc).__name__}")
        return None

    @staticmethod
    def _is_wav(raw: bytes) -> bool:
        return len(raw) > 44 and raw[0:4] == b"RIFF" and raw[8:12] == b"WAVE"

    @staticmethod
    def to_base64(wav: bytes) -> str:
        return base64.b64encode(wav).decode("utf-8")
