"""Breeze TTS 本地服务 API 封装。

只做三件事：
  1. 调 OpenAI 兼容的 /v1/audio/speech 拿 WAV 字节
  2. 409 并发退避重试
  3. 健康探活

服务地址由插件配置的「服务端口」推导（127.0.0.1:端口）；
用户没填 voice_id 时自动用服务端第一个音色。

语速/音调的后处理在 utils/audio_ops.py 里（纯 numpy 实现）。
"""

from __future__ import annotations

import asyncio
import base64
import json

import aiohttp

from astrbot.api import logger

from ..utils import audio_ops

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9000


class BreezeTTSClient:
    """Breeze TTS HTTP 客户端"""

    def __init__(
        self,
        api_base: str = "",
        voice: str = "",
        cfg_scale: float = 2.0,
        timeout: int = 90,
        volume: float = 1.0,
    ) -> None:
        # 留空表示「还没确定」，等 initialize 里自动探测
        self.api_base = (api_base or "").rstrip("/")
        self.voice = voice or ""
        self.cfg_scale = cfg_scale
        self.timeout = timeout
        self.volume = volume

    # ---------------------------------------------------------------- 探活
    async def _health_at(self, base: str, timeout: float = 1.5) -> bool:
        """指定地址是否是一个可用的 Breeze 服务"""
        try:
            to = aiohttp.ClientTimeout(total=timeout)
            async with aiohttp.ClientSession(timeout=to) as session:
                async with session.get(f"{base}/health") as resp:
                    if resp.status != 200:
                        return False
                    data = await resp.json(content_type=None)
                    return bool(data) and data.get("status") == "ok"
        except Exception:  # noqa: BLE001
            return False

    async def health(self, timeout: float = 3.0) -> bool:
        """服务是否就绪（/health 返回 status=ok）"""
        return await self._health_at(self.base, timeout)

    # ------------------------------------------------------------ 自动识别
    async def detect_voice(self) -> str | None:
        """
        返回服务端已保存的第一个音色（没有则 None）。

        用于「用户没填 voice_id」的情况。
        """
        voices = await self.list_voices()
        if not voices:
            return None
        self.voice = voices[0]
        return self.voice

    @property
    def base(self) -> str:
        """当前服务地址；没设置时给出默认值（仅用于拼 URL，不代表已连通）"""
        return self.api_base or f"http://{DEFAULT_HOST}:{DEFAULT_PORT}"

    # ---------------------------------------------------------------- 生成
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
        sampling: dict | None = None,
        seed: int | None = None,
        volume: float | None = None,
    ) -> bytes | None:
        """
        合成语音，返回处理后 WAV 的字节；失败返回 None（调用方负责降级）。

        cfg_scale: 覆盖默认引导强度。没有语气指令时传 1.0 可显著提速。
        """
        text = (text or "").strip()
        if not text:
            return None

        wav = await self._request_wav(
            text,
            instructions,
            cfg_scale,
            voice=voice,
            sampling=sampling,
            seed=seed,
        )
        if wav is None:
            return None

        # 数值后处理（纯 numpy：变调 / WSOLA 变速）
        if speed_ratio or pitch_shift:
            processed = audio_ops.process(wav, speed_ratio, pitch_shift)
            if processed is not None:
                wav = processed

        # 关键一步：服务返回的是「流式 WAV」（长度字段 0xFFFFFFFF），
        # 直接发给客户端会让它把时长算成 4 GB、在结尾截断（「最后几个字没念」）。
        # 这里重封装成标准 WAV 并补 80ms 静音，保证尾巴完整。
        fixed = audio_ops.normalize_wav(wav, pad_ms=pad_ms, lead_ms=lead_ms)
        if fixed is not None:
            wav = fixed

        effective_volume = self.volume if volume is None else volume
        adjusted = audio_ops.adjust_volume(wav, effective_volume)
        if adjusted is not None:
            wav = adjusted

        return wav

    async def _request_wav(
        self,
        text: str,
        instructions: str | None,
        cfg_scale: float | None = None,
        voice: str | None = None,
        sampling: dict | None = None,
        seed: int | None = None,
    ) -> bytes | None:
        """带 409 退避的实际请求"""
        payload = {
            "input": text,
            "response_format": "wav",
            "stream_format": "audio",
            "cfg_scale": self.cfg_scale if cfg_scale is None else cfg_scale,
        }
        chosen = voice if voice is not None else self.voice
        if chosen:
            payload["voice"] = chosen
        if instructions:
            payload["instructions"] = instructions
        if seed is not None:
            payload["seed"] = int(seed)
        if sampling:
            for key in (
                "temperature",
                "top_k",
                "top_p",
                "repetition_penalty",
            ):
                value = sampling.get(key)
                if value is not None:
                    payload[key] = value

        delays = (0.3, 0.6, 1.2)  # 409 退避节奏（秒）
        attempts = len(delays) + 1

        for attempt in range(attempts):
            try:
                to = aiohttp.ClientTimeout(total=self.timeout)
                async with aiohttp.ClientSession(timeout=to) as session:
                    async with session.post(
                        f"{self.base}/v1/audio/speech", json=payload
                    ) as resp:
                        if resp.status == 200:
                            wav = await resp.read()
                            if not wav:
                                logger.warning("[BreezeTTS][local] 服务返回空音频")
                                return None
                            return wav

                        if resp.status == 409:
                            if attempt < len(delays):
                                logger.debug(
                                    f"[BreezeTTS][local] 服务忙(409)，{delays[attempt]}s 后重试 "
                                    f"({attempt + 1}/{attempts})"
                                )
                                await asyncio.sleep(delays[attempt])
                                continue
                            logger.warning("[BreezeTTS][local] 服务持续繁忙(409)，放弃本次合成")
                            return None

                        body = await resp.text()
                        logger.error(
                            f"[BreezeTTS][local] 合成失败：HTTP {resp.status}"
                            f"（响应 {len(body)} 字节）"
                        )
                        return None

            except asyncio.TimeoutError:
                logger.error(f"[BreezeTTS][local] 请求超时（{self.timeout}s）")
                return None
            except aiohttp.ClientError as exc:
                logger.error(f"[BreezeTTS][local] 网络错误：{exc}")
                return None
            except Exception as exc:  # noqa: BLE001
                logger.error(f"[BreezeTTS][local] 请求异常：{exc}")
                return None

        return None

    async def update_voice(
        self,
        voice_id: str,
        description: str,
        metadata: dict[str, str | None],
    ) -> tuple[bool, str, dict | None]:
        """PATCH 本地音色描述和 metadata。

        返回 (ok, message, voice)；metadata 传 None 表示删除该字段。
        """
        voice_id = str(voice_id or "").strip()
        if not voice_id:
            return False, "音色 ID 不能为空", None
        payload = {
            "description": str(description or ""),
            "metadata": metadata,
        }
        try:
            to = aiohttp.ClientTimeout(total=max(5.0, self.timeout / 4))
            async with aiohttp.ClientSession(timeout=to) as session:
                async with session.patch(
                    f"{self.base}/v1/voices/{voice_id}",
                    json=payload,
                ) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        return False, f"服务拒绝了修改：{text[:160]}", None
                    try:
                        data = json.loads(text)
                    except (TypeError, ValueError):
                        data = None
                    return True, "已保存", data if isinstance(data, dict) else None
        except asyncio.TimeoutError:
            return False, "修改超时，服务没有响应", None
        except aiohttp.ClientError as exc:
            return False, f"网络错误：{exc}", None
        except Exception as exc:  # noqa: BLE001
            return False, f"修改失败：{type(exc).__name__}", None

    # ---------------------------------------------------------------- 工具
    async def list_voices(self) -> list[str]:
        """列出服务端已保存的音色 ID（用于启动自检）"""
        try:
            to = aiohttp.ClientTimeout(total=5)
            async with aiohttp.ClientSession(timeout=to) as session:
                async with session.get(f"{self.base}/v1/voices") as resp:
                    if resp.status != 200:
                        return []
                    data = await resp.json(content_type=None)
                    return [
                        str(v.get("id"))
                        for v in data
                        if isinstance(v, dict) and v.get("id") and v.get("saved")
                    ]
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def to_base64(wav: bytes) -> str:
        """转成 AstrBot 的 Record.fromBase64 需要的字符串"""
        return base64.b64encode(wav).decode("utf-8")




