"""Per-source backup planning ("Check for changes") and per-source default backup mode.

Plans run in a background thread because walking a large source can take a
long time. The latest result for each source is stored as JSON under
<data_dir>/plans/<source_id>.json so it survives restarts and closed browsers.
"""

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Dict, Optional

from backend.config_store import get_data_dir
from backend.tools.plan import DEFAULT_USABLE_FRACTION, run_plan

logger = logging.getLogger(__name__)

BACKUP_MODES = ("incremental", "full")
_MODE_KEY = "source_backup_mode.{}"
PLANNABLE_SOURCE_TYPES = ("local",)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PlanService:
    def __init__(self, db, source_manager=None):
        self.db = db
        self.source_manager = source_manager
        self._lock = threading.Lock()
        self._running: Dict[str, Dict] = {}

    # -- default backup mode ------------------------------------------------

    def get_backup_mode(self, source_id: str) -> str:
        value = None
        try:
            value = self.db.get_setting(_MODE_KEY.format(source_id))
        except Exception:
            pass
        return value if value in BACKUP_MODES else "incremental"

    def set_backup_mode(self, source_id: str, mode: str) -> None:
        if mode not in BACKUP_MODES:
            raise ValueError(f"backup_mode must be one of {', '.join(BACKUP_MODES)}")
        self.db.set_setting(_MODE_KEY.format(source_id), mode)

    # -- plans ----------------------------------------------------------------

    def _plan_path(self, source_id: str) -> str:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in source_id)
        return os.path.join(get_data_dir(), "plans", f"{safe}.json")

    def _write(self, source_id: str, payload: Dict) -> None:
        path = self._plan_path(source_id)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp, path)

    def get_plan(self, source_id: str) -> Optional[Dict]:
        with self._lock:
            running = self._running.get(source_id)
            if running:
                return dict(running)
        path = self._plan_path(source_id)
        if not os.path.exists(path):
            return None
        try:
            with open(path) as fh:
                data = json.load(fh)
        except Exception:
            return None
        if data.get("status") == "running":
            # A plan that was running when the service stopped never finished.
            data["status"] = "interrupted"
        return data

    def suggest_start_tape(self, source_id: str) -> Optional[str]:
        """Last tape written by a completed backup of this source, if it still has room."""
        try:
            conn = self.db._get_conn()
            row = conn.execute(
                "SELECT tapes FROM jobs WHERE source_id = ? AND job_type IN ('backup', 'archive') "
                "AND status IN ('completed', 'completed_with_errors', 'warning') "
                "ORDER BY id DESC LIMIT 1",
                (source_id,),
            ).fetchone()
        except Exception:
            return None
        if not row:
            return None
        try:
            tapes = json.loads(row["tapes"]) if isinstance(row["tapes"], str) else (row["tapes"] or [])
        except Exception:
            return None
        for barcode in reversed(tapes):
            tape = self.db.get_tape(barcode) if hasattr(self.db, "get_tape") else None
            if not tape or tape.get("status") in ("full", "error", "offline"):
                continue
            capacity = int((tape.get("capacity_bytes") or 0) * DEFAULT_USABLE_FRACTION)
            if capacity - int(tape.get("used_bytes") or 0) > 1_000_000_000:
                return barcode
        return None

    def start_plan(self, source_id: str, exact: bool = False, start_tape: Optional[str] = None,
                   mode: Optional[str] = None) -> Dict:
        source = None
        if self.source_manager is not None:
            source = self.source_manager.get_source(source_id, include_password=False)
        if source is None:
            source = self.db.get_source(source_id)
        if not source:
            raise LookupError(f"Source '{source_id}' not found")
        source_type = (source.get("source_type") or "").lower()
        if source_type not in PLANNABLE_SOURCE_TYPES:
            raise ValueError(f"Planning is only supported for local sources (this one is '{source_type}')")
        source_path = source.get("source_path") or ""
        mode = mode or self.get_backup_mode(source_id)
        if mode not in BACKUP_MODES:
            raise ValueError(f"mode must be one of {', '.join(BACKUP_MODES)}")
        if start_tape is None:
            start_tape = self.suggest_start_tape(source_id)

        with self._lock:
            if source_id in self._running:
                return dict(self._running[source_id])
            state = {
                "source_id": source_id,
                "status": "running",
                "mode": mode,
                "exact": bool(exact),
                "start_tape": start_tape,
                "started_at": _now(),
                "files_scanned": 0,
            }
            self._running[source_id] = state
        self._write(source_id, state)

        thread = threading.Thread(
            target=self._run, args=(source_id, source_path, mode, exact, start_tape),
            name=f"plan-{source_id}", daemon=True,
        )
        thread.start()
        return dict(state)

    def _run(self, source_id: str, source_path: str, mode: str, exact: bool,
             start_tape: Optional[str]) -> None:
        last_write = [0.0]

        def progress(n: int) -> None:
            with self._lock:
                if source_id in self._running:
                    self._running[source_id]["files_scanned"] = n
            if time.monotonic() - last_write[0] > 10:
                last_write[0] = time.monotonic()
                with self._lock:
                    snapshot = dict(self._running.get(source_id) or {})
                if snapshot:
                    try:
                        self._write(source_id, snapshot)
                    except Exception:
                        pass

        started = time.monotonic()
        with self._lock:
            base = dict(self._running.get(source_id) or {})
        try:
            result = run_plan(source_path, mode=mode, exact=exact, start_tape=start_tape, progress=progress)
            payload = {**base, **result, "status": "completed", "finished_at": _now(),
                       "duration_seconds": round(time.monotonic() - started, 1),
                       "files_scanned": result.get("files_total", 0)}
        except Exception as e:
            logger.exception(f"Plan for source {source_id} failed")
            payload = {**base, "status": "failed", "error": str(e), "finished_at": _now(),
                       "duration_seconds": round(time.monotonic() - started, 1)}
        try:
            self._write(source_id, payload)
        finally:
            with self._lock:
                self._running.pop(source_id, None)
