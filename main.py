"""
astrbot_plugin_breeze_tts —— 用本地 Breeze TTS 2 模型把文字回复转成语音

功能概览：
  · 总开关 / 概率 / 长度门槛 / 屏蔽词
  · 装饰结果钩子（核心）
  · 语音说过后按需用零宽空格抑制文字（voice_silence_mode）
  · LLM 工具 clone_tts
  · 自动语气指令（多调一次 LLM 分析情绪）
  · numpy 实现语速（WSOLA）与音调（变调不变速），不依赖外部程序
  · /tts 手动点播 + 合成失败回退原文
  · 「服务控制」页：选模型目录、一键启动/停止本地 breeze-server
"""

from __future__ import annotations

import asyncio
import os
import random
import re
import subprocess
import time

from pydantic import Field
from pydantic.dataclasses import dataclass

import astrbot.api.message_components as Comp
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolExecResult
from astrbot.core.astr_agent_context import AstrAgentContext
from astrbot.core.config import AstrBotConfig
from astrbot.core.provider.entities import LLMResponse
from astrbot.core.star.filter.command import GreedyStr

from .delivery_director import EventMemory, EventTurn, resolve_delivery
from .sampling_profiles import resolve_sampling
from .service.gpu_probe import GpuProbe
from .speech_tags import (
    attach_events, event_layout, has_speech_events,
    local_event_hint, parse_speech, parse_tts_input,
)
from .service.launcher import IS_WINDOWS, ServiceManager
from .service.tts_jobs import TtsJobRegistry
from .tts_api.breeze_api import BreezeTTSClient
from .tts_api.cloud_api import BreezeCloudClient
from .utils import audio_ops
from .utils.secret_store import decrypt_secret, encrypt_secret, is_encrypted
from .webapi import register_web_apis

ZERO_WIDTH = "\u200b"
VOICE_FAIL_TEXT = "语音没合成出来，稍后再试。"

_DELIVERY_ACK_RE = re.compile(
    r"^(?:（语音已发送）|\(语音已发送\)|语音已发送[，,。.！!？?\s]*)+"
)
_VOICE_TEXT_NOISE_RE = re.compile(r"[\s，,。.！!？?、；;：:\"'“”‘’（）()【】\[\]\u200b]")


def _normalize_voice_text(text: str) -> str:
    return _VOICE_TEXT_NOISE_RE.sub("", text or "")


def _clean_voice_final(spoken: str, final: str) -> str:
    """返回最终要发送的文字；返回空串表示这是重复/确认语，应抑制。"""
    text = (final or "").replace(ZERO_WIDTH, "").strip()
    text = _DELIVERY_ACK_RE.sub("", text).strip()
    if not text:
        return ""
    if not spoken:
        return text
    if _normalize_voice_text(text) == _normalize_voice_text(spoken):
        return ""
    # 模型把朗读文本和新回答拼在一起时，去掉开头的朗读文本。
    if text.startswith(spoken):
        rest = text[len(spoken):].lstrip("，,。.！!？?、；;：: \n")
        return rest
    return text
# 各量化版本拉起服务大约需要的显存（MB，依据官方文档 + 实测）
QUANT_VRAM_MB = {
    "f16": 7000,
    "q8_0": 3420,
    "q6_k": 2920,
    "q4_k": 2420,
    "q3_k": 2100,
    "q2_k": 1800,
}
DEFAULT_VRAM_NEED_MB = 3420  # 识别不出时按 Q8_0 估
TTS_VRAM_MARGIN_MB = 512
# 提交内存低于这个值就拒绝启动（防止把系统顶死）
COMMIT_SAFE_MB = 1536
# 服务本身还占约 3.8 GB 内存，留 512 余量
QUANT_RAM_MB = {
    "f16": 6500,
    "q8_0": 4200,
    "q6_k": 3700,
    "q4_k": 3200,
    "q3_k": 2900,
    "q2_k": 2500,
}
DEFAULT_RAM_NEED_MB = 4200

USAGE_TTS = (
    "用法：\n"
    "· /tts 你好呀                     （自动分析语气）\n"
    "· /tts #温柔 晚安啦               （#语气 + 空格 + 正文）\n"
    "· /tts #无奈 [叹气] 算了，当我没问 （可插入 [笑] [轻笑] [叹气] [清嗓子] [停顿]）"
)


def split_style_prefix(raw: str) -> tuple[str, str]:
    """从 /tts 参数里拆出（正文, 语气），保留已知拟声事件。"""
    parts = parse_tts_input(raw, backend="local")
    return parts.speech, parts.style


# 三档静态风格预设（提示词实测：只能更慢/更轻，做不到更快/更响）
STYLE_PRESETS = {
    "normal": "",
    "gentle": "语速慢一些，声音轻一点。",
    "whisper": "语速非常慢，一个字一个字地拖长，音量很小像说悄悄话。",
}



