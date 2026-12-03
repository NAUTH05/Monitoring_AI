"""Multi-camera stream manager.

Discovers enabled cameras from MonitoringAI (``GET /api/ai/runtime-config``) and
keeps one :class:`~app.core.camera_worker.CameraWorker` per camera, reconciling
on a poll:

    camera added            -> start a worker
    camera removed/disabled -> stop its worker
    source/task changed     -> restart that worker
    ROI changed             -> live update (no restart)

Only the changed camera is touched; the whole AI service is never restarted for
a single camera change. Models / storage / DB writer are shared across workers.

Set ``AI_RUNTIME_CONFIG=false`` to fall back to the legacy single-camera mode
(one synthetic config built from the environment) — useful for offline tests.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from ..integrations import monitoring_api
from ..integrations.aicam_db import AicamEventWriter
from ..integrations.roi_config import MutableRoiProvider, RoiConfigProvider
from ..integrations.storage import create_storage
from ..services.status_server import StatusServer
from .camera_config import CameraRuntimeConfig, from_legacy_env, parse_runtime_config
from .camera_worker import CameraWorker
from .model_registry import ModelRegistry


class StreamManager:
    def __init__(self, settings, logger: logging.Logger) -> None:
        self.settings = settings
        self.logger = logger
        self.registry = ModelRegistry(settings, logger)
        self.storage = None
        self.db: Optional[AicamEventWriter] = None
        self.workers: Dict[str, CameraWorker] = {}
        self._status_server: Optional[StatusServer] = None
        self._stop = threading.Event()
        self._start_time = time.time()
        self._last_log = time.time()
        self._last_config_error: Optional[str] = None
        self._last_config_fetch = None
        self._processed_before = 0
        self._events_before = 0
        self._config_executor = None
        self._config_future = None
        self._next_config_poll = 0.0
        self._last_valid_configs = None
        self._scheduler_cursor = 0

    @property
    def mode(self) -> str:
        return "runtime-config" if self.settings.runtime_config_enabled else "legacy-env"

    # ── setup ─────────────────────────────────────────────────────────────
    def setup(self) -> None:
        self.registry.load([])
        self.logger.info("Model selection: %s", self.registry.describe())

        self.storage = create_storage(self.settings, self.logger)
        self.logger.info("Storage: %s", self.storage.describe())

        self.db = AicamEventWriter(
            self.settings.aicam_database_url, self.logger, self.settings.db_enabled
        )
        if self.db.connect():
            self.db.ensure_schema()

        if monitoring_api.is_enabled(self.settings):
            self.logger.info("MonitoringAI bridge ENABLED (events + runtime config)")
        else:
            self.logger.info("MonitoringAI bridge disabled (optional)")

    def _start_status_server(self) -> None:
        if not self.settings.status_enabled:
            return
        self._status_server = StatusServer(
            self.settings.status_host,
            self.settings.status_port,
            self._status,
            self._jpeg,
            self.logger,
        )
        try:
            self._status_server.start()
        except OSError as exc:
            self.logger.warning("Status server could not start: %s", exc)

    # ── main loop ─────────────────────────────────────────────────────────
    def run(self) -> None:
        self.setup()
        self._start_status_server()
        self.logger.info(
            "StreamManager running | mode=%s poll=%.1fs fps_per_camera=%.1f",
            self.mode, self.settings.runtime_config_poll_seconds,
            self.settings.processing_fps,
        )
        try:
            while not self._stop.is_set():
                configs = self._poll_configs()
                if configs is not None:
                    self._reconcile(configs)
                self._process_due()
                self._maybe_log()
                # Wake at the next camera deadline; a fixed 20ms sleep adds
                # avoidable cadence drift after every inference pass.
                remaining = [w._last_process_at + 1/max(.1, w.processing_fps) - time.monotonic()
                             for w in self.workers.values() if not getattr(w, "_stopped", False)]
                self._stop.wait(min(.02, max(.001, min(remaining))) if remaining else .02)
        except KeyboardInterrupt:
            self.logger.info("Interrupted by user; shutting down")
        finally:
            self.stop()

    def _process_due(self) -> None:
        # One inference at a time, rotating the first-served camera on each pass.
        workers = list(self.workers.values())
        if not workers:
            return
        start = self._scheduler_cursor % len(workers)
        self._scheduler_cursor += 1
        for worker in workers[start:] + workers[:start]:
            now = time.monotonic()
            fps = getattr(worker, "processing_fps", self.settings.processing_fps)
            if worker.due(now, 1.0 / max(0.1, min(30.0, fps))):
                worker.tick(now)

    def _poll_configs(self):
        if self._config_future is not None:
            if not self._config_future.done():
                return None
            future, self._config_future = self._config_future, None
            try:
                return future.result()
            except Exception as exc:
                self._last_config_error = f"runtime-config: {exc}"
                return None
        now = time.monotonic()
        if now < self._next_config_poll:
            return None
        self._next_config_poll = now + max(0.1, self.settings.runtime_config_poll_seconds)
        if not self.settings.runtime_config_enabled:
            return self._fetch_configs()
        if self._config_executor is None:
            self._config_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="runtime-config")
        self._config_future = self._config_executor.submit(self._fetch_configs, True)
        return None

    def _fetch_configs(self, scheduled=False) -> Optional[List[CameraRuntimeConfig]]:
        if not self.settings.runtime_config_enabled:
            return [from_legacy_env(self.settings)]

        now = time.monotonic()
        if not scheduled and self._last_config_fetch is not None and now - self._last_config_fetch < max(0.1, self.settings.runtime_config_poll_seconds):
            return None
        self._last_config_fetch = now
        payload = monitoring_api.fetch_runtime_config(self.settings, self.logger)
        items = payload.get("data", payload.get("cameras")) if isinstance(payload, dict) else payload
        if not isinstance(items, list) or any(not isinstance(c, dict) or not (c.get("cameraId") or c.get("camera_id")) for c in items):
            # Keep the current workers on a transient backend error.
            self._last_config_error = "runtime-config unavailable"
            return None
        self._last_config_error = None
        self._last_valid_configs = parse_runtime_config(payload)
        return self._last_valid_configs

    # ── reconcile ─────────────────────────────────────────────────────────
    def _reconcile(self, configs: List[CameraRuntimeConfig]) -> None:
        desired = {c.camera_id: c for c in configs if c.enabled and c.has_enabled_task}

        for camera_id in list(self.workers):
            if camera_id not in desired:
                self.logger.info("Camera %s removed/disabled -> stopping worker", camera_id)
                if self.workers[camera_id].stop() is not False:
                    self.workers.pop(camera_id)

        for camera_id, cfg in desired.items():
            worker = self.workers.get(camera_id)
            if worker is None:
                self._start_worker(cfg)
            elif getattr(worker, "_stopped", False) or worker.identity != cfg.identity():
                self.logger.info("Camera %s source/task changed -> restarting worker", camera_id)
                if worker.stop() is not False:
                    self.workers.pop(camera_id)
                    self._start_worker(cfg)
            else:
                # Same source/task: apply the ROI live (no restart).
                if worker.runtime != cfg:
                    try:
                        worker.update_runtime(cfg)
                    except Exception as exc:
                        self._last_config_error = f"camera {cfg.name}: invalid config: {exc}"
                        self.logger.warning("Camera %s config rejected: %s", cfg.name, exc)

    def _start_worker(self, cfg: CameraRuntimeConfig) -> None:
        try:
            self.registry.ensure_tasks([cfg.task_name])
            worker = CameraWorker(
                self.settings, cfg, self.registry, self.storage, self.db,
                self.logger, roi_provider=self._make_roi_provider(cfg),
            )
            worker.start()
            self.workers[cfg.camera_id] = worker
        except Exception as exc:
            self._last_config_error = f"worker {cfg.name}: {exc}"
            self.logger.error("Failed to start worker for camera %s: %s", cfg.name, exc)

    def _make_roi_provider(self, cfg: CameraRuntimeConfig):
        if self.settings.runtime_config_enabled:
            # ROI arrives inside the runtime-config payload.
            return MutableRoiProvider()
        provider = RoiConfigProvider(self.settings, self.logger)
        provider.start()
        return provider

    # ── diagnostics ───────────────────────────────────────────────────────
    def _maybe_log(self) -> None:
        now = time.time()
        if now - self._last_log < 5.0:
            return
        dt = now - self._last_log
        self._last_log = now
        total_processed = sum(w.processed_frames for w in self.workers.values())
        total_events = sum(w.events_written for w in self.workers.values())
        proc_fps = (total_processed - self._processed_before) / dt
        self._processed_before = total_processed
        self._events_before = total_events
        self.logger.info(
            "alive | mode=%s cameras=%d measure=%.1ffps events=%d",
            self.mode, len(self.workers), proc_fps, total_events,
        )

    def _status(self) -> dict:
        return {
            "ok": True,
            "mode": self.mode,
            "uptime_seconds": round(time.time() - self._start_time, 1),
            "camera_count": len(self.workers),
            "processing_fps_target": self.settings.processing_fps,
            "storage": self.storage.describe() if self.storage else None,
            "models": self.registry.describe(),
            "last_config_error": self._last_config_error,
            "cameras": [w.status() for w in self.workers.values()],
        }

    def _jpeg(self, camera_id: Optional[str] = None):
        if camera_id and camera_id in self.workers:
            return self.workers[camera_id].latest_jpeg()
        for worker in self.workers.values():
            jpeg = worker.latest_jpeg()
            if jpeg:
                return jpeg
        return None

    # ── shutdown ──────────────────────────────────────────────────────────
    def stop(self) -> None:
        self._stop.set()
        if self._config_executor is not None:
            self._config_executor.shutdown(wait=False, cancel_futures=True)
        for worker in list(self.workers.values()):
            try:
                worker.stop()
            except Exception as exc:
                self.logger.warning("Error stopping worker: %s", exc)
        self.workers.clear()
        if self._status_server is not None:
            self._status_server.stop()
        if self.db is not None:
            self.db.close()
        self.registry.unload()
        self.logger.info("StreamManager stopped")
