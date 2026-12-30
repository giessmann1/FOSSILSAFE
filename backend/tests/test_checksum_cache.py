import hashlib
import os

from backend.utils.checksum_cache import ChecksumCache


def _sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def test_reuses_checksum_when_file_unchanged(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"hello")
    calls = []

    def compute(p):
        calls.append(p)
        return _sha(p)

    db = str(tmp_path / "cache.db")
    with ChecksumCache(db) as cache:
        c1, hit1 = cache.get_or_compute(str(f), os.stat(f), compute)
    with ChecksumCache(db) as cache:
        c2, hit2 = cache.get_or_compute(str(f), os.stat(f), compute)
    assert c1 == c2 == hashlib.sha256(b"hello").hexdigest()
    assert (hit1, hit2) == (False, True)
    assert len(calls) == 1


def test_rehashes_when_size_or_mtime_changes(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"hello")
    db = str(tmp_path / "cache.db")
    with ChecksumCache(db) as cache:
        cache.get_or_compute(str(f), os.stat(f), _sha)
    f.write_bytes(b"hello world")
    st = os.stat(f)
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    with ChecksumCache(db) as cache:
        c, hit = cache.get_or_compute(str(f), os.stat(f), _sha)
    assert not hit
    assert c == hashlib.sha256(b"hello world").hexdigest()
