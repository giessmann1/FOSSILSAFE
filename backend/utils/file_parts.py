"""Split files that are larger than one tape into numbered parts.

A file larger than ``max_part_bytes`` is written as consecutive byte ranges
named ``<name>.partNNNofMMM`` (e.g. ``collection-2.wt.part001of002``). Parts are
ordinary files on LTFS, so a file can be reassembled without FossilSafe:

    cat collection-2.wt.part*of002 > collection-2.wt

The whole-file SHA-256 and the part layout are stored in the ``split_files``
table; restores reassemble the parts and verify that checksum.
"""

import hashlib
import os
import re
import sqlite3
from typing import Dict, Iterable, List, Optional, Tuple

PART_RE = re.compile(r"^(?P<base>.+)\.part(?P<idx>\d{3})of(?P<count>\d{3})$")
# Leave room for the LTFS index partition, the catalog reserve and the 1 GB
# write buffer: a part uses at most this share of a tape's native capacity.
PART_FRACTION_OF_NATIVE = 0.85
COPY_CHUNK = 8 * 1024 * 1024

_SCHEMA = """
CREATE TABLE IF NOT EXISTS split_files (
    job_id INTEGER NOT NULL,
    backup_set_id TEXT,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    checksum TEXT,
    part_count INTEGER NOT NULL,
    part_size INTEGER NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (job_id, file_path)
)
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def part_name(path: str, index: int, count: int) -> str:
    return f"{path}.part{index:03d}of{count:03d}"


def parse_part(path: str) -> Optional[Tuple[str, int, int]]:
    m = PART_RE.match(path or "")
    if not m:
        return None
    return m.group("base"), int(m.group("idx")), int(m.group("count"))


def max_part_bytes(native_capacity: int) -> int:
    env = os.environ.get("FOSSILSAFE_MAX_PART_BYTES")
    if env:
        try:
            value = int(float(env))
            if value > 0:
                return value
        except ValueError:
            pass
    return int(native_capacity * PART_FRACTION_OF_NATIVE)


def split_entries(entries: Iterable[Dict], max_part: int) -> List[Dict]:
    """Replace entries larger than ``max_part`` by part entries (in order).

    The original entry dict gets ``split_parts`` (list of part paths) so the
    caller can confirm it once every part was written.
    """
    out: List[Dict] = []
    for entry in entries:
        size = int(entry.get("size") or 0)
        if max_part <= 0 or size <= max_part:
            out.append(entry)
            continue
        count = -(-size // max_part)
        if count > 999:
            raise ValueError(f"{entry.get('path')} would need more than 999 parts")
        parts = []
        for i in range(count):
            offset = i * max_part
            length = min(max_part, size - offset)
            path = part_name(entry["path"], i + 1, count)
            parts.append(path)
            out.append({
                "path": path,
                "size": length,
                "mtime": entry.get("mtime"),
                "checksum": None,
                "reason": entry.get("reason"),
                "part_of": entry["path"],
                "part_index": i + 1,
                "part_count": count,
                "offset": offset,
                "length": length,
                "whole_size": size,
                "whole_checksum": entry.get("checksum"),
            })
        entry["split_parts"] = parts
        entry["split_part_size"] = max_part
    return out


def copy_range(src_path: str, dest_path: str, offset: int, length: int) -> str:
    """Copy ``length`` bytes from ``offset`` of src to a new dest file; return SHA-256."""
    h = hashlib.sha256()
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    remaining = int(length)
    with open(src_path, "rb") as src, open(dest_path, "xb") as dst:
        src.seek(int(offset))
        while remaining > 0:
            chunk = src.read(min(COPY_CHUNK, remaining))
            if not chunk:
                raise IOError(f"Source ended early: {remaining} bytes missing from {src_path}")
            dst.write(chunk)
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest()


def record_split(conn: sqlite3.Connection, job_id: int, backup_set_id: Optional[str], file_path: str,
                 size: int, checksum: Optional[str], part_count: int, part_size: int) -> None:
    ensure_schema(conn)
    conn.execute(
        "INSERT OR REPLACE INTO split_files (job_id, backup_set_id, file_path, file_size, checksum, part_count, part_size) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (job_id, backup_set_id, file_path, int(size), checksum, int(part_count), int(part_size)),
    )
    conn.commit()


def complete_split_copies(conn: sqlite3.Connection) -> List[Tuple[str, int, Optional[str], List[str]]]:
    """(file_path, size, checksum, tapes) for split files whose parts are all still catalogued."""
    try:
        rows = list(conn.execute("SELECT job_id, file_path, file_size, checksum, part_count FROM split_files"))
    except sqlite3.OperationalError:
        return []
    out = []
    for job_id, file_path, size, checksum, count in rows:
        like = f"{file_path}.part%of{int(count):03d}"
        parts = list(conn.execute(
            "SELECT file_path, tape_barcode FROM archived_files WHERE job_id = ? AND file_path LIKE ?",
            (job_id, like),
        ))
        present = {p for p, _ in parts if parse_part(p) and parse_part(p)[0] == file_path}
        if len(present) == int(count):
            out.append((file_path, int(size), checksum, sorted({t for _, t in parts})))
    return out


def lookup_split(conn: sqlite3.Connection, file_path: str) -> Optional[Dict]:
    try:
        row = conn.execute(
            "SELECT file_size, checksum, part_count FROM split_files WHERE file_path = ? ORDER BY job_id DESC LIMIT 1",
            (file_path,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    return {"size": int(row[0]), "checksum": row[1], "part_count": int(row[2])}


def reassemble(directory_files: Iterable[str]) -> Dict[str, List[str]]:
    """Group restored part paths by their base path: {base: [part paths in order]}."""
    groups: Dict[str, Dict[int, str]] = {}
    counts: Dict[str, int] = {}
    for path in directory_files:
        parsed = parse_part(os.path.basename(path))
        if not parsed:
            continue
        base_name, idx, count = parsed
        base = os.path.join(os.path.dirname(path), base_name)
        groups.setdefault(base, {})[idx] = path
        counts[base] = count
    complete = {}
    for base, parts in groups.items():
        if len(parts) == counts[base] and set(parts) == set(range(1, counts[base] + 1)):
            complete[base] = [parts[i] for i in range(1, counts[base] + 1)]
    return complete


def join_parts(parts: List[str], dest: str) -> str:
    """Concatenate parts into dest (must not exist); return SHA-256 of the result."""
    h = hashlib.sha256()
    with open(dest, "xb") as out:
        for part in parts:
            with open(part, "rb") as fh:
                for chunk in iter(lambda: fh.read(COPY_CHUNK), b""):
                    out.write(chunk)
                    h.update(chunk)
    return h.hexdigest()
