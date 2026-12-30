"""Order files so tapes are filled well.

The backup engine writes files in list order and moves to the next tape as soon
as the next file does not fit, which leaves gaps when large files come first.
``order_for_tapes`` groups the files with first-fit-decreasing bin packing and
returns them tape by tape, so the engine's sequential fill uses close to the
minimum number of tapes. A small safety margin absorbs differences between the
planned and the real free space on a tape.
"""

from typing import Dict, List, Optional

SAFETY_MARGIN = 0.98


def order_for_tapes(entries: List[Dict], first_capacity: Optional[int], capacity: int,
                    margin: float = SAFETY_MARGIN) -> List[Dict]:
    if capacity <= 0 or len(entries) < 2:
        return list(entries)
    cap = int(capacity * margin)
    bins: List[Dict] = []
    if first_capacity is not None and first_capacity > 0:
        bins.append({"free": int(first_capacity * margin), "items": []})
    leftovers: List[Dict] = []
    for entry in sorted(entries, key=lambda e: int(e.get("size") or 0), reverse=True):
        size = int(entry.get("size") or 0)
        if size > cap:
            leftovers.append(entry)  # cannot fit any tape; keep for the engine to report
            continue
        for b in bins:
            if size <= b["free"]:
                b["items"].append(entry)
                b["free"] -= size
                break
        else:
            bins.append({"free": cap - size, "items": [entry]})
    ordered = [e for b in bins for e in b["items"]]
    return ordered + leftovers
