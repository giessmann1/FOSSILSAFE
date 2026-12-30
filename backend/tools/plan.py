"""Plan a backup before running it: how much data, how many tapes, which tape names.

Run inside the FossilSafe container:

    fossilsafe-plan /source/Media/Books
    fossilsafe-plan /source --exact --start-tape FS0001L5

Modes
-----
fast (default)
    Compares path, size and mtime with the last snapshot of the same source.
    Reads no file contents, so it is quick even for many terabytes. Files that
    changed without a size or mtime change are not detected.
--exact
    Uses SHA-256 exactly like an incremental backup job (with the persistent
    checksum cache, so files hashed once are not hashed again). The cache it
    fills is reused by the next backup, which makes that scan fast.

The database is opened read-only; nothing in FossilSafe is changed except the
checksum cache in --exact mode.
"""

import argparse
import json
import os
import re
import sqlite3
import sys
from typing import Dict, List, Optional

from backend.backup_engine import compute_backup_set_id, compute_incremental_plan
from backend.config_store import get_data_dir
from backend.utils import copy_health
from backend.utils.checksum_cache import ChecksumCache
from backend.utils.validation import infer_lto_generation

# Usable LTFS capacity is a little below the native capacity (index partition,
# catalog reserve). Default: 95 % of native.
DEFAULT_USABLE_FRACTION = 0.95


