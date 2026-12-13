"""轻量 TTS 任务登记。

不做持久化，只保留最近一段时间的任务状态，用于：
- 调试时知道当前是否在合成、失败原因是什么
- 避免同一个请求在日志里完全不可追踪
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field


@dataclass
class TtsJob:
    job_id: str
    backend: str
    preview: str
    seq: int = 0
    status: str = "queued"
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    finished_at: float = 0.0
    error: str = ""

    def snapshot(self) -> dict:
        return {
            "id": self.job_id,
            "backend": self.backend,
            "preview": self.preview,
            "seq": self.seq,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }


class TtsJobRegistry:
    """最多保留 max_jobs 条，超过 ttl 的旧任务自动清理。"""

    def __init__(self, max_jobs: int = 50, ttl_seconds: float = 300.0) -> None:
        self.max_jobs = max(1, int(max_jobs))
        self.ttl_seconds = max(10.0, float(ttl_seconds))
        self._jobs: dict[str, TtsJob] = {}
        self._seq = 0

    def _prune(self) -> None:
        now = time.time()
        for job_id, job in list(self._jobs.items()):
            if job.finished_at and now - job.finished_at > self.ttl_seconds:
                self._jobs.pop(job_id, None)
        while len(self._jobs) > self.max_jobs:
            oldest = min(
                self._jobs.values(),
                key=lambda job: (job.created_at, job.seq),
            )
            self._jobs.pop(oldest.job_id, None)

    def start(self, backend: str, text: str) -> TtsJob:
        self._seq += 1
        job = TtsJob(
            job_id=uuid.uuid4().hex[:12],
            backend=backend,
            preview=(
                (text or "")
                .replace("\r\n", "\n")
                .replace("\r", "\n")
                .replace("\n", " ")
                .strip()[:40]
            ),
            seq=self._seq,
        )
        self._jobs[job.job_id] = job
        # 写入后再清理，避免瞬时出现 max_jobs + 1 条。
        self._prune()
        return job

    def running(self, job: TtsJob) -> None:
        job.status = "running"
        job.started_at = time.time()

    def done(self, job: TtsJob) -> None:
        job.status = "done"
        job.finished_at = time.time()

    def failed(self, job: TtsJob, reason: str = "") -> None:
        job.status = "failed"
        job.finished_at = time.time()
        job.error = (reason or "")[:200]

    def get(self, job_id: str) -> TtsJob | None:
        return self._jobs.get(job_id)

    def recent(self, limit: int = 10) -> list[dict]:
        self._prune()
        jobs = sorted(
            self._jobs.values(),
            key=lambda job: (job.created_at, job.seq),
            reverse=True,
        )
        return [job.snapshot() for job in jobs[: max(1, int(limit))]]
