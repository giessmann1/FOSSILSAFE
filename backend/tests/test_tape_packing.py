from backend.tools.plan import pack_tapes
from backend.utils import file_parts
from backend.utils.tape_packing import order_for_tapes

TB = 10 ** 12
CAP = int(1.5 * TB * 0.95)  # usable LTO-5


def _mongo_like():
    entries = [{"path": "collection-0-big.wt", "size": int(1.716 * TB)},
               {"path": "collection-2-big.wt", "size": int(1.816 * TB)},
               {"path": "collection-0-small.wt", "size": int(0.45 * 10 ** 9)}]
    entries += [{"path": f"small{i}", "size": 1_000_000} for i in range(250)]
    return file_parts.split_entries(entries, int(1.5 * TB * 0.85))


def _tapes(entries):
    return len(pack_tapes([e["size"] for e in entries], None, CAP)["tape_bytes"])


def test_ordering_reaches_minimum_tapes_for_mongodb_like_data():
    entries = _mongo_like()
    assert _tapes(entries) == 4            # list order wastes a tape
    ordered = order_for_tapes(entries, None, CAP)
    assert _tapes(ordered) == 3            # 3.5 TB on 1.425 TB tapes -> minimum 3
    assert sorted(e["path"] for e in ordered) == sorted(e["path"] for e in entries)


def test_ordering_uses_free_space_of_start_tape_first():
    entries = [{"path": "a", "size": 300}, {"path": "b", "size": 900}, {"path": "c", "size": 200}]
    ordered = order_for_tapes(entries, 600, 1000, margin=1.0)
    assert [e["path"] for e in ordered] == ["a", "c", "b"]
    assert pack_tapes([e["size"] for e in ordered], 600, 1000)["tape_bytes"] == [500, 900]
