"""Per-source backup planning ("Check for changes") and per-source default backup mode.

Plans run in a background thread because walking a large source can take a
long time. The latest result for each source is stored as JSON under
<data_dir>/plans/<source_id>.json so it survives restarts and closed browsers.
"""

import fcntl
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from backend.config_store import get_data_dir
from backend.tools.plan import DEFAULT_USABLE_FRACTION, run_plan

logger = logging.getLogger(__name__)

BACKUP_MODES = ("incremental", "full")
_MODE_KEY = "source_backup_mode.{}"
_INTERVAL_KEY = "source_plan_interval_days.{}"
# A plan counts as "enough for a new tape" when the data that would go onto new
# tapes reaches this fraction of one tape's usable capacity.
TAPE_READY_FRACTION = 1.0
PLANNABLE_SOURCE_TYPES = ("local",)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def tape_fill_summary(result: Dict) -> Dict:
    """How much of a *new* tape the planned data would fill (beyond the start tape)."""
    per_tape: List[int] = list(result.get("bytes_per_tape") or [])
    if result.get("start_tape") and per_tape:
        per_tape = per_tape[1:]
    new_bytes = sum(int(b or 0) for b in per_tape)
    capacity = int(result.get("usable_bytes_per_tape") or 0)
    ratio = (new_bytes / capacity) if capacity else 0.0
    return {
        "new_tape_bytes": new_bytes,
        "new_tape_fill_ratio": round(ratio, 4),
        "fills_new_tape": ratio >= TAPE_READY_FRACTION,
        "full_new_tapes": int(new_bytes // capacity) if capacity else 0,
    }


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

    # -- automatic checks -----------------------------------------------------

    def get_plan_interval_days(self, source_id: str) -> int:
        try:
            value = int(self.db.get_setting(_INTERVAL_KEY.format(source_id)) or 0)
        except (TypeError, ValueError):
            value = 0
        except Exception:
            value = 0
        return max(0, value)

    def set_plan_interval_days(self, source_id: str, days) -> None:
        try:
            days = int(days)
        except (TypeError, ValueError):
            raise ValueError("plan_interval_days must be a whole number of days (0 = off)")
        if days < 0 or days > 365:
            raise ValueError("plan_interval_days must be between 0 (off) and 365")
        self.db.set_setting(_INTERVAL_KEY.format(source_id), days)

    def next_check_at(self, source_id: str) -> Optional[str]:
        days = self.get_plan_interval_days(source_id)
        if not days:
            return None
        plan = self.get_plan(source_id)
        last = _parse_ts((plan or {}).get("finished_at")) if plan and plan.get("status") == "completed" else None
        if last is None:
            return _now()
        return (last + timedelta(days=days)).isoformat()

    def due_sources(self, now: Optional[datetime] = None) -> List[str]:
        now = now or datetime.now(timezone.utc)
        due = []
        try:
            sources = self.db.list_sources() or []
        except Exception:
            return due
        for src in sources:
            sid = str(src.get("id") or "")
            if not sid or (src.get("source_type") or "").lower() not in PLANNABLE_SOURCE_TYPES:
                continue
            days = self.get_plan_interval_days(sid)
            if not days:
                continue
            plan = self.get_plan(sid)
            if plan and plan.get("status") == "running":
                continue
            last = _parse_ts(plan.get("finished_at")) if plan and plan.get("status") == "completed" else None
            if last is None or now - last >= timedelta(days=days):
                due.append(sid)
        return due

    def start_scheduler(self, check_every_seconds: int = 600) -> None:
        """Run due change checks in the background (one scheduler per data directory)."""
        if getattr(self, "_scheduler_thread", None):
            return
        lock_path = os.path.join(get_data_dir(), "plans", ".scheduler.lock")
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        lock_fh = open(lock_path, "w")
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_fh.close()
            logger.info("Plan scheduler already running in another process")
            return
        self._scheduler_lock = lock_fh

        def loop():
            time.sleep(60)  # let the service finish starting
            while True:
                for sid in self.due_sources():
                    try:
                        logger.info(f"Scheduled change check for source {sid}")
                        self.start_plan(sid, trigger="scheduled")
                    except Exception as e:
                        logger.warning(f"Scheduled change check for {sid} failed to start: {e}")
                time.sleep(max(60, int(check_every_seconds)))

        self._scheduler_thread = threading.Thread(target=loop, name="plan-scheduler", daemon=True)
        self._scheduler_thread.start()

    def _notify_if_ready(self, source_id: str, previous: Optional[Dict], payload: Dict) -> None:
        if not payload.get("fills_new_tape"):
            return
        if previous and previous.get("status") == "completed" and previous.get("fills_new_tape"):
            return  # already reported
        try:
            from backend.notifications.manager import notification_manager
            notification_manager.send_notification("tape_ready", {
                "source_id": source_id,
                "message": (f"Source {source_id}: {payload.get('new_tape_bytes', 0) / 1e12:.2f} TB ready to back up "
                            f"(fills {payload.get('new_tape_fill_ratio', 0) * 100:.0f}% of a new tape)"),
                "bytes_to_write": payload.get("bytes_to_write"),
                "tape_names": payload.get("tape_names"),
            })
        except Exception as e:
            logger.debug(f"tape_ready notification failed: {e}")

    # -- all sources --------------------------------------------------------

    def plannable_sources(self) -> List[Dict]:
        try:
            sources = self.db.list_sources() or []
        except Exception:
            return []
        return [s for s in sources if (s.get("source_type") or "").lower() in PLANNABLE_SOURCE_TYPES]

    def start_all(self) -> List[Dict]:
        started = []
        for src in self.plannable_sources():
            sid = str(src.get("id"))
            try:
                started.append(self.start_plan(sid))
            except Exception as e:
                started.append({"source_id": sid, "status": "failed", "error": str(e)})
        return started

    def summary(self) -> Dict:
        """Totals across all local sources from their latest checks.

        Each source uses its own tapes, so new tapes add up across sources.
        Unused registered tapes count as spares that reduce what to order."""
        rows = []
        totals = {"sources": 0, "checked": 0, "running": 0, "ready": 0,
                  "bytes_to_write": 0, "new_tapes_needed": 0}
        oldest = None
        for src in self.plannable_sources():
            sid = str(src.get("id"))
            plan = self.get_plan(sid) or {}
            status = plan.get("status") or "never"
            new_tapes = len(plan.get("new_tapes") or []) if status == "completed" else 0
            row = {
                "source_id": sid,
                "name": src.get("display_name") or sid,
                "backup_mode": self.get_backup_mode(sid),
                "status": status,
                "finished_at": plan.get("finished_at"),
                "bytes_to_write": int(plan.get("bytes_to_write") or 0) if status == "completed" else 0,
                "new_tapes_needed": new_tapes,
                "continues_on": plan.get("start_tape") if status == "completed" else None,
                "fills_new_tape": bool(plan.get("fills_new_tape")) if status == "completed" else False,
            }
            rows.append(row)
            totals["sources"] += 1
            if status == "running":
                totals["running"] += 1
            if status == "completed":
                totals["checked"] += 1
                totals["bytes_to_write"] += row["bytes_to_write"]
                totals["new_tapes_needed"] += new_tapes
                totals["ready"] += 1 if row["fills_new_tape"] else 0
                ts = _parse_ts(plan.get("finished_at"))
                if ts and (oldest is None or ts < oldest):
                    oldest = ts
        spares: List[str] = []
        stock = 0
        try:
            from backend.tools.plan import _connect_ro
            from backend.utils import tape_naming
            conn = _connect_ro(os.path.join(get_data_dir(), "lto_backup.db"))
            try:
                spares = tape_naming.unused_registered_tapes(conn)
                stock = tape_naming.get_stock(conn)
            finally:
                conn.close()
        except Exception:
            spares = []
        totals["unused_tapes_on_hand"] = len(spares)
        totals["blank_tapes_in_stock"] = stock
        totals["tapes_to_order"] = max(0, totals["new_tapes_needed"] - len(spares) - stock)
        totals["oldest_check"] = oldest.isoformat() if oldest else None
        return {"totals": totals, "sources": rows, "unused_tapes": spares}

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
        if data.get("status") == "completed":
            self._refresh_tape_names(data)
        return data

    def _refresh_tape_names(self, data: Dict) -> None:
        """Names are only a preview: recompute the next free ones at read time so
        they reflect tapes registered or claimed by other jobs since the check."""
        new_count = len(data.get("new_tapes") or [])
        if not new_count:
            return
        try:
            from backend.tools.plan import _connect_ro
            from backend.utils import tape_naming
            conn = _connect_ro(os.path.join(get_data_dir(), "lto_backup.db"))
            try:
                names = tape_naming.allocate(conn, new_count)
                spares = set(tape_naming.unused_registered_tapes(conn))
            finally:
                conn.close()
        except Exception:
            return
        data["new_tapes"] = names
        data["spare_tapes"] = [n for n in names if n in spares]
        data["tape_names"] = ([data["start_tape"]] if data.get("start_tape") else []) + names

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
            if not tape or tape.get("status") in ("full", "error", "offline", "lost"):
                continue
            capacity = int((tape.get("capacity_bytes") or 0) * DEFAULT_USABLE_FRACTION)
            if capacity - int(tape.get("used_bytes") or 0) > 1_000_000_000:
                return barcode
        return None

    def start_plan(self, source_id: str, exact: bool = False, start_tape: Optional[str] = None,
                   mode: Optional[str] = None, trigger: str = "manual") -> Dict:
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

        previous = self.get_plan(source_id)
        previous_result = None
        if previous and previous.get("status") == "completed":
            previous_result = {k: previous.get(k) for k in
                               ("status", "finished_at", "fills_new_tape", "bytes_to_write")}
        elif previous and previous.get("previous_result"):
            previous_result = previous.get("previous_result")

        with self._lock:
            if source_id in self._running:
                return dict(self._running[source_id])
            state = {
                "previous_result": previous_result,
                "source_id": source_id,
                "status": "running",
                "mode": mode,
                "exact": bool(exact),
                "start_tape": start_tape,
                "started_at": _now(),
                "files_scanned": 0,
                "trigger": trigger,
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
        previous = base.get("previous_result")
        try:
            result = run_plan(source_path, mode=mode, exact=exact, start_tape=start_tape, progress=progress)
            payload = {**base, **result, **tape_fill_summary(result), "status": "completed",
                       "finished_at": _now(), "duration_seconds": round(time.monotonic() - started, 1),
                       "files_scanned": result.get("files_total", 0)}
            self._notify_if_ready(source_id, previous, payload)
        except Exception as e:
            logger.exception(f"Plan for source {source_id} failed")
            payload = {**base, "status": "failed", "error": str(e), "finished_at": _now(),
                       "duration_seconds": round(time.monotonic() - started, 1)}
        try:
            self._write(source_id, payload)
        finally:
            with self._lock:
                self._running.pop(source_id, None)