def _connect_ro(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:,.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1000.0
    return f"{n:.1f} TB"


def load_last_manifest(conn: sqlite3.Connection, backup_set_id: str) -> Optional[Dict]:
    row = conn.execute(
        "SELECT manifest_path FROM backup_snapshots WHERE backup_set_id = ? "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (backup_set_id,),
    ).fetchone()
    if not row or not row["manifest_path"] or not os.path.exists(row["manifest_path"]):
        return None
    with open(row["manifest_path"]) as fh:
        return json.load(fh)


def walk_source(source: str, exact: bool, progress=None) -> List[Dict]:
    files: List[Dict] = []
    cache = ChecksumCache(os.path.join(get_data_dir(), "checksum_cache.db")).__enter__() if exact else None
    hasher = None
    if exact:
        import hashlib

        def hasher(path: str) -> str:
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
                    h.update(chunk)
            return h.hexdigest()
    try:
        for root, _dirs, names in os.walk(source):
            for name in names:
                full = os.path.join(root, name)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                entry = {
                    "path": os.path.relpath(full, source).replace("\\", "/"),
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                }
                if cache is not None:
                    entry["checksum"], _hit = cache.get_or_compute(full, st, hasher)
                files.append(entry)
                if progress is not None:
                    progress(len(files))
    finally:
        if cache is not None:
            print(f"  checksum cache: {cache.hits:,} reused, {cache.misses:,} hashed "
                  f"({_human(cache.hashed_bytes)} read)", file=sys.stderr)
            cache.__exit__(None, None, None)
    return files


def fast_plan(files: List[Dict], manifest: Optional[Dict],
              usable: Optional[Dict[str, set]] = None) -> Dict:
    """Compare by size + mtime. ``usable`` (relative path -> sizes of usable tape
    copies) marks unchanged files without a usable copy as MISSING_ON_TAPE."""
    previous = {}
    for e in (manifest or {}).get("files", []) or []:
        if e.get("path"):
            previous[e["path"]] = e
    to_backup, skipped = [], []
    for e in files:
        prev = previous.get(e["path"])
        if prev is None:
            to_backup.append({**e, "reason": "NEW"})
            continue
        same_size = int(prev.get("size") or 0) == int(e["size"])
        prev_mtime = prev.get("mtime")
        same_mtime = prev_mtime is None or abs(float(prev_mtime) - float(e["mtime"])) < 0.01
        if same_size and same_mtime:
            if usable is not None and int(e["size"]) not in usable.get(e["path"], set()):
                to_backup.append({**e, "reason": "MISSING_ON_TAPE"})
            else:
                skipped.append({**e, "reason": "SKIPPED_UNCHANGED"})
        else:
            to_backup.append({**e, "reason": "CHANGED"})
    return {"to_backup": to_backup, "skipped": skipped}


def pack_tapes(sizes: List[int], first_capacity: Optional[int], capacity: int) -> Dict:
    """Simulate the engine: fill tapes in order; a file that does not fit moves to the next tape."""
    tapes: List[int] = []
    remaining = first_capacity if first_capacity is not None else capacity
    used = 0
    too_large = 0
    for size in sizes:
        if size > capacity:
            too_large += 1
            continue
        if size > remaining - used:
            tapes.append(used)
            remaining, used = capacity, 0
        used += size
    if used or not tapes:
        tapes.append(used)
    return {"tape_bytes": tapes, "too_large": too_large}


def next_free_names(conn: sqlite3.Connection, prefix: Optional[str] = None, suffix: Optional[str] = None,
                    count: int = 1, digits: Optional[int] = None) -> List[str]:
    """Next free tape names in the configured naming scheme (Settings -> Tape Naming).

    Explicit prefix/suffix/digits override the stored scheme (used by the CLI)."""
    from backend.utils import tape_naming
    cfg = tape_naming.load(conn)
    if prefix is not None:
        cfg["prefix"] = prefix
    if suffix is not None:
        cfg["suffix"] = suffix
    if digits is not None:
        cfg["digits"] = digits
    return tape_naming.next_free_names(conn, count, tape_naming.validate(cfg))


def run_plan(source: str, mode: str = "incremental", exact: bool = False,
             start_tape: Optional[str] = None, generation: Optional[str] = None, prefix: Optional[str] = None,
             usable: float = DEFAULT_USABLE_FRACTION, progress=None) -> Dict:
    """Compute a backup plan for ``source`` and return a result dict.

    ``progress`` is an optional callable receiving the number of files scanned.
    Raises ValueError for invalid input.
    """
    source = source.rstrip("/") or "/"
    if not os.path.isdir(source):
        raise ValueError(f"Source path not found: {source}")

    db_path = os.path.join(get_data_dir(), "lto_backup.db")
    conn = _connect_ro(db_path)
    try:
        backup_set_id = compute_backup_set_id([source])
        manifest = load_last_manifest(conn, backup_set_id) if mode == "incremental" else None

        files = walk_source(source, exact=exact, progress=progress)

        no_copies_left = False
        if manifest is not None and not copy_health.usable_paths(conn, source):
            # Every tape with this source's files was deleted: the old snapshot
            # describes nothing that still exists, so this is a first backup.
            manifest = None
            no_copies_left = True

        if mode == "full" or manifest is None:
            plan = {"to_backup": files, "skipped": []}
            if mode != "incremental":
                basis = "full"
            elif no_copies_left:
                basis = "full (no copies of this source on any tape)"
            else:
                basis = "full (no previous snapshot)"
        elif exact:
            last = {e.get("path"): e.get("checksum") for e in manifest.get("files", []) if e.get("path")}
            catalog = copy_health.usable_checksum_catalog(conn)
            bad = copy_health.unusable_tapes(conn)
            available = [r["barcode"] for r in conn.execute("SELECT barcode FROM tapes") if r["barcode"] not in bad]
            plan = compute_incremental_plan(files, last, catalog, available, require_usable_copy=True)
            basis = f"incremental vs snapshot of job {manifest.get('job_id')} (SHA-256)"
        else:
            plan = fast_plan(files, manifest, copy_health.usable_paths(conn, source))
            basis = f"incremental vs snapshot of job {manifest.get('job_id')} (size + mtime)"

        from backend.utils import tape_naming
        naming = tape_naming.load(conn)
        if prefix is not None:
            naming["prefix"] = prefix
        generation = (generation or naming["generation"]).upper()
        native = infer_lto_generation(f"X{generation}")[1]
        capacity = int(native * usable)
        first_capacity = None
        if start_tape:
            row = conn.execute("SELECT capacity_bytes, used_bytes FROM tapes WHERE barcode = ?",
                               (start_tape,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown tape {start_tape}")
            cap = int((row["capacity_bytes"] or native) * usable)
            first_capacity = max(0, cap - int(row["used_bytes"] or 0))

        from backend.utils import file_parts
        max_part = min(file_parts.max_part_bytes(native), capacity)
        from backend.utils.tape_packing import order_for_tapes
        to_write = order_for_tapes(file_parts.split_entries([dict(e) for e in plan["to_backup"]], max_part),
                                   first_capacity, capacity)
        split_count = sum(1 for e in plan["to_backup"] if int(e.get("size") or 0) > max_part)
        sizes = [int(e.get("size") or 0) for e in to_write]
        packed = pack_tapes(sizes, first_capacity, capacity)
        n_tapes = len(packed["tape_bytes"]) if sum(sizes) else 0
        uses_start = bool(start_tape and n_tapes and (first_capacity or 0) > 0)
        if start_tape and n_tapes and not uses_start:
            # Start tape has no room left: the first packed "tape" is empty; drop it.
            if packed["tape_bytes"] and packed["tape_bytes"][0] == 0:
                packed["tape_bytes"] = packed["tape_bytes"][1:]
                n_tapes = len(packed["tape_bytes"])
        new_needed = n_tapes - (1 if uses_start else 0)
        names = ([start_tape] if uses_start else []) + \
            tape_naming.allocate(conn, max(0, new_needed), tape_naming.validate(naming))

        return {
            "source": source,
            "mode": mode,
            "basis": basis,
            "files_total": len(files),
            "bytes_total": sum(int(e["size"]) for e in files),
            "files_to_write": len(plan["to_backup"]),
            "bytes_to_write": sum(sizes),
            "files_unchanged": len(plan["skipped"]),
            "files_missing_on_tape": sum(1 for e in plan["to_backup"] if e.get("reason") in ("MISSING_ON_TAPE", "MISSING")),
            "tapes_needed": n_tapes,
            "tape_names": names,
            "new_tapes": names[1:] if uses_start else names,
            "start_tape": start_tape if uses_start else None,
            "bytes_per_tape": packed["tape_bytes"] if n_tapes else [],
            "tapes_worth": round(sum(sizes) / capacity, 2) if capacity else 0,
            "files_too_large_for_a_tape": packed["too_large"],
            "files_split_into_parts": split_count,
            "usable_bytes_per_tape": capacity,
        }
    finally:
        conn.close()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="fossilsafe-plan", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="Source path exactly as configured in FossilSafe, e.g. /source/Media/Books")
    ap.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    ap.add_argument("--exact", action="store_true", help="use SHA-256 like a real job (fills the checksum cache)")
    ap.add_argument("--start-tape", help="first tape to append to (uses its remaining space)")
    ap.add_argument("--generation", default=None, help="LTO generation of new tapes, e.g. L5 (default: Settings -> Tape Naming)")
    ap.add_argument("--prefix", default=None, help="tape name prefix for suggestions (default: Settings -> Tape Naming)")
    ap.add_argument("--usable", type=float, default=DEFAULT_USABLE_FRACTION,
                    help="usable fraction of native capacity (default 0.95)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    def progress(n: int) -> None:
        if n % 5000 == 0:
            print(f"  scanned {n:,} files...", file=sys.stderr)

    print(f"Scanning {args.source} ({'exact' if args.exact else 'fast'} mode)...", file=sys.stderr)
    try:
        result = run_plan(args.source, args.mode, args.exact, args.start_tape,
                          args.generation, args.prefix, args.usable, progress)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    print()
    print(f"Source:            {result['source']}")
    print(f"Basis:             {result['basis']}")
    print(f"Files in source:   {result['files_total']:,} ({_human(result['bytes_total'])})")
    print(f"Unchanged:         {result['files_unchanged']:,}")
    print(f"To write:          {result['files_to_write']:,} files, {_human(result['bytes_to_write'])}")
    print(f"Usable per tape:   {_human(result['usable_bytes_per_tape'])}")
    if result["tapes_needed"] == 0:
        print("Tapes needed:      0 (nothing to write)")
    else:
        print(f"Tapes needed:      {result['tapes_needed']}")
        for name, used in zip(result["tape_names"], result["bytes_per_tape"]):
            print(f"  {name}: {_human(used)}")
    if result.get("files_split_into_parts"):
        print(f"Note: {result['files_split_into_parts']} file(s) are larger than one tape and will be written in parts.")
    if result["files_too_large_for_a_tape"]:
        print(f"WARNING: {result['files_too_large_for_a_tape']} file(s) are larger than one tape and will be skipped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
