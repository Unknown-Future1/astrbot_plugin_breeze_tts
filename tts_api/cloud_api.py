"""Breeze Blue 云端 TTS 客户端。

只依赖官方 HTTP API，不复制任何第三方实现：

POST {base}/text-to-speech/{voice_id}?output_format=wav&delivery=sync
header: xi-api-key
body:   text / instructions / voice_settings

返回 WAV bytes；失败返回 None，由插件降级为文字。
"""

from __future__ import annotations

import asyncio
import base64
import time
from urllib.parse import quote

import aiohttp

from astrbot.api import logger

from ..utils import audio_ops
from .cloud_errors import http_error_message


HEALTH_TIMEOUT = 8.0
VOICES_TIMEOUT = 25.0
VOICE_NAME_TIMEOUT = 10.0


class BreezeCloudClient:
    def __init__(
        self,
        base_url: str = "https://api.breeze.blue/v1",
        api_key: str = "",
        voice_id: str = "",
        guidance_scale: float = 4.0,
        speed: float = 1.0,
        volume: float = 1.0,
        timeout: int = 90,
    ) -> None:
        self.api_base = self._normalize_base(base_url)
        self.api_key = (api_key or "").strip()
        self.voice = (voice_id or "").strip()
        self.guidance_scale = max(1.0, min(float(guidance_scale or 1.0), 10.0))
        self.speed = max(0.5, min(float(speed or 1.0), 2.0))
        self.volume = max(0.01, min(float(volume or 1.0), 2.0))
        self.timeout = max(5, min(int(timeout or 90), 300))
        self._health_ok_until = 0.0
        self._health_fail_until = 0.0
        self._session: aiohttp.ClientSession | None = None
        self._session_lock = asyncio.Lock()
        self._network_fail_streak = 0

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

    async def _get_session(self) -> aiohttp.ClientSession:
        async with self._session_lock:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=self.timeout),
                    trust_env=False,
                )
            return self._session

    async def _reset_session(self) -> None:
        async with self._session_lock:
            session = self._session
            self._session = None
        if session is not None and not session.closed:
            await session.close()

    async def _network_failed(self) -> None:
        self._network_fail_streak += 1
        if self._network_fail_streak >= 2:
            await self._reset_session()

    async def close(self) -> None:
        await self._reset_session()

    async def health(self, timeout: float = HEALTH_TIMEOUT) -> bool:
        """云端不启动进程，只检查 API Key/地址是否可用。"""
        if not self.api_key:
            return False
        now = time.monotonic()
        if now < self._health_ok_until:
            return True
        if now < self._health_fail_until:
            return False
        to = aiohttp.ClientTimeout(total=timeout)
        try:
            session = await self._get_session()
            for path in ("/models",):
                try:
                    async with session.get(
                        f"{self.api_base}{path}",
                        headers=self._headers(),
                        allow_redirects=False,
                        timeout=to,
                    ) as resp:
                        if resp.status == 200:
                            self._health_ok_until = now + 10
                            self._health_fail_until = 0.0
                            self._network_fail_streak = 0
                            return True
                        if resp.status in (401, 403):
                            self._health_fail_until = now + 5
                            return False
                except aiohttp.ClientError:
                    await self._network_failed()
                    continue
        except Exception:  # noqa: BLE001
            self._health_fail_until = now + 5
            return False
        self._health_fail_until = now + 5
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
        to = aiohttp.ClientTimeout(total=VOICES_TIMEOUT, connect=5)
        try:
            session = await self._get_session()
            async with session.get(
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
                self._network_fail_streak = 0
        except aiohttp.ClientError as exc:
            await self._network_failed()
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
            items = []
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
            "next_page_token": str(data.get("next_page_token") or "") if isinstance(data, dict) else "",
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
        to = aiohttp.ClientTimeout(total=VOICE_NAME_TIMEOUT, connect=5)
        try:
            session = await self._get_session()
            async with session.get(
                f"{self.api_base}/voices/{quote(vid, safe='')}",
                headers=self._headers(),
                allow_redirects=False,
                timeout=to,
            ) as resp:
                if resp.status != 200:
                    return ""
                data = await resp.json(content_type=None)
                self._network_fail_streak = 0
        except aiohttp.ClientError:
            await self._network_failed()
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
        if len(language_code) != 2 or not language_code.isascii():
            raise RuntimeError("语言代码需要两位字母")
        if not audio_bytes:
            raise RuntimeError("参考音频为空")
        to = aiohttp.ClientTimeout(total=180, connect=30)
        session = await self._get_session()
        headers = {
            key: value
            for key, value in self._headers().items()
            if key.lower() != "content-type"
        }
        data = None
        for attempt in range(2):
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
            if language_code == "zh":
                form.add_field("reference_language_code", "zh")
            try:
                async with session.post(
                    f"{self.api_base}/voice-previews/clone",
                    data=form,
                    headers=headers,
                    allow_redirects=False,
                    timeout=to,
                ) as resp:
                    if resp.status != 200:
                        raise RuntimeError(http_error_message(resp.status))
                    data = await resp.json(content_type=None)
                break
            except aiohttp.ClientError as exc:
                await self._network_failed()
                if attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
                raise RuntimeError(
                    f"连接官方克隆接口失败：{type(exc).__name__}"
                ) from exc

        if not isinstance(data, dict):
            raise RuntimeError("官方克隆预览响应无效")
        preview_id = str(data.get("generated_voice_id") or "").strip()
        if not preview_id:
            raise RuntimeError("官方没有返回预览 ID")
        verification = bool(data.get("requires_verification", False))
        audio_b64 = ""
        if not verification:
            try:
                async with session.get(
                    f"{self.api_base}/voice-previews/{quote(preview_id, safe='')}/stream",
                    params={"output_format": "wav"},
                    headers=self._headers(),
                    allow_redirects=False,
                    timeout=to,
                ) as stream:
                    if stream.status == 200:
                        raw = await stream.read()
                        if raw:
                            audio_b64 = base64.b64encode(raw).decode("ascii")
            except aiohttp.ClientError:
                await self._network_failed()
        return {
            "preview_id": preview_id,
            "requires_verification": verification,
            "audio_b64": audio_b64,
            "mime": "audio/wav",
        }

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
        if not preview_id or not name or len(language_code) != 2:
            raise RuntimeError("预览 ID、名称或语言代码不完整")
        to = aiohttp.ClientTimeout(total=60, connect=10)
        session = await self._get_session()
        try:
            async with session.post(
                f"{self.api_base}/voice-previews/{quote(preview_id, safe='')}/save",
                json={"voice_name": name, "language_code": language_code},
                headers=self._headers(),
                allow_redirects=False,
                timeout=to,
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(http_error_message(resp.status))
                data = await resp.json(content_type=None)
        except aiohttp.ClientError as exc:
            await self._network_failed()
            raise RuntimeError(f"连接官方保存接口失败：{type(exc).__name__}") from exc
        voice_id = str((data or {}).get("voice_id") or "").strip()
        if not voice_id:
            raise RuntimeError("官方没有返回保存后的 voice_id")
        self._network_fail_streak = 0
        return voice_id

        speed = self.speed
        if speed_ratio:
            speed *= 1.0 + max(-50, min(int(speed_ratio), 100)) / 100.0
        return {
            "guidance_scale": max(1.0, min(float(cfg_scale or self.guidance_scale), 10.0)),
            "speed": max(0.5, min(speed, 2.0)),
            "volume": self.volume,
            "use_speaker_boost": False,
        }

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
    ) -> bytes | None:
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
        to = aiohttp.ClientTimeout(
            total=self.timeout, connect=10, sock_read=self.timeout
        )
        delays = (0.5, 1.5, 3.0)
        for attempt in range(len(delays) + 1):
            try:
                session = await self._get_session()
                async with session.post(
                    url,
                    json=body,
                    headers=self._headers(),
                    allow_redirects=False,
                    timeout=to,
                ) as resp:
                        if resp.status == 200:
                            raw = await resp.read()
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
                            self._network_fail_streak = 0
                            return wav
                        if resp.status in (429, 500, 502, 503, 504) and attempt < len(delays):
                            retry_after = resp.headers.get("Retry-After", "")
                            try:
                                wait = min(max(float(retry_after), 0.5), 10.0)
                            except (TypeError, ValueError):
                                wait = delays[attempt]
                            logger.warning(
                                "[BreezeTTS][cloud] 云端临时失败 HTTP %s，%.1fs 后重试",
                                resp.status,
                                wait,
                            )
                            await asyncio.sleep(wait)
                            continue
                        await resp.text()
                        message = http_error_message(resp.status)
                        logger.error(
                            "[BreezeTTS][cloud] 云端合成失败 HTTP %s：%s",
                            resp.status,
                            message,
                        )
                        return None
            except asyncio.TimeoutError:
                logger.error("[BreezeTTS][cloud] 云端请求超时（%ss）", self.timeout)
                return None
            except aiohttp.ClientError as exc:
                await self._network_failed()
                if attempt < len(delays):
                    wait = delays[attempt]
                    logger.warning(
                        "[BreezeTTS][cloud] 云端连接中断（%s），%.1fs 后重试",
                        type(exc).__name__,
                        wait,
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.error(
                    "[BreezeTTS][cloud] 云端网络错误：%s: %s",
                    type(exc).__name__,
                    exc,
                )
                return None
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "[BreezeTTS][cloud] 云端请求异常：%s: %s",
                    type(exc).__name__,
                    exc,
                )
                return None
        return None

    @staticmethod
    def _is_wav(raw: bytes) -> bool:
        return len(raw) > 44 and raw[0:4] == b"RIFF" and raw[8:12] == b"WAVE"

    @staticmethod
    def to_base64(wav: bytes) -> str:
        return base64.b64encode(wav).decode("utf-8")