def _as_int(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _as_float(value, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


SENT_END_CHARS = "。！？!?…"
LIST_START = re.compile(r"^(?:[-*•]|\d+[.、)]|[一二三四五六七八九十]+、)")


def _normalize_tts_text(text: str) -> str:
    """换行默认归一化：单换行→逗号，空行→句号；分段开关不影响这一步。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    def blank_repl(match):
        before = text[: match.start()].rstrip()
        if before and before[-1] in SENT_END_CHARS:
            return ""
        return "。"

    text = re.sub(r"[ \t]*\n(?:[ \t]*\n)+[ \t]*", blank_repl, text)

    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch != "\n":
            out.append(ch)
            i += 1
            continue

        prev = ""
        for c in reversed(out):
            if not c.isspace():
                prev = c
                break
        nxt = ""
        j = i + 1
        while j < len(text) and text[j].isspace():
            j += 1
        if j < len(text):
            nxt = text[j]

        if prev in SENT_END_CHARS or prev in "，,；;：:":
            pass
        elif nxt in SENT_END_CHARS or nxt in "，,；;：:":
            pass
        else:
            out.append("，")
        i += 1

    return "".join(out).strip().lstrip("。，,；;：:")


def split_for_tts(text: str, max_chars: int = 30, *, min_chars: int = 0) -> list[str]:
    """Measure only spoken text. Attach events after merging short phrases."""
    text = _normalize_tts_text(text)
    if not text:
        return []
    plain, marks = event_layout(text)
    if len(plain) <= min_chars or not plain.strip():
        return [text]
    pieces = _split_plain(plain, max_chars)
    if len(pieces) <= 1:
        return [text]
    return attach_events(plain, pieces, marks)


def _split_plain(text: str, max_chars: int) -> list[str]:
    blocks = [b.strip() for b in text.split("\n") if b.strip()]
    result: list[str] = []

    for block in blocks:
        local: list[str] = []

        def push(piece: str) -> None:
            piece = (piece or "").strip()
            if not piece:
                return
            if local and len(piece) < 10 and len(local[-1]) + len(piece) <= max_chars + 10:
                local[-1] = local[-1] + piece
                return
            local.append(piece)

        parts = [p for p in re.split(r"(?<=[。！？!?…])", block) if p.strip()]
        for part in parts:
            part = part.strip()
            if not part:
                continue
            if len(part) <= max_chars:
                push(part)
                continue

            pieces = [s for s in re.split(r"(?<=[，,、；;：:])", part) if s.strip()]
            if len(pieces) <= 1:
                push(part)
                continue

            cur = ""
            for piece in pieces:
                piece = piece.strip()
                if not piece:
                    continue
                if len(piece) > max_chars:
                    if cur:
                        push(cur)
                        cur = ""
                    push(piece)
                elif cur and len(cur) + len(piece) <= max_chars:
                    cur += piece
                else:
                    if cur:
                        push(cur)
                    cur = piece
            if cur:
                push(cur)

        if len(local) >= 2 and len(local[-1]) < 10 and len(local[-2]) + len(local[-1]) <= max_chars + 10:
            local[-2] = local[-2] + local[-1]
            local.pop()
        result.extend(local)

    return [s for s in result if s.strip()]


def _group_get(cfg, key: str, default=None):
    """先读 split_synthesis 分组，再回退到扁平键（兼容旧配置）。"""
    try:
        sub = cfg.get("split_synthesis")
        if isinstance(sub, dict) and key in sub:
            return sub[key]
    except Exception:  # noqa: BLE001
        pass
    return cfg.get(key, default)


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "是")
    return default


def _plugin_meta(fallback_version: str = "0.0.0", fallback_desc: str = "") -> tuple[str, str]:
    """从同目录 metadata.yaml 读 (desc, version)，避免和 @register 里写的不一致。"""
    desc, version = fallback_desc, fallback_version
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "metadata.yaml")
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("desc:") and len(line) > 5:
                    desc = line.split(":", 1)[1].strip().strip("\"'")
                elif line.startswith("version:") and len(line) > 8:
                    version = line.split(":", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return desc, version


_META_DESC, _META_VERSION = _plugin_meta()

@register(
    "astrbot_plugin_breeze_tts",
    "未知の未来",
    _META_DESC,
    _META_VERSION,
)
class BreezeTTSPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        cfg = config
        self.config = config

        self.enable_tts = _as_bool(cfg.get("enable_tts", True), True)
        self.backend_name = str(cfg.get("backend") or "local").strip().lower()
        self._tag = f"[BreezeTTS][{self.backend_name}]"
        if self.backend_name not in ("local", "cloud"):
            logger.warning(f"{self._tag} 未知 backend=%s，回退 local", self.backend_name)
            self.backend_name = "local"
            self._tag = f"[BreezeTTS][{self.backend_name}]"
        cloud_cfg = cfg.get("cloud")
        cloud_cfg = cloud_cfg if isinstance(cloud_cfg, dict) else {}
        self.cloud_base_url = str(
            cloud_cfg.get("base_url") or "https://api.breeze.blue/v1"
        ).strip()
        raw_key = str(cloud_cfg.get("api_key") or "").strip()
        self.cloud_api_key = ""
        if raw_key and is_encrypted(raw_key):
            decrypted = decrypt_secret(raw_key)
            if decrypted:
                self.cloud_api_key = decrypted
            else:
                logger.warning(
                    f"{self._tag} 云端 API Key 无法解密（可能换过 Windows 账户或机器），请重新填写"
                )
        elif raw_key:
            self.cloud_api_key = raw_key
            encrypted = encrypt_secret(raw_key)
            if encrypted:
                cloud_cfg["api_key"] = encrypted
                try:
                    self.config.save_config(cfg)
                    logger.info(f"{self._tag} 云端 API Key 已用 Windows DPAPI 加密保存")
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        f"{self._tag} 云端 API Key 加密回写失败：%s", type(exc).__name__
                    )
        self.cloud_voice_id = str(cloud_cfg.get("voice_id") or "").strip()
        self.cloud_voice_name = ""
        # Breeze Blue 当前固定默认模型、WAV 输出；音量/增强不单独暴露。
        self.cloud_guidance_scale = 1.0
        self.cloud_speed = 1.0
        self.cloud_volume = 1.0
        self.cloud_timeout = 90
        self.cloud_max_concurrency = 2
        local_cfg = cfg.get("local")
        local_cfg = local_cfg if isinstance(local_cfg, dict) else {}

        def _local(key, default):
            return local_cfg.get(key, cfg.get(key, default))
        self.tts_probability = _as_int(cfg.get("tts_probability", 50), 50, 0, 100)
        self.min_length = _as_int(cfg.get("min_length", 5), 5, 1, 1000)
        # 单条防呆上限：与 Breeze Blue 单次输入上限保持一致
        self.max_total_chars = 1000
        self.blocked_words = [str(w) for w in (cfg.get("blocked_words") or []) if str(w).strip()]

        # 服务地址只由「服务端口」决定（127.0.0.1:端口），连接/启动/探测共用
        self.service_port = _as_int(_local("service_port", 9000), 9000, 1, 65535)
        self.breeze_api = f"http://127.0.0.1:{self.service_port}"
        self.voice_id = str(_local("voice_id", "") or "").strip()
        self.cfg_scale = _as_float(cfg.get("cfg_scale", 2.5), 2.5, 1.0, 10.0)
        self.cloud_guidance_scale = self.cfg_scale
        self.timeout = _as_int(_local("timeout", 90), 90, 5, 300)
        mode = str(_local("sampling_mode", "natural") or "natural").strip().lower()
        self.sampling_mode = mode if mode in {"natural", "stable", "custom"} else "natural"
        self.sampling_temperature = _as_float(
            _local("sampling_temperature", 0.9), 0.9, 0.0, 5.0
        )
        self.sampling_top_k = _as_int(
            _local("sampling_top_k", 50), 50, 0, 500
        )
        self.sampling_top_p = _as_float(
            _local("sampling_top_p", 1.0), 1.0, 0.0, 1.0
        )
        self.sampling_repetition_penalty = _as_float(
            _local("sampling_repetition_penalty", 1.1), 1.1, 0.0, 3.0
        )
        self.sampling_random_seed = _as_bool(
            _local("sampling_random_seed", True), True
        )
        self.sampling_seed = _as_int(
            _local("sampling_seed", 42), 42, 0, 2**31 - 1
        )
        self.cloud_timeout = _as_int(cloud_cfg.get("timeout", 90), 90, 5, 300)

        self.enable_auto_instruction = _as_bool(cfg.get("enable_auto_instruction", True), True)
        self.auto_instruction_timeout = _as_float(cfg.get("auto_instruction_timeout", 4.0), 4.0, 2.0, 10.0)
        self.event_mode = str(cfg.get("event_mode", "跟随语气"))
        self.event_memory = EventMemory()
        self.llm_recognition = str(cfg.get("llm_recognition") or "").strip()
        self.style_preset = str(cfg.get("style_preset") or "normal").strip() or "normal"
        self.custom_instruction = str(cfg.get("custom_instruction") or "").strip()

        self.speed = _as_float(cfg.get("speed", 1.0), 1.0, 0.5, 2.0)
        if "speed" not in cfg and cfg.get("speed_ratio") is not None:
            # 兼容旧配置：-50~100 百分比换算成 0.5x~2.0x
            try:
                old_ratio = float(cfg.get("speed_ratio") or 0)
            except (TypeError, ValueError):
                old_ratio = 0.0
            self.speed = max(0.5, min(2.0, 1.0 + old_ratio / 100.0))
        # audio_ops / 云端接口仍使用百分比参数
        self.speed_ratio = max(-50, min(100, round((self.speed - 1.0) * 100)))
        self.pitch_shift = _as_int(cfg.get("pitch_shift", 0), 0, -12, 12)
        self.volume = _as_float(cfg.get("volume", 1.0), 1.0, 0.5, 2.0)
        self.cloud_volume = self.volume

        self.enable_llm_response = _as_bool(cfg.get("enable_llm_response", False), False)

        self.enable_tts_command = _as_bool(cfg.get("enable_tts_command", True), True)

        # ---- 本地服务（模型目录 / 起停控制）----
        self.model_dir = str(_local("model_dir", "") or "").strip()
        self.model_file = str(_local("model_file", "") or "").strip()
        self.service_parallel = _as_int(_local("service_parallel", 4), 4, 1, 16)
        self.service_warmup = _as_bool(_local("service_warmup", False), False)
        self.idle_stop_minutes = _as_int(_local("idle_stop_minutes", 5), 5, 0, 1440)
        # 检查间隔：最小值 30s，最大值动态跟随「空闲停止时间 × 60」
        self.split_enabled = _as_bool(_group_get(cfg, "split_enabled", True), True)
        self.split_min_chars = _as_int(
            _group_get(cfg, "split_min_chars", 30), 30, 10, 200
        )
        self.split_max_chars = _as_int(
            _group_get(cfg, "split_max_chars", 30), 30, 10, 200
        )
        self.split_gap_ms = _as_int(_group_get(cfg, "split_gap_ms", 350), 350, 0, 2000)
        self.split_parallel = _as_bool(_group_get(cfg, "split_parallel", True), True)
        self.auto_start_service = _as_bool(_local("auto_start_service", True), True)
        self.preload_on_load = _as_bool(_local("preload_on_load", True), True)
        self._auto_start_task = None
        # 持久化数据按 AstrBot 规范放 data/plugin_data/<插件名>；拿不到就退回插件目录
        try:
            data_dir = str(StarTools.get_data_dir(str(getattr(self, "name", "") or "") or None))
        except Exception:  # noqa: BLE001
            data_dir = ""
        self.data_dir = data_dir
        self.service = None
        if self.backend_name == "local":
            self.service = ServiceManager(
                plugin_dir=os.path.dirname(os.path.abspath(__file__)),
                model_dir=self.model_dir,
                model_file=self.model_file,
                port=self.service_port,
                parallel=self.service_parallel,
                data_dir=data_dir,
                warmup=self.service_warmup,
            )
        self._inflight = 0
        self._preview_temp_ids: set[str] = set()
        self._preview_lock = asyncio.Lock()
        self.synth_jobs = TtsJobRegistry()
        self._last_use = 0.0
        self._prewarm_task = None
        self._idle_handle = None
        self._idle_warn_handle = None
        self._cycle_start = 0.0
        self._stop_pending = False
        # 串行化「启动/停止」与「合成开始」：避免空闲停止在合成刚起步时把服务杀掉
        self._service_gate = asyncio.Lock()
        self._idle_warned = False
        self._resource_warn_at: dict[str, float] = {}

        self.gpu = GpuProbe() if self.backend_name == "local" else None
        if self.backend_name == "cloud":
            self.voice_id = self.cloud_voice_id
            self.client = BreezeCloudClient(
                base_url=self.cloud_base_url,
                api_key=self.cloud_api_key,
                voice_id=self.cloud_voice_id,
                guidance_scale=self.cloud_guidance_scale,
                speed=self.cloud_speed,
                volume=self.cloud_volume,
                timeout=self.cloud_timeout,
            )
            self.cloud_sem = asyncio.Semaphore(self.cloud_max_concurrency)
        else:
            self.client = BreezeTTSClient(
                api_base=self.breeze_api,
                voice=self.voice_id,
                cfg_scale=self.cfg_scale,
                timeout=self.timeout,
                volume=self.volume,
            )
            self.cloud_sem = None

        if not audio_ops._HAS_NUMPY and (self.speed_ratio or self.pitch_shift):
            logger.warning(f"{self._tag} 环境缺少 numpy，语速/音调后处理将不生效")

        # clone_tts 工具：总开关关闭时完全不注册
        if self.enable_tts:
            tool = BreezeTTSTool(plugin=self)
            suggest_events = self.event_mode != "关闭" and (
                self.event_mode != "跟随语气" or (self.enable_auto_instruction and not self.custom_instruction)
            )
            tags = local_event_hint() if suggest_events else ""
            tool.description = (
                "把文本转成语音发出去。当用户想听声音、让你说句话、或要求用语音回答时调用。"
                f"text 是你要说的内容，长度需在 {self.min_length}~{self.max_total_chars} 字之间；"
                "context_texts 是你希望的说话风格（可选）。"
            )
            if self.backend_name == "local" and tags:
                tool.description += (
                    f"可用拟声事件：{tags}。"
                    "仅在语境自然时选一个标签，中文和英文二选一，不要堆叠。"
                )
            else:
                tool.description += "不要主动添加拟声事件标签。"
            self.context.add_llm_tools(tool)

        # 「服务控制」页的接口（选目录 / 起停服务）
        try:
            register_web_apis(self)
        except Exception:  # noqa: BLE001
            logger.exception(f"{self._tag} 服务控制接口注册失败")

    async def _stop_stale_local_service(self) -> None:
        """云端模式下清理本插件遗留的本地服务，保证只跑一个后端。"""
        try:
            manager = ServiceManager(
                plugin_dir=os.path.dirname(os.path.abspath(__file__)),
                model_dir=self.model_dir,
                model_file=self.model_file,
                port=self.service_port,
                parallel=self.service_parallel,
                data_dir=self.data_dir,
                warmup=self.service_warmup,
            )
            loop = asyncio.get_running_loop()
            healthy, _ = await loop.run_in_executor(None, manager.health, 1.0)
            if not healthy:
                return
            result = await loop.run_in_executor(None, manager.stop)
            logger.info(f"{self._tag} 云端模式清理本地遗留服务：{result.get('message')}")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{self._tag} 清理本地遗留服务失败：{exc}")

    async def initialize(self):
        """插件启用时：本地检查服务；云端只校验配置与 API。"""
        if self.data_dir:
            from .preview_history import cleanup_loop
            self._history_task = asyncio.create_task(cleanup_loop(self.data_dir))
        self._last_use = time.time()
        if self.backend_name == "cloud":
            if not self.cloud_api_key:
                logger.warning(f"{self._tag} 云端模式缺少 API Key，语音会跳过")
                return
            if not self.cloud_voice_id:
                logger.warning(f"{self._tag} 云端模式缺少 voice_id，语音会跳过")
                return
            await self._stop_stale_local_service()
            ok = await self.client.health()
            if ok:
                self.cloud_voice_name = await self.client.voice_name(self.cloud_voice_id)
                logger.info(
                    f"{self._tag} 云端模式已就绪：%s，音色：%s",
                    self.cloud_base_url,
                    self.cloud_voice_name or self.cloud_voice_id,
                )
            else:
                logger.warning(
                    f"{self._tag} 云端模式已启用，但 API 暂不可达：%s（语音会跳过）",
                    self.cloud_base_url,
                )
            return
        self._schedule_idle_stop()
        ok = await self.client.health()
        if not ok:
            if self.auto_start_service and self.preload_on_load:
                logger.info(f"{self._tag} 服务离线，正在预加载…")
                # 保留引用，防止任务被垃圾回收（asyncio 只持弱引用）
                self._auto_start_task = asyncio.create_task(self._auto_start_service())
            elif self.auto_start_service:
                logger.info(f"{self._tag} 服务离线（启动时不预加载，首条语音再拉起）")
            else:
                logger.warning(
                    f"{self._tag} 已启用，但连不上服务 {self.breeze_api}"
                    "（确认服务确实跑在这个端口，可在「服务端口」里改；"
                    "或到「服务控制」页点一下启动）；语音会静默跳过，文本回复不受影响"
                )
            return

        await self._refresh_voice()

        logger.info(f"{self._tag} 已启用，服务在线：{self.breeze_api}，音色：{self.voice_id or '（未识别）'}")

    async def _refresh_voice(self) -> list[str]:
        """刷新服务端音色列表，顺便补齐没填的 voice_id。"""
        raw_voices = await self.client.list_voices()
        voices = [
            str(item.get("id") if isinstance(item, dict) else item)
            for item in raw_voices
            if str(item.get("id") if isinstance(item, dict) else item).strip()
        ]
        if not self.voice_id:
            if voices:
                self.voice_id = voices[0]
                self.client.voice = voices[0]
                preview = ", ".join(voices[:5])
                if len(voices) > 5:
                    preview += f" 等 {len(voices)} 个"
                logger.info(
                    f"{self._tag} 未配置 voice_id，自动使用第一个音色：{voices[0]}"
                    f"（服务端共 {len(voices)} 个：{preview}）"
                )
            else:
                logger.warning(
                    f"{self._tag} 服务端还没有任何音色，语音合成会失败；"
                    "请先按 README 的「克隆音色」步骤克隆一个"
                )
        elif voices and self.voice_id not in voices:
            preview = ", ".join(voices[:5])
            if len(voices) > 5:
                preview += f" 等 {len(voices)} 个"
            logger.warning(
                f"{self._tag} 音色 '{self.voice_id}' 不在服务端列表中，"
                f"现有音色：{preview}"
            )
        return voices

    async def _auto_start_service(self):
        """按配置自动拉起本地模型服务（异步，不阻塞插件加载）。"""
        if self.backend_name != "local":
            return
        if not IS_WINDOWS:
            logger.info(f"{self._tag} 非 Windows 环境，跳过自动启动本地服务")
            return
        if not self.service.model_dir:
            logger.info(f"{self._tag} 配置里没填「本地模型目录」，跳过自动启动")
            return
        try:
            loop = asyncio.get_running_loop()
            need_v = self.vram_need_mb() + TTS_VRAM_MARGIN_MB
            need_r = self.ram_need_mb()
            free_v = await loop.run_in_executor(None, self.free_vram_mb)
            free_r = await loop.run_in_executor(None, self.free_ram_mb)
            free_commit = await loop.run_in_executor(None, self.free_commit_mb)
            if free_commit is not None and free_commit < COMMIT_SAFE_MB:
                self._warn_resource(
                    "auto-commit",
                    f"提交内存只剩 {free_commit} MB（低于 {COMMIT_SAFE_MB} MB），暂不自动启动",
                )
                return
            if (free_v is not None and free_v < need_v) or (
                free_r is not None and free_r < need_r
            ):
                self._warn_resource(
                    "auto-resource",
                    f"资源不足（显存 {free_v}/{need_v} MB，内存 {free_r}/{need_r} MB），"
                    f"暂不自动启动；下次语音请求会再检查",
                )
                return
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{self._tag} 启动前检查失败，继续尝试启动：{exc}")
        logger.info(f"{self._tag} 探测不到服务，按配置自动启动本地模型（首次加载约 5~10 秒）…")
        try:
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, self.service.start)
        except Exception:  # noqa: BLE001
            logger.exception(f"{self._tag} 自动启动异常")
            return
        if not result.get("ok"):
            logger.warning(f"{self._tag} 自动启动失败：{result.get('message')}")
            return
        logger.info(f"{self._tag} {result.get('message')}")
        self.breeze_api = f"http://127.0.0.1:{self.service_port}"
        self.client.api_base = self.breeze_api
        await self._refresh_voice()

    def _cancel_idle_timers(self) -> None:
        for handle in (self._idle_handle, self._idle_warn_handle):
            if handle is not None:
                handle.cancel()
        self._idle_handle = None
        self._idle_warn_handle = None

    def _arm_cycle(self) -> None:
        """记录本轮“服务开始被使用”的时间，用于硬上限。"""
        if not self._cycle_start:
            self._cycle_start = time.time()

    def _schedule_idle_stop(self) -> None:
        """软截止 = 最后活动 + 空闲分钟；硬上限 = 本轮开始 + 2×空闲分钟。"""
        if self.backend_name != "local":
            return
        self._cancel_idle_timers()
        if not self.idle_stop_minutes or not self._last_use:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        soft = self.idle_stop_minutes * 60
        start = self._cycle_start or self._last_use
        deadline = min(self._last_use + soft, start + soft * 2)
        delay = max(1, deadline - time.time())
        self._idle_warn_handle = loop.call_later(max(1, delay - 30), self._idle_warn)
        self._idle_handle = loop.call_later(delay, lambda: asyncio.create_task(self._idle_stop()))

    def _idle_warn(self) -> None:
        if self._inflight:
            return
        logger.info(
            f"{self._tag} 空闲将满 {self.idle_stop_minutes} 分钟，约 30 秒后停止服务"
        )

    async def _idle_stop(self) -> None:
        if self.backend_name != "local":
            return
        loop = asyncio.get_running_loop()
        async with self._service_gate:
            if self._inflight:
                self._stop_pending = True
                logger.info(f"{self._tag} 到停止时间但仍在合成，等这次合成结束就停止")
                return
            await self._do_stop(loop)

    async def _do_stop(self, loop) -> None:
        if self.backend_name != "local":
            return
        if not await loop.run_in_executor(None, self.client_health):
            # 服务已经不在（可能被手动停掉）：清空计时状态，避免残留
            self._last_use = 0.0
            self._cycle_start = 0.0
            self._stop_pending = False
            self._cancel_idle_timers()
            return
        logger.info(f"{self._tag} 空闲 {self.idle_stop_minutes} 分钟，停止服务释放显存")
        result = await loop.run_in_executor(None, self.service.stop)
        logger.info(f"{self._tag} {result.get('message')}")
        self._last_use = 0.0
        self._cycle_start = 0.0
        self._stop_pending = False
        self._cancel_idle_timers()

    def client_health(self) -> bool:
        if self.backend_name != "local" or self.service is None:
            return False
        return bool(self.service.health(timeout=0.5)[0])

    async def terminate(self):
        task = getattr(self, "_history_task", None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._cancel_idle_timers()
        if self._prewarm_task is not None and not self._prewarm_task.done():
            self._prewarm_task.cancel()
        if self._auto_start_task is not None and not self._auto_start_task.done():
            self._auto_start_task.cancel()
        close = getattr(self.client, "close", None)
        if close is not None:
            await close()
        if self.backend_name == "cloud":
            logger.info(f"{self._tag} 插件已停用/卸载（云端模式无本地进程）")
            return
        try:
            next_backend = str(self.config.get("backend") or "local").strip().lower()
        except Exception:  # noqa: BLE001
            next_backend = "local"
        if next_backend != "local":
            # 从本地切到云端：重载时把遗留的本地服务停掉，保证只跑一个后端。
            try:
                loop = asyncio.get_running_loop()
                result = await loop.run_in_executor(None, self.service.stop)
                logger.info(f"{self._tag} 已切换云端，停止遗留本地服务：{result.get('message')}")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"{self._tag} 切换云端时停止本地服务失败：{exc}")
            return
        # 注意：插件停用/重载时故意不结束本地服务，避免「改个配置服务就断了」。
        # 需要停服务请用「服务控制」页的按钮。
        logger.info(f"{self._tag} 插件已停用/卸载（本地服务保持运行，可在服务控制页手动停止）")

    def probability(self, percent: float) -> bool:
        p = max(0.0, min(100.0, float(percent)))
        return random.random() < (p / 100)

    def hit_blocked(self, text: str) -> bool:
        if not self.blocked_words:
            return False
        low = text.lower()
        return any(w.lower() in low for w in self.blocked_words)

    def cfg_for(self, instruction: str, has_events: bool = False) -> float:
        """有语气指令或本地拟声事件时用配置的引导强度，否则用 1.0 换速度。"""
        if instruction:
            return self.cfg_scale
        if self.backend_name == "local" and has_events:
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
        return STYLE_PRESETS.get(self.style_preset, "")

    def style_instruction(self, preset: str) -> str:
        """按预设 id 取指令文本（页面试听用；没传就回退当前设置）。"""
        return STYLE_PRESETS.get(preset or self.style_preset, "")

    async def resolve_instruction(self, event: AstrMessageEvent, text: str) -> str:
        """兼容旧调用：只取语气，不在这里修改正文。"""
        _, instruction = await resolve_delivery(self, event, text)
        return instruction

    def _model_tag(self) -> str:
        """取模型文件名（小写）；没填就扫描目录里第一个 gguf。"""
        name = str(getattr(self, "model_file", "") or "").lower()
        if name:
            return name
        try:
            files = sorted(
                f.lower() for f in os.listdir(self.model_dir) if f.lower().endswith(".gguf")
            )
            return files[0] if files else ""
        except OSError:
            return ""

    def vram_need_mb(self) -> int:
        """按量化估算启动所需显存；识别不出按 Q8_0。"""
        name = self._model_tag()
        for key, need in QUANT_VRAM_MB.items():
            if key in name:
                return need
        return DEFAULT_VRAM_NEED_MB

    def ram_need_mb(self) -> int:
        """按量化估算启动所需内存；识别不出按 Q8_0。"""
        name = self._model_tag()
        for key, need in QUANT_RAM_MB.items():
            if key in name:
                return need
        return DEFAULT_RAM_NEED_MB

    def free_commit_mb(self) -> int | None:
        """读系统提交余量（MB）；读不到返回 None。"""
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullAvailPageFile // (1024 * 1024))
        except Exception:  # noqa: BLE001
            return None

    def free_ram_mb(self) -> int | None:
        """读系统可用内存（物理与提交余量取小），读不到返回 None。"""
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullAvailPhys // (1024 * 1024))
        except Exception:  # noqa: BLE001
            return None

    def free_vram_mb(self) -> int | None:
        """读当前显卡剩余显存（MB）：优先 PDH（A/N 通吃），失败再退回 nvidia-smi。"""
        try:
            value = self.gpu.free_mb()
            if value is not None:
                return value
        except Exception:  # noqa: BLE001
            pass
        try:
            out = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=memory.free",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=0x08000000,
            )
            lines = [x.strip() for x in out.stdout.splitlines() if x.strip()]
            return int(lines[0]) if lines else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def _warn_resource(self, key: str, message: str) -> None:
        """资源不足日志限频：同一状态 5 分钟内只 warning 一次。"""
        now = time.time()
        if now - self._resource_warn_at.get(key, 0.0) < 300:
            return
        self._resource_warn_at[key] = now
        logger.warning(f"{self._tag} {message}")

    async def _wait_resources(self) -> bool:
        """等待显存与内存都够；不足返回 False。"""
        loop = asyncio.get_running_loop()
        need_mb = self.vram_need_mb() + TTS_VRAM_MARGIN_MB
        ram_need = self.ram_need_mb()
        logger.info(
            f"{self._tag} 预计启动需要 {need_mb} MB 显存、{ram_need} MB 内存"
            f"（模型：{self.model_file or '自动'}）"
        )

        free_mb = await loop.run_in_executor(None, self.free_vram_mb)
        free_ram = await loop.run_in_executor(None, self.free_ram_mb)
        free_commit = await loop.run_in_executor(None, self.free_commit_mb)
        if free_commit is not None and free_commit < COMMIT_SAFE_MB:
            self._warn_resource(
                "commit",
                f"提交内存只剩 {free_commit} MB（低于 {COMMIT_SAFE_MB} MB），"
                f"跳过本次语音，避免把系统顶死",
            )
            return False
        waited = 0
        while (
            (free_mb is not None and free_mb < need_mb)
            or (free_ram is not None and free_ram < ram_need)
        ) and waited < 5:
            logger.debug(
                f"{self._tag} 资源不足（显存 {free_mb} MB/{need_mb} MB，"
                f"内存 {free_ram} MB/{ram_need} MB），等待其他程序释放…"
            )
            await asyncio.sleep(1)
            waited += 1
            free_mb = await loop.run_in_executor(None, self.free_vram_mb)
            free_ram = await loop.run_in_executor(None, self.free_ram_mb)

        if free_mb is not None and free_mb < need_mb:
            self._warn_resource(
                "vram",
                f"显存仍不足（可用 {free_mb} MB < {need_mb} MB），跳过本次语音",
            )
            return False
        if free_ram is not None and free_ram < ram_need:
            self._warn_resource(
                "ram",
                f"内存仍不足（可用 {free_ram} MB < {ram_need} MB），"
                f"跳过本次语音（避免合成超时）",
            )
            return False
        self._resource_warn_at.clear()
        return True

    async def _start_service(self) -> bool:
        """启动服务，失败重试一次。调用方需持有门锁。"""
        loop = asyncio.get_running_loop()
        logger.info(f"{self._tag} 服务离线，按需启动（约 2~3 秒）…")
        result = await loop.run_in_executor(None, self.service.start)
        if not result.get("ready"):
            logger.warning(
                f"{self._tag} 启动失败：{result.get('message')}，1 秒后重试一次"
            )
            await asyncio.sleep(1.0)
            result = await loop.run_in_executor(None, self.service.start)
        if not result.get("ready"):
            logger.warning(f"{self._tag} 重试仍失败：{result.get('message')}")
            return False
        self.breeze_api = f"http://127.0.0.1:{self.service_port}"
        self.client.api_base = self.breeze_api
        if not self.voice_id:
            await self._refresh_voice()
        return True

    async def begin_synth(self) -> bool:
        """确保服务在线并登记一次合成；失败返回 False。"""
        if self.backend_name == "cloud":
            if not self.cloud_api_key or not self.cloud_voice_id:
                logger.warning(f"{self._tag} 云端配置不完整，跳过语音")
                return False
            self._inflight += 1
            return True
        loop = asyncio.get_running_loop()
        async with self._service_gate:
            if not await loop.run_in_executor(None, self.client_health):
                if not self.auto_start_service:
                    logger.warning(f"{self._tag} 服务离线，自动启动未开启，跳过语音")
                    return False
                if not await self._wait_resources():
                    return False
                if not await self._start_service():
                    return False
                self.note_activity()
            self._inflight += 1
            return True

    def note_activity(self) -> None:
        """手动启动服务后也算一次“使用”，让空闲计时从零开始。"""
        self._last_use = time.time()
        if self.backend_name != "local":
            return
        self._arm_cycle()
        self._schedule_idle_stop()

    def end_synth(self) -> None:
        self._inflight = max(0, self._inflight - 1)
        if self.backend_name == "cloud":
            return
        self._last_use = time.time()
        if self._stop_pending:
            self._stop_pending = False
            try:
                asyncio.get_running_loop().create_task(self._idle_stop())
            except RuntimeError:
                pass
            return
        self._arm_cycle()
        self._schedule_idle_stop()

    def _split_concurrency(self) -> int:
        """分段并发数：local 看服务槽位；cloud 看云端并发上限。"""
        if not self.split_parallel:
            return 1
        if self.backend_name == "cloud":
            return max(1, self.cloud_max_concurrency)
        if self.service_parallel < 4:
            logger.debug(
                f"{self._tag} 服务并行槽只有 {self.service_parallel}，"
                f"分段改用串行，避免 409"
            )
            return 1
        return 2

    def _has_orphan_tag(self, text: str) -> bool:
        """True if split_for_tts would create a segment containing only tags."""
        if not self.split_enabled:
            return False
        try:
            segments = split_for_tts(text, self.split_max_chars, min_chars=self.split_min_chars)
        except Exception:  # noqa: BLE001
            return False
        for segment in segments:
            parts = parse_speech(
                segment,
                backend=self.backend_name,
                allow_events=True,
            )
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
    ):
        """按配置分段合成；短文本直接整段。

        voice / speed_ratio / pitch_shift 用于试听覆盖，不传则使用插件当前配置。
        """
        text = _normalize_tts_text(text)
        speed = self.speed_ratio if speed_ratio is None else speed_ratio
        pitch = self.pitch_shift if pitch_shift is None else pitch_shift
        chosen_voice = voice or self.voice_id or None
        sampling: dict | None = None
        seed: int | None = None
        if self.backend_name == "local":
            resolved = self.sampling_for(seed_override)
            sampling, seed = resolved.params, resolved.seed
        segments = (
            split_for_tts(text, self.split_max_chars, min_chars=self.split_min_chars)
            if self.split_enabled
            else [text]
        )
        if len(segments) <= 1:
            if self.backend_name == "cloud":
                async with self.cloud_sem:
                    return await self.client.synth(
                        text=text,
                        instructions=instruction or None,
                        speed_ratio=speed,
                        pitch_shift=pitch,
                        cfg_scale=cfg,
                        voice=chosen_voice,
                    )
            return await self.client.synth(
                text=text,
                instructions=instruction or None,
                speed_ratio=speed,
                pitch_shift=pitch,
                cfg_scale=cfg,
                voice=chosen_voice,
                sampling=sampling,
                seed=seed,
            )

        concurrency = self._split_concurrency()
        logger.debug(
            f"{self._tag} 分段合成：{len(segments)} 段，"
            f"段间 {self.split_gap_ms} ms，并发 {concurrency} → "
            f"{[len(s) for s in segments]}"
        )
        sem = asyncio.Semaphore(concurrency)

        async def _one(seg: str):
            async with sem:
                if self.backend_name == "cloud":
                    async with self.cloud_sem:
                        return await self.client.synth(
                            text=seg,
                            instructions=instruction or None,
                            speed_ratio=speed,
                            pitch_shift=pitch,
                            cfg_scale=cfg,
                            voice=chosen_voice,
                            pad_ms=0,
                            lead_ms=0,
                        )
                return await self.client.synth(
                    text=seg,
                    instructions=instruction or None,
                    speed_ratio=speed,
                    pitch_shift=pitch,
                    cfg_scale=cfg,
                    voice=chosen_voice,
                    pad_ms=0,
                    lead_ms=0,
                    sampling=sampling,
                    seed=seed,
                )

        parts = list(await asyncio.gather(*(_one(seg) for seg in segments)))
        if any(p is None for p in parts):
            return None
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
        began = False
        wav = None
        try:
            # 惰性兜底 + 按需启动 + 登记合成（与空闲停止互斥）
            if not await self.begin_synth():
                self.synth_jobs.failed(job, "service_unavailable")
                return None
            began = True
            self.synth_jobs.running(job)
            logger.debug(f"{self._tag} 合成任务 {job.job_id} 开始")

            if not voice_id and not self.voice_id:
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
            logger.debug(
                f"{self._tag} 语气指令：{instruction or '（无）'} | 文本：{text[:30]}"
            )
            cfg = (
                self.cfg_for(instruction, has_speech_events(text))
                if cfg_scale is None
                else cfg_scale
            )
            job_seed = seed_override
            if job_seed is None and self.backend_name == "local":
                job_seed = self.sampling_for().seed
            wav = await self.synth_wav(
                text,
                instruction,
                cfg,
                voice=voice_id,
                speed_ratio=speed_ratio,
                pitch_shift=pitch_shift,
                seed_override=job_seed,
            )
            if not wav and self.backend_name == "local" and cfg_fallback and cfg > 1.0:
                # 带引导的请求在显卡繁忙时可能超时；同一任务内退回无引导重试。
                logger.debug(f"{self._tag} 引导合成失败，改用不带引导的快速模式重试")
                wav = await self.synth_wav(
                    text,
                    instruction,
                    1.0,
                    voice=voice_id,
                    speed_ratio=speed_ratio,
                    pitch_shift=pitch_shift,
                    seed_override=job_seed,
                )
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
            logger.debug(f"{self._tag} 合成任务 {job.job_id} 完成")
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

    @filter.on_llm_request()
    async def cold_start_prewarm_hook(self, event, _req):
        """服务离线时，在 LLM 思考期间后台拉起服务。"""
        if self.backend_name != "local":
            return
        if not self.enable_tts or not self.auto_start_service:
            return
        loop = asyncio.get_running_loop()
        if await loop.run_in_executor(None, self.client_health):
            return
        if self._prewarm_task is not None and not self._prewarm_task.done():
            return
        self._prewarm_task = asyncio.create_task(self._prewarm())

    async def _prewarm(self) -> None:
        """LLM 思考期间提前启动服务，省掉正式合成前的等待。"""
        if self.backend_name != "local":
            return
        loop = asyncio.get_running_loop()
        try:
            async with self._service_gate:
                if await loop.run_in_executor(None, self.client_health):
                    return
                if not await self._wait_resources():
                    return
                logger.info(f"{self._tag} 检测到冷启动，提前拉起服务…")
                if await self._start_service():
                    self.note_activity()
                    logger.info(f"{self._tag} 预热完成，服务已就绪")
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{self._tag} 预热失败：{exc}")

    @filter.on_decorating_result()
    async def on_decorating_result(self, event: AstrMessageEvent):
        try:
            if not self.enable_tts:
                return

            result = event.get_result()
            if result is None or not result.chain:
                logger.debug(f"{self._tag} LLM 响应为空，跳过语音")
                return

            # 本轮走过 clone_tts（保留文字开启时）：按工具文本统一出「文字 + 语音」，内容一致
            tool_text = str(event.get_extra("breeze_tool_text") or "").strip()
            if tool_text:
                tool_speech = str(
                    event.get_extra("breeze_tool_speech_text") or tool_text
                ).strip()
                task = event.get_extra("breeze_tool_task")
                if task is not None:
                    try:
                        audio_b64 = await task  # 工具里已经开跑，通常此时刚好拿结果
                    except Exception:  # noqa: BLE001
                        logger.exception(f"{self._tag} 工具后台合成失败")
                        audio_b64 = None
                else:
                    instruction = str(
                        event.get_extra("breeze_tool_instruction") or ""
                    ).strip() or (self.custom_instruction or self.preset_instruction())
                    audio_b64 = await self.synthesize(event, tool_speech, instruction)
                if audio_b64:
                    result.chain = [
                        Comp.Plain(tool_text),
                        Comp.Record.fromBase64(audio_b64),
                    ]
                    logger.debug(f"{self._tag} 已按工具文本统一发送「文字 + 语音」")
                else:
                    logger.warning(f"{self._tag} 工具文本配音失败，回退文字并提示")
                    result.chain = [
                        Comp.Plain(tool_text),
                        Comp.Plain(f"\n{VOICE_FAIL_TEXT}"),
                    ]
                return

            # 只处理 LLM 产出（跳过指令返回等）
            if not result.is_llm_result():
                return

            text = "".join(
                c.text for c in result.chain if getattr(c, "text", "")
            ).strip()
            if not text:
                return
            parts = parse_speech(text, backend=self.backend_name, allow_events=True)
            display_text = parts.display
            speech_text = parts.speech
            if not display_text:
                logger.debug(f"{self._tag} 只有标签、没有可显示正文，跳过语音")
                return
            if not speech_text:
                if parts.has_events:
                    logger.debug(f"{self._tag} 标签在云端无对应合成文本，跳过语音")
                    return
                speech_text = display_text
            # 「保留文字」关闭时会用零宽字符抹掉文字，这里别再给空内容配音
            if not display_text.replace(ZERO_WIDTH, "").strip():
                logger.debug(f"{self._tag} 文字已被抹掉（只发语音模式），跳过装饰")
                return

            # 只保留一个防呆上限，正常长度交给分段合成
            if len(display_text) > self.max_total_chars:
                logger.debug(
                    f"{self._tag} 文本 {len(display_text)} 字超过防呆上限 {self.max_total_chars}，跳过"
                )
                return
            if len(display_text) < self.min_length:
                logger.debug(
                    f"{self._tag} 文本 {len(display_text)} 字低于下限 {self.min_length}，跳过"
                )
                return
            if self.hit_blocked(display_text):
                logger.debug(f"{self._tag} 命中屏蔽词，跳过语音")
                return
            lucky = event.get_extra("breeze_tts_lucky")
            if lucky is None:
                lucky = self.probability(self.tts_probability)
                event.set_extra("breeze_tts_lucky", lucky)
            if not lucky:
                logger.debug(f"{self._tag} 未命中概率，跳过语音")
                return

            if display_text != text:
                replaced = False
                for comp in result.chain:
                    if not hasattr(comp, "text"):
                        continue
                    comp.text = display_text if not replaced else ""
                    replaced = True

            logger.debug(f"{self._tag} 开始合成：{speech_text[:30]}")
            audio_b64 = await self.synthesize(event, speech_text, instruction_override=parts.style)
            if not audio_b64:
                # 合成失败：只发原文，不补任何兜底文案。
                logger.warning(f"{self._tag} 语音合成失败，本次只发原文")
                result.chain = [Comp.Plain(display_text)]
                return

            record = Comp.Record.fromBase64(audio_b64)
            if self.enable_llm_response:
                result.chain.append(record)
            else:
                result.chain = [record]

        except Exception:  # noqa: BLE001
            logger.exception(f"{self._tag} on_decorating_result 异常")

    @filter.command("tts")
    async def cmd_tts(self, event: AstrMessageEvent, text: GreedyStr):
        """把一段文字念成语音：/tts 你好呀"""
        if not self.enable_tts_command:
            return

        raw = str(text or "").strip()
        if not raw:
            yield event.plain_result(USAGE_TTS)
            return

        parts = parse_tts_input(raw, backend=self.backend_name)
        content, style = parts.speech, parts.style
        display = parts.display
        # /tts 命令参数里的换行常被上层折成空格；中文之间的空格按原换行处理
        content = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "，", content)
        display = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "，", display)
        if not content or not display.strip():
            yield event.plain_result(USAGE_TTS)
            return

        if self.hit_blocked(display):
            yield event.plain_result("这句话里有不适合朗读的内容，换个说法吧")
            return

        if len(display) > self.max_total_chars:
            yield event.plain_result(
                f"太长了（{len(display)} 字），单次最多 {self.max_total_chars} 字"
            )
            return

        logger.debug(
            f"{self._tag} /tts 手工合成：{content[:30]}"
            f" | 手写语气：{style or '（走自动分析）'}"
        )
        audio_b64 = await self.synthesize(event, content, instruction_override=style)
        if not audio_b64:
            logger.warning(f"{self._tag} /tts 合成失败")
            yield event.plain_result(VOICE_FAIL_TEXT)
            return

        yield event.chain_result([Comp.Record.fromBase64(audio_b64)])

    @filter.on_llm_response()
    async def handle_silence(self, event: AstrMessageEvent, resp: LLMResponse):
        if not event.get_extra("breeze_voice_silence_mode"):
            return
        try:
            event.set_extra("breeze_voice_silence_mode", False)
            spoken = str(event.get_extra("breeze_tool_text") or "").strip()
            cleaned = _clean_voice_final(spoken, resp.completion_text or "")
            if not cleaned:
                resp.completion_text = ZERO_WIDTH
                event.stop_event()
                return
            # 不是重复朗读，也不是“语音已发送”确认语：
            # 可能是 follow-up 的新回答，保留文字。
            resp.completion_text = cleaned
            chain = getattr(resp, "result_chain", None)
            parts = getattr(chain, "chain", None) if chain is not None else None
            if parts:
                first_plain = True
                for part in parts:
                    if isinstance(part, Comp.Plain):
                        part.text = cleaned if first_plain else ""
                        first_plain = False
            logger.debug(f"{self._tag} 检测到语音后的新内容，保留文字")
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{self._tag} 文字抑制失败：{exc}")


@dataclass
class BreezeTTSTool(FunctionTool[AstrAgentContext]):
    """让模型可以主动"开口说话"的工具"""

    name: str = "clone_tts"
    description: str = (
        "把文本转成语音发出去。当用户想听声音、让你说句话、或要求用语音回答时调用。"
        "text 是你要说的内容；context_texts 是你希望的说话风格（可选）。"
    )
    parameters: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "需要转换为语音的文本",
                },
                "context_texts": {
                    "type": "string",
                    "description": (
                        "可选的语气指令，用自然语言描述希望的语气/语速/音量，"
                        "例如：'温柔一点，语速稍慢'。不需要就留空。"
                    ),
                },
            },
            "required": ["text"],
        }
    )

    plugin: object = Field(default=None, repr=False)

    async def _background_synth(self, event, text, instruction):
        # 统一走 synthesize()，让工具语音也进入任务登记。
        return await self.plugin.synthesize(event, text, instruction)

    async def call(
        self, context: ContextWrapper[AstrAgentContext], **kwargs
    ) -> ToolExecResult:
        try:
            return await self._call(context, **kwargs)
        except Exception:  # noqa: BLE001
            tag = getattr(self.plugin, "_tag", "[BreezeTTS]")
            logger.exception(f"{tag} 工具执行异常")
            return "语音合成失败"

    async def _fallback_text(self, ev, text: str) -> str:
        logger.warning(f"{self.plugin._tag} 工具语音合成失败，回退文字并提示")
        try:
            await ev.send(
                ev.chain_result(
                    [Comp.Plain(f"{text}\n\n{VOICE_FAIL_TEXT}")]
                )
            )
        except Exception:  # noqa: BLE001
            logger.exception(f"{self.plugin._tag} 工具失败后发送原文出错")
            return "语音合成失败"
        ev.set_extra("breeze_voice_silence_mode", True)
        return "SUCCESS"

    async def _call(
        self, context: ContextWrapper[AstrAgentContext], **kwargs
    ) -> ToolExecResult:
        if not self.plugin:
            return "插件未正确初始化"
        if not self.plugin.enable_tts:
            return "语音合成已关闭"
        raw_text = str(kwargs.get("text") or "").strip()
        if not raw_text:
            return "文本不能为空"
        parts = parse_speech(
            raw_text,
            backend=self.plugin.backend_name,
            allow_events=True,
        )
        text = parts.display
        speech_text = parts.speech
        if not text:
            return "只有拟声标签，没有可朗读的正文"
        if not speech_text:
            if parts.has_events:
                return "拟声标签在当前后端没有可用的合成文本"
            speech_text = text

        limit = getattr(self.plugin, "max_total_chars", 1000)
        if len(text) > limit:
            return f"文本长度超过上限 {limit}，跳过语音合成"
        if len(text) < self.plugin.min_length:
            return f"文本长度低于下限 {self.plugin.min_length}，跳过语音合成"
        if self.plugin.hit_blocked(text):
            return "文本包含屏蔽词，跳过语音合成"

        instruction = str(kwargs.get("context_texts") or "").strip()
        if not instruction:
            instruction = parts.style
        if not instruction:
            instruction = self.plugin.custom_instruction or self.plugin.preset_instruction()

        ev = context.context.event
        ev.set_extra("breeze_tool_text", text)
        ev.set_extra("breeze_tool_speech_text", speech_text)
        if self.plugin.enable_llm_response:
            # 后台先合成，装饰钩子直接取用，只合成一次
            ev.set_extra("breeze_tool_instruction", instruction or "")
            ev.set_extra(
                "breeze_tool_task",
                asyncio.create_task(
                    self._background_synth(ev, speech_text, instruction)
                ),
            )
            return "SUCCESS"

        audio_b64 = await self.plugin.synthesize(ev, speech_text, instruction)
        if not audio_b64:
            return await self._fallback_text(ev, text)

        # chain_result() 是同步方法，实际发送交给 event.send()
        await ev.send(ev.chain_result([Comp.Record.fromBase64(audio_b64)]))
        ev.set_extra("breeze_voice_silence_mode", True)
        return "SUCCESS"

















