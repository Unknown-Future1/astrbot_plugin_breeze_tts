"""Breeze TTS 的 AstrBot 注册、生命周期及消息入口。"""

from __future__ import annotations
import asyncio
import os
import random
import re
import time
import astrbot.api.message_components as Comp
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.config import AstrBotConfig
from astrbot.core.provider.entities import LLMResponse
from astrbot.core.star.filter.command import GreedyStr
from .delivery_director import EventMemory
from .service.gpu_probe import GpuProbe
from .service.launcher import ServiceManager
from .service.runtime import ServiceRuntime
from .service.tts_jobs import TtsJobRegistry
from .settings import MANUAL_LIMIT, PluginSettings, _as_int, _group_get
from .segments import split_for_tts
from .speech_tags import parse_speech, parse_tts_input
from .synthesis import Synthesis
from .tts_api.breeze_api import BreezeTTSClient
from .tts_api.cloud_api import BreezeCloudClient
from .utils import audio_ops
from .voice_tool import (
    VOICE_FAIL_TEXT,
    ZERO_WIDTH,
    _clean_tool_reply,
    _clean_tool_chain,
    register_voice_tool,
    BreezeTTSTool,
    _clean_voice_final,
)
from .webapi import register_web_apis

# 保持既有导入路径，注册钩子只在入口模块定义。
__all__ = [
    "BreezeTTSPlugin",
    "BreezeTTSTool",
    "split_for_tts",
    "_as_int",
    "_group_get",
    "_clean_voice_final",
]

USAGE_TTS = (
    "用法：\n"
    "· /tts 你好呀                     （自动分析语气）\n"
    "· /tts #温柔 晚安啦               （#语气 + 空格 + 正文）\n"
    "· /tts #无奈 [叹气] 算了，当我没问 （可插入 [笑] [轻笑] [叹气] [清嗓子] [停顿]）"
)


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
class BreezeTTSPlugin(PluginSettings, ServiceRuntime, Synthesis, Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)

        self._load_settings(config)
        self.event_memory = EventMemory()
        self._auto_start_task = None
        # 持久化数据按 AstrBot 规范放 data/plugin_data/<插件名>；拿不到就退回插件目录
        try:
            data_dir = str(StarTools.get_data_dir(str(getattr(self, "name", "") or "") or None))
        except Exception:  # noqa: BLE001
            data_dir = ""
        self.data_dir = data_dir

        self.service = self._local_manager() if self.backend_name == "local" else None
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
        self._resource_warn_at: dict[str, float] = {}

        self.gpu = GpuProbe() if self.backend_name == "local" else None
        if self.backend_name == "cloud":
            self.voice_id = self.cloud_voice_id
            self.client = BreezeCloudClient(
                base_url=self.cloud_base_url,
                api_key=self.cloud_api_key,
                voice_id=self.cloud_voice_id,
                guidance_scale=self.cfg_scale,
                volume=self.volume,
                timeout=self.cloud_timeout,
            )
            self.cloud_sem = asyncio.Lock()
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
            register_voice_tool(self)

        # 「服务控制」页的接口（选目录 / 起停服务）
        try:
            register_web_apis(self)
        except Exception:  # noqa: BLE001
            logger.exception(f"{self._tag} 服务控制接口注册失败")

    def _local_manager(self):
        return ServiceManager(
            plugin_dir=os.path.dirname(os.path.abspath(__file__)),
            model_dir=self.model_dir,
            model_file=self.model_file,
            port=self.service_port,
            parallel=self.service_parallel,
            data_dir=self.data_dir,
            warmup=self.service_warmup,
        )

    async def _stop_stale_local_service(self) -> None:
        """云端模式下清理本插件遗留的本地服务，保证只跑一个后端。"""
        try:
            manager = self._local_manager()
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

        logger.info(
            f"{self._tag} 已启用，服务在线：{self.breeze_api}，音色：{self.voice_id or '（未识别）'}"
        )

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

    @filter.on_decorating_result()
    async def on_decorating_result(self, event: AstrMessageEvent):
        try:
            if not self.enable_tts:
                return

            result = event.get_result()
            if result is None or not result.chain:
                logger.debug(f"{self._tag} LLM 响应为空，跳过语音")
                return

            if not result.is_llm_result():
                return
            calls = event.get_extra("breeze_tool_calls")
            if calls:
                # 工具已负责发送，装饰阶段只清理重复文本。
                _clean_tool_chain(calls, result.chain)
                return

            text = "".join(
                c.text for c in result.chain if isinstance(c, Comp.Plain) and c.text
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

            if len(display_text) > self.max_length:
                logger.debug(
                    f"{self._tag} 文本 {len(display_text)} 字超过日常上限 {self.max_length}，跳过"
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
                    if not isinstance(comp, Comp.Plain):
                        continue
                    comp.text = display_text if not replaced else ""
                    replaced = True

            if event.get_extra("breeze_auto_result") is result:
                return
            event.set_extra("breeze_auto_result", result)
            logger.debug(f"{self._tag} 自动语音开始合成，{len(speech_text)} 字")
            audio_b64 = await self.synthesize(event, speech_text, instruction_override=parts.style)
            if not audio_b64:
                # 合成失败：只发原文，不补任何兜底文案。
                logger.warning(f"{self._tag} 语音合成失败，本次只发原文")
                return

            record = Comp.Record.fromBase64(audio_b64)
            if self.enable_llm_response:
                result.chain.append(record)
            else:
                # 只替换正文，保留表情、图片等非文字组件。
                chain = []
                inserted = False
                for component in result.chain:
                    if isinstance(component, Comp.Plain):
                        if not inserted:
                            chain.append(record)
                            inserted = True
                    else:
                        chain.append(component)
                result.chain = chain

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

        if len(display) > MANUAL_LIMIT:
            yield event.plain_result(
                f"太长了（{len(display)} 字），单次最多 {MANUAL_LIMIT} 字"
            )
            return

        logger.debug(
            f"{self._tag} /tts 手工合成：{content[:30]}" f" | 手写语气：{style or '（走自动分析）'}"
        )
        audio_b64 = await self.synthesize(event, content, instruction_override=style)
        if not audio_b64:
            logger.warning(f"{self._tag} /tts 合成失败")
            yield event.plain_result(VOICE_FAIL_TEXT)
            return

        yield event.chain_result([Comp.Record.fromBase64(audio_b64)])

    @filter.on_llm_response()
    async def handle_silence(self, event: AstrMessageEvent, resp: LLMResponse):
        calls = event.get_extra("breeze_tool_calls")
        if not calls or getattr(resp, "tools_call_name", None):
            return
        # 仅清理输出。停止事件会让 AstrBot 跳过本轮工具历史的保存。
        chain = getattr(getattr(resp, "result_chain", None), "chain", None)
        if chain:
            _clean_tool_chain(calls, chain)
            if not chain:
                resp.result_chain = None
                resp.completion_text = ""
        else:
            final = resp.completion_text or ""
            cleaned = _clean_tool_reply(calls, final)
            if cleaned != final:
                resp.completion_text = cleaned
