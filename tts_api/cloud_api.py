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

    async def health(self, timeout: float = 5.0) -> bool:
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
            async with aiohttp.ClientSession(timeout=to, trust_env=False) as session:
                for path in ("/voices", "/models"):
                    try:
                        async with session.get(
                            f"{self.api_base}{path}",
                            headers=self._headers(),
                            params={"page_size": "1"} if path == "/voices" else None,
                            allow_redirects=False,
                            timeout=to,
                        ) as resp:
                            if resp.status == 200:
                                self._health_ok_until = now + 10
                                self._health_fail_until = 0.0
                                return True
                            if resp.status in (401, 403):
                                self._health_fail_until = now + 5
                                return False
                    except aiohttp.ClientError:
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
        to = aiohttp.ClientTimeout(total=30)
        try:
            async with aiohttp.ClientSession(timeout=to, trust_env=False) as session:
                async with session.get(
                    f"{self.api_base}/voices",
                    headers=self._headers(),
                    params=params,
                    allow_redirects=False,
                ) as resp:
                    if resp.status != 200:
                        logger.warning("[BreezeTTS][cloud] 云端音色列表 HTTP %s", resp.status)
                        return {
                            "voices": [],
                            "page": page,
                            "has_more": False,
                            "next_page_token": "",
                            "error": True,
                        }
                    data = await resp.json(content_type=None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[BreezeTTS][cloud] 云端音色列表失败：%s", type(exc).__name__)
            return {
                "voices": [],
                "page": page,
                "has_more": False,
                "next_page_token": "",
                "error": True,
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
        to = aiohttp.ClientTimeout(total=10)
        try:
            async with aiohttp.ClientSession(timeout=to, trust_env=False) as session:
                async with session.get(
                    f"{self.api_base}/voices/{quote(vid, safe='')}",
                    headers=self._headers(),
                    allow_redirects=False,
                ) as resp:
                    if resp.status != 200:
                        return ""
                    data = await resp.json(content_type=None)
        except Exception:  # noqa: BLE001
            return ""
        if not isinstance(data, dict):
            return ""
        return str(data.get("name") or data.get("display_name") or "").strip()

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
        to = aiohttp.ClientTimeout(total=self.timeout)
        delays = (0.5, 1.5, 3.0)
        for attempt in range(len(delays) + 1):
            try:
                async with aiohttp.ClientSession(
                    timeout=to, trust_env=False
                ) as session:
                    async with session.post(
                        url, json=body, headers=self._headers(), allow_redirects=False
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
                            return wav
                        if resp.status in (429, 503) and attempt < len(delays):
                            retry_after = resp.headers.get("Retry-After", "")
                            try:
                                wait = min(max(float(retry_after), 0.5), 10.0)
                            except (TypeError, ValueError):
                                wait = delays[attempt]
                            logger.warning(
                                "[BreezeTTS][cloud] 云端限流 HTTP %s，%.1fs 后重试",
                                resp.status,
                                wait,
                            )
                            await asyncio.sleep(wait)
                            continue
                        detail = await resp.text()
                        logger.error(
                            "[BreezeTTS][cloud] 云端合成失败 HTTP %s（响应 %s 字节）",
                            resp.status,
                            len(detail),
                        )
                        return None
            except asyncio.TimeoutError:
                logger.error("[BreezeTTS][cloud] 云端请求超时（%ss）", self.timeout)
                return None
            except aiohttp.ClientError as exc:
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


