"""合成调度、分段结果拼接、超时和 QQ 音频保护。"""

from __future__ import annotations
import asyncio
import time
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent
from .delivery_director import EventTurn, resolve_delivery
from .sampling_profiles import resolve_sampling
from .segments import _normalize_tts_text, split_for_tts
from .speech_tags import has_speech_events, parse_speech
from .utils import audio_ops

# 三档静态风格预设（提示词实测：只能更慢/更轻，做不到更快/更响）
STYLE_PRESETS = {
    "normal": "",
    "gentle": "语速慢一些，声音轻一点。",
    "whisper": "语速非常慢，一个字一个字地拖长，音量很小像说悄悄话。",
}


class Synthesis:
    def cfg_for(self, instruction: str, has_events: bool = False) -> float:
        """有语气指令或本地拟声事件时用配置的引导强度，否则用 1.0 换速度。"""
        if instruction or (self.backend_name == "local" and has_events):
            return self.cfg_scale
        return 1.0

    def sampling_for(self, seed_override: int | None = None):
        return resolve_sampling(
            self.sampling_mode,
            temperature=self.sampling_temperature,
            top_k=self.sampling_top_k,
            top_p=self.sampling_top_p,
            repetition_penalty=self.sampling_repetition_penalty,
            random_seed=self.sampling_random_seed,
            seed=self.sampling_seed,
            seed_override=seed_override,
        )

    def preset_instruction(self) -> str:
        return self.style_instruction(self.style_preset)

    def style_instruction(self, preset: str) -> str:
        """按预设 id 取指令文本（页面试听用；没传就回退当前设置）。"""
        return STYLE_PRESETS.get(preset or self.style_preset, "")

    def _split_concurrency(self) -> int:
        """分段并发数：local 看服务槽位；cloud 看云端并发上限。"""
        if not self.split_parallel or self.backend_name == "cloud":
            return 1
        if self.service_parallel < 4:
            logger.debug(
                f"{self._tag} 服务并行槽只有 {self.service_parallel}，" f"分段改用串行，避免 409"
            )
            return 1
        return 2

    def _segments(self, text):
        if self.split_enabled and self.backend_name == "local":
            return split_for_tts(text, self.split_max_chars, min_chars=self.split_min_chars)
        return [_normalize_tts_text(text)]

    def _has_orphan_tag(self, text: str) -> bool:
        for segment in self._segments(text):
            parts = parse_speech(segment, backend=self.backend_name, allow_events=True)
            if parts.has_events and not parts.display.strip():
                return True
        return False

    async def synth_wav(
        self,
        text: str,
        instruction: str,
        cfg: float,
        *,
        voice: str | None = None,
        speed_ratio: int | None = None,
        pitch_shift: int | None = None,
        seed_override: int | None = None,
        job_id: str = "-",
    ):
        """按配置分段合成；短文本直接整段。

        voice / speed_ratio / pitch_shift 用于试听覆盖，不传则使用插件当前配置。
        """
        speed = self.speed_ratio if speed_ratio is None else speed_ratio
        pitch = self.pitch_shift if pitch_shift is None else pitch_shift
        chosen_voice = voice or self.voice_id or None
        sampling: dict | None = None
        seed: int | None = None
        if self.backend_name == "local":
            resolved = self.sampling_for(seed_override)
            sampling, seed = resolved.params, resolved.seed
        cloud = self.backend_name == "cloud"
        segments = self._segments(text)
        count = len(segments)
        concurrency = min(count, self._split_concurrency()) if count > 1 else 1
        logger.debug(f"{self._tag} #{job_id} {len(text)} 字，{count} 段，并发 {concurrency}")
        parts = [None] * count
        pending = iter(enumerate(segments))
        failed = False

        async def worker():
            nonlocal failed
            while not failed:
                item = next(pending, None)
                if item is None:
                    return
                index, segment = item
                label = f"#{job_id} {index + 1}/{count}"
                options = {"trace": label} if cloud else {"sampling": sampling, "seed": seed}
                if count > 1:
                    options.update(pad_ms=0, lead_ms=0)
                try:
                    parts[index] = await self.client.synth(
                        text=segment,
                        instructions=instruction or None,
                        speed_ratio=speed,
                        pitch_shift=pitch,
                        cfg_scale=cfg,
                        voice=chosen_voice,
                        **options,
                    )
                except Exception:
                    failed = True
                    logger.warning(f"{self._tag} {label} 合成异常，停止调度")
                    raise
                if not parts[index]:
                    failed = True
                    logger.warning(f"{self._tag} {label} 合成失败，停止调度")

        if cloud:
            # 整条语音（含前端试听）共享一个槽位，不交叉提交分段。
            async with self.cloud_sem:
                await worker()
        elif concurrency == 1:
            await worker()
        else:
            # 已在执行的本地请求正常收尾，失败后不再领取新段。
            outcomes = await asyncio.gather(
                *(worker() for _ in range(concurrency)), return_exceptions=True
            )
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    raise outcome
        if failed or not parts:
            return None
        if count == 1:
            return parts[0]
        joined = audio_ops.concat_wavs(parts, gap_ms=self.split_gap_ms)
        if joined is None:
            return None
        return audio_ops.normalize_wav(joined, pad_ms=80, lead_ms=250) or joined

    async def synthesize(
        self,
        event: AstrMessageEvent | None,
        text: str,
        instruction_override: str = "",
        *,
        voice_id: str | None = None,
        speed_ratio: int | None = None,
        pitch_shift: int | None = None,
        cfg_scale: float | None = None,
        cfg_fallback: bool = False,
        seed_override: int | None = None,
    ) -> str | None:
        """生成语音，返回 base64 字符串；失败返回 None（调用方降级）。

        instruction_override 非空时优先使用（/tts 指令手写的语气），
        否则按「手写配置 > LLM 自动分析 > 静态预设」解析。

        voice_id / speed_ratio / pitch_shift / cfg_scale 用于试听覆盖；
        所有真正合成语音的入口都应走这里，才能统一登记 TTS 任务。
        """
        turn = None
        if event is not None and self.backend_name == "local":
            origin = str(getattr(event, "unified_msg_origin", "") or "")
            turn = EventTurn(self.event_memory, origin)
        job = self.synth_jobs.start(self.backend_name, text)
        started = time.monotonic()
        began = False
        try:
            if self.backend_name == "cloud" and self.client.cooldown_left():
                self.synth_jobs.failed(job, "cooldown")
                logger.debug(f"{self._tag} #{job.job_id} 冷却中，跳过合成")
                return None
            # 惰性兜底 + 按需启动 + 登记合成（与空闲停止互斥）
            if not await self.begin_synth():
                self.synth_jobs.failed(job, "service_unavailable")
                return None
            began = True
            self.synth_jobs.running(job)
            logger.debug(f"{self._tag} 合成任务 {job.job_id} 开始")

            if self.backend_name == "local" and not voice_id and not self.voice_id:
                try:
                    detected = await self.client.detect_voice()
                    if detected:
                        self.voice_id = detected
                        logger.info(f"{self._tag} 自动识别到音色：{detected}")
                except Exception:  # noqa: BLE001
                    pass

            override = str(instruction_override or "").strip()
            source_text = text
            if override or event is None:
                instruction = override
            else:
                text, instruction = await resolve_delivery(self, event, text, turn=turn)
                if text != source_text and self._has_orphan_tag(text):
                    logger.debug(f"{self._tag} 自动事件会产生孤儿段，已回退正文")
                    text = source_text
                    if turn and turn.tag:
                        turn.finish(False)
                        turn.tag = ""

            cfg = (
                self.cfg_for(instruction, has_speech_events(text))
                if cfg_scale is None
                else cfg_scale
            )
            job_seed = seed_override
            if job_seed is None and self.backend_name == "local":
                job_seed = self.sampling_for().seed
            options = dict(
                voice=voice_id,
                speed_ratio=speed_ratio,
                pitch_shift=pitch_shift,
                seed_override=job_seed,
                job_id=job.job_id,
            )
            wav = await self.synth_wav(text, instruction, cfg, **options)
            if not wav and self.backend_name == "local" and cfg_fallback and cfg > 1.0:
                # 带引导的请求在显卡繁忙时可能超时；同一任务内退回无引导重试。
                logger.debug(f"{self._tag} 引导合成失败，改用不带引导的快速模式重试")
                wav = await self.synth_wav(text, instruction, 1.0, **options)
            if not wav:
                self.synth_jobs.failed(job, "empty_audio")
                return None
            # 仅在 QQ 消息最终编码前处理一次。页面试听没有消息事件。
            platform = getattr(event, "get_platform_name", None)
            if callable(platform) and platform() in ("aiocqhttp", "qq_official"):
                wav = audio_ops.protect_qq_wav(wav)
            encoded = self.client.to_base64(wav)
            self.synth_jobs.done(job)
            if turn:
                turn.finish(True)
                turn = None
            logger.debug(
                f"{self._tag} 合成任务 {job.job_id} 完成，耗时 {time.monotonic()-started:.2f}s"
            )
            return encoded
        except asyncio.CancelledError:
            self.synth_jobs.failed(job, "cancelled")
            raise
        except Exception as exc:  # noqa: BLE001
            self.synth_jobs.failed(job, type(exc).__name__)
            raise
        finally:
            if turn:
                turn.finish(False)
            if began:
                self.end_synth()
