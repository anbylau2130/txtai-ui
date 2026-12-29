"""后台任务：入库 / 重建在单个 worker 线程中串行执行（索引写入不能并发），界面轮询进度。"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .util import uid


class Cancelled(Exception):
    """任务被用户取消。"""


@dataclass
class Job:
    id: str
    kind: str  # upload | note | scan | rebuild | delete
    title: str
    status: str = "queued"  # queued | running | done | error | cancelled
    total: int = 0  # 文件数（或条目数）
    done: int = 0
    failed: int = 0
    chunks_total: int = 0  # 需要编码的片段数（估算或精确）
    chunks_done: int = 0
    reused: int = 0  # 复用已有向量的片段数
    message: str = ""
    log: deque = field(default_factory=lambda: deque(maxlen=400))
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    error: str | None = None
    result: dict = field(default_factory=dict)
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _marks: deque = field(default_factory=lambda: deque(maxlen=200), repr=False)

    # ---- 任务函数调用 ----
    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    def info(self, msg: str) -> None:
        self.log.append(f"{time.strftime('%H:%M:%S')} {msg}")
        self.message = msg

    def progress(self, files: int = 0, chunks: int = 0, reused: int = 0) -> None:
        if files:
            self.done += files
        if chunks:
            self.chunks_done += chunks
            self._marks.append((time.time(), self.chunks_done))
        if reused:
            self.reused += reused

    # ---- 派生指标 ----
    @property
    def elapsed(self) -> float:
        if not self.started:
            return 0.0
        return (self.finished or time.time()) - self.started

    @property
    def rate(self) -> float:
        """最近 60 秒内每秒编码的片段数。"""
        if len(self._marks) < 2:
            return 0.0
        t0 = time.time() - 60
        old = next((m for m in self._marks if m[0] >= t0), self._marks[0])
        last = self._marks[-1]
        dt = last[0] - old[0]
        return (last[1] - old[1]) / dt if dt > 0 else 0.0

    @property
    def eta(self) -> float | None:
        if self.status != "running" or not self.chunks_total or self.chunks_done >= self.chunks_total:
            return None
        r = self.rate
        return (self.chunks_total - self.chunks_done) / r if r > 0 else None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title, "status": self.status,
            "total": self.total, "done": self.done, "failed": self.failed,
            "chunks_total": self.chunks_total, "chunks_done": self.chunks_done, "reused": self.reused,
            "message": self.message, "log": list(self.log), "created": self.created,
            "started": self.started, "finished": self.finished, "elapsed": round(self.elapsed, 1),
            "eta": round(self.eta, 1) if self.eta else None, "rate": round(self.rate, 2),
            "error": self.error, "result": self.result,
        }


class JobManager:
    def __init__(self, keep: int = 40):
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._queue: deque[tuple[Job, Callable[[Job], Any]]] = deque()
        self._active: Job | None = None
        self._wake = threading.Event()
        self._keep = keep
        self._thread: threading.Thread | None = None

    def submit(self, kind: str, title: str, fn: Callable[[Job], Any]) -> Job:
        job = Job(id=uid(10), kind=kind, title=title)
        with self._lock:
            self._jobs[job.id] = job
            self._queue.append((job, fn))
            if len(self._jobs) > self._keep * 2:
                finished = [j for j in self._jobs.values() if j.status in ("done", "error", "cancelled")]
                for j in sorted(finished, key=lambda x: x.created)[: len(finished) - self._keep]:
                    self._jobs.pop(j.id, None)
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._worker, name="kb-jobs", daemon=True)
                self._thread.start()
        self._wake.set()
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[dict]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.created, reverse=True)
        return [j.to_dict() for j in jobs[: self._keep]]

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status not in ("queued", "running"):
                return False
            if job.status == "queued":
                self._queue = deque((j, f) for j, f in self._queue if j is not job)
                job.status, job.finished, job.message = "cancelled", time.time(), "已取消"
            else:
                job._cancel.set()
                job.message = "正在取消…"
            return True

    @property
    def active_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status in ("queued", "running"))

    def _worker(self) -> None:
        while True:
            with self._lock:
                item = self._queue.popleft() if self._queue else None
                self._active = item[0] if item else None
                if item is None:
                    self._wake.clear()
            if item is None:
                self._wake.wait(timeout=3600)
                continue
            job, fn = item
            job.status, job.started = "running", time.time()
            try:
                job.result = fn(job) or {}
            except Cancelled:
                job.status, job.finished, job.message = "cancelled", time.time(), "已取消"
            except Exception as e:  # noqa: BLE001
                job.status, job.finished, job.error = "error", time.time(), str(e) or e.__class__.__name__
                job.info(f"❌ 失败: {job.error}")
            else:
                if job.status == "running":
                    job.status, job.finished = "done", time.time()
                    job.info("✅ 完成")
            with self._lock:
                self._active = None
