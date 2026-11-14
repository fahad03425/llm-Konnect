"""
Dedicated Supervised Local Worker Process for Home Materialization.

Features:
- Windows-compatible subprocess execution with below-normal CPU priority.
- Strictly 1 concurrent build at a time.
- Bounded queue with job coalescing and collapsing of superseded work.
- Explicit execution timeout budget (30s) and clean stuck-process recovery.
- Contention back-off: yields/pauses while foreground Chat or Reports are streaming.
- Clean supervisor lifecycle (starts on FastAPI startup, stops on shutdown).
"""

import os
import sys
import time
import json
import uuid
import tempfile
import threading
import subprocess
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple
from dataclasses import dataclass, field

from app.core.config import settings, BACKEND_ROOT
from app.home.config import get_home_worker_timeout, get_home_worker_max_queue
from app.home.contention import foreground_tracker

# Windows below-normal priority flag
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000 if sys.platform == "win32" else 0

@dataclass
class HomeBuildJob:
    job_id: str
    source_path: str
    domain: str
    revision: str
    range_preset: str = "28d"
    granularity: str = "daily"
    status: str = "queued"  # queued | running | completed | failed | timed_out | superseded
    created_at: float = field(default_factory=time.monotonic)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    result: Optional[Dict[str, Any]] = None

    @property
    def key(self) -> str:
        return f"{self.domain}::{self.source_path.lower()}::{self.revision}::{self.range_preset}::{self.granularity}"

    @property
    def source_key(self) -> str:
        return f"{self.domain}::{self.source_path.lower()}"


