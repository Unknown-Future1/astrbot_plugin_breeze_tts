"""本地模型资源检查、服务预热、空闲停止和合成期计数。"""

from __future__ import annotations
import asyncio
import time
from astrbot.api import logger
from .launcher import IS_WINDOWS

from .resources import COMMIT_SAFE_MB, available_memory, required_memory


class ServiceRuntime:
    async def _refresh_voice(self) -> list[str]:
        """刷新服务端音色列表，顺便补齐没填的 voice_id。"""
        raw_voices = await self.client.list_voices()
        ids = (item.get("id") if isinstance(item, dict) else item for item in raw_voices)
        voices = [str(vid) for vid in ids if vid is not None and str(vid).strip()]
        preview = ", ".join(voices[:5])
        if len(voices) > 5:
            preview += f" 等 {len(voices)} 个"
        if not self.voice_id:
            if voices:
                self.voice_id = voices[0]
                self.client.voice = voices[0]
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
            logger.warning(
                f"{self._tag} 音色 '{self.voice_id}' 不在服务端列表中，" f"现有音色：{preview}"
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
            need_v, need_r = await loop.run_in_executor(
                None, required_memory, self.model_file, self.model_dir
            )
            free_v, free_r, free_commit = await loop.run_in_executor(
                None, available_memory, self.gpu
            )
            if free_commit is not None and free_commit < COMMIT_SAFE_MB:
                self._warn_resource(
                    "auto-commit",
                    f"提交内存只剩 {free_commit} MB（低于 {COMMIT_SAFE_MB} MB），暂不自动启动",
                )
                return
            if (free_v is not None and free_v < need_v) or (free_r is not None and free_r < need_r):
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
        logger.info(f"{self._tag} 空闲将满 {self.idle_stop_minutes} 分钟，约 30 秒后停止服务")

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
        need_mb, ram_need = await loop.run_in_executor(
            None, required_memory, self.model_file, self.model_dir
        )
        logger.info(
            f"{self._tag} 预计启动需要 {need_mb} MB 显存、{ram_need} MB 内存"
            f"（模型：{self.model_file or '自动'}）"
        )

        free_mb, free_ram, free_commit = await loop.run_in_executor(
            None, available_memory, self.gpu
        )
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
            free_mb, free_ram, _ = await loop.run_in_executor(None, available_memory, self.gpu)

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
            logger.warning(f"{self._tag} 启动失败：{result.get('message')}，1 秒后重试一次")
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