class HomeWorkerSupervisor:
    """Supervises isolated subprocess materialization with strict budgets and recovery."""

    def __init__(self):
        self._lock = threading.Lock()
        self._queue: List[HomeBuildJob] = []
        self._jobs: Dict[str, HomeBuildJob] = {}
        self._active_job: Optional[HomeBuildJob] = None
        self._active_proc: Optional[subprocess.Popen] = None
        self._stop_event = threading.Event()
        self._work_available = threading.Event()
        self._supervisor_thread: Optional[threading.Thread] = None
        self._running = False

    def start(self):
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()
            self._supervisor_thread = threading.Thread(target=self._supervisor_loop, name="HomeWorkerSupervisor", daemon=True)
            self._supervisor_thread.start()
            print("[HomeWorkerSupervisor] Background worker supervisor started.")

    def stop(self):
        with self._lock:
            if not self._running:
                return
            self._running = False
            self._stop_event.set()
            self._work_available.set()
            # Kill running subprocess if any
            if self._active_proc and self._active_proc.poll() is None:
                try:
                    self._active_proc.kill()
                except Exception:
                    pass

        if self._supervisor_thread and self._supervisor_thread.is_alive():
            self._supervisor_thread.join(timeout=3.0)
        print("[HomeWorkerSupervisor] Background worker supervisor stopped.")

    def enqueue_build(
        self,
        source_path: str,
        domain: str,
        revision: str,
        range_preset: str = "28d",
        granularity: str = "daily"
    ) -> HomeBuildJob:
        """
        Enqueues a build job. Coalesces matching requests and supersedes older revisions.
        """
        with self._lock:
            # 1. Check if matching job is already active
            if self._active_job and self._active_job.source_path.lower() == source_path.lower() and \
               self._active_job.domain.lower() == domain.lower() and \
               self._active_job.revision == revision and \
               self._active_job.range_preset == range_preset and \
               self._active_job.granularity == granularity and \
               self._active_job.status == "running":
                return self._active_job

            # 2. Check if identical job is already queued
            target_key = f"{domain}::{source_path.lower()}::{revision}::{range_preset}::{granularity}"
            for job in self._queue:
                if job.key == target_key and job.status == "queued":
                    return job

            # 3. Collapse/supersede older queued work for the same source
            source_key = f"{domain}::{source_path.lower()}"
            remaining_queue: List[HomeBuildJob] = []
            for job in self._queue:
                if job.source_key == source_key and job.revision != revision:
                    job.status = "superseded"
                else:
                    remaining_queue.append(job)
            self._queue = remaining_queue

            # 4. Enforce max queue budget
            max_q = get_home_worker_max_queue()
            if len(self._queue) >= max_q:
                # Drop oldest queued item
                dropped = self._queue.pop(0)
                dropped.status = "superseded"

            # 5. Create new job
            new_job = HomeBuildJob(
                job_id=uuid.uuid4().hex[:12],
                source_path=source_path,
                domain=domain,
                revision=revision,
                range_preset=range_preset,
                granularity=granularity,
                status="queued"
            )
            self._queue.append(new_job)
            self._jobs[new_job.job_id] = new_job
            self._work_available.set()
            return new_job

    def get_job(self, job_id: str) -> Optional[HomeBuildJob]:
        with self._lock:
            return self._jobs.get(job_id)

    def get_active_or_queued_job(self, source_path: str, domain: str) -> Optional[HomeBuildJob]:
        with self._lock:
            if self._active_job and self._active_job.source_path.lower() == source_path.lower() and \
               self._active_job.domain.lower() == domain.lower() and self._active_job.status == "running":
                return self._active_job
            for job in reversed(self._queue):
                if job.source_path.lower() == source_path.lower() and job.domain.lower() == domain.lower():
                    return job
        return None

    def _supervisor_loop(self):
        """Single-threaded supervisor executing 1 isolated subprocess at a time."""
        while not self._stop_event.is_set():
            # Wait for work or wake up
            self._work_available.wait(timeout=1.0)
            if self._stop_event.is_set():
                break

            job = None
            with self._lock:
                if self._queue:
                    job = self._queue.pop(0)
                    job.status = "running"
                    job.started_at = time.monotonic()
                    self._active_job = job
                else:
                    self._work_available.clear()

            if not job:
                continue

            # Check foreground contention: yield if foreground Chat / Reports are active
            while foreground_tracker.is_busy(quiet_window_sec=0.2) and not self._stop_event.is_set():
                time.sleep(0.15)
                # Check if this job got superseded while waiting for foreground
                with self._lock:
                    if job.status == "superseded":
                        break

            if job.status == "superseded" or self._stop_event.is_set():
                with self._lock:
                    self._active_job = None
                continue

            # Execute job in dedicated subprocess
            self._execute_subprocess_job(job)

            with self._lock:
                self._active_job = None
                self._active_proc = None

    def _execute_subprocess_job(self, job: HomeBuildJob):
        timeout = get_home_worker_timeout()
        job_payload = {
            "source_path": job.source_path,
            "domain": job.domain,
            "revision": job.revision,
            "range_preset": job.range_preset,
            "granularity": job.granularity,
        }

        fd, temp_job_file = tempfile.mkstemp(suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(job_payload, f)

            cmd = [sys.executable, "-m", "app.home.runner", temp_job_file]
            creationflags = BELOW_NORMAL_PRIORITY_CLASS

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=str(BACKEND_ROOT),
                creationflags=creationflags
            )

            with self._lock:
                self._active_proc = proc

            try:
                stdout_data, stderr_data = proc.communicate(timeout=timeout)
                rc = proc.returncode

                job.finished_at = time.monotonic()
                if rc == 0:
                    job.status = "completed"
                    try:
                        job.result = json.loads(stdout_data.strip())
                    except Exception:
                        job.result = {"raw": stdout_data}
                else:
                    job.status = "failed"
                    try:
                        err_json = json.loads(stderr_data.strip())
                        job.error = err_json.get("error", stderr_data)
                    except Exception:
                        job.error = stderr_data or f"Worker exited with code {rc}"

            except subprocess.TimeoutExpired:
                # Enforce timeout budget and cleanly kill stuck subprocess
                try:
                    proc.kill()
                    proc.communicate(timeout=2.0)
                except Exception:
                    pass
                job.status = "timed_out"
                job.finished_at = time.monotonic()
                job.error = f"Build exceeded execution budget ({timeout}s)"
                print(f"[HomeWorkerSupervisor] Job {job.job_id} timed out and worker was terminated.")

        except Exception as exc:
            job.status = "failed"
            job.finished_at = time.monotonic()
            job.error = f"Worker spawn error: {str(exc)}"
        finally:
            if os.path.exists(temp_job_file):
                try:
                    os.remove(temp_job_file)
                except Exception:
                    pass


home_worker = HomeWorkerSupervisor()

