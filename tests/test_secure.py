"""The encrypted database file: durability, isolation, and migration."""


import subprocess
import sys

import pytest

from daybook import crypto, db, secure, store


@pytest.fixture()
def unlocked(tmp_path):
    """An open encrypted diary wired into db.session()."""
    key = crypto.new_master_key()
    database = secure.EncryptedDatabase(tmp_path / "d.dbx", key)
    database.open()
    db.use_encrypted(database)
    yield database
    db.use_encrypted(None)
    database.close()


def test_entries_survive_a_lock_unlock_cycle(tmp_path, unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="Encrypted at rest", minutes=30,
                        meta={"project": "daybook"})
    key = unlocked._key
    path = unlocked.path
    unlocked.close()

    reopened = secure.EncryptedDatabase(path, key)
    conn = reopened.open()
    try:
        rows = store.list_entries(conn, tenant="work")
        assert [e["title"] for e in rows] == ["Encrypted at rest"]
        assert rows[0]["meta"] == {"project": "daybook"}
    finally:
        reopened.close()


def test_file_on_disk_contains_no_plaintext(tmp_path, unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="personal", body="a very distinctive secret phrase")
    raw = unlocked.path.read_bytes()
    assert b"distinctive secret phrase" not in raw
    assert b"SQLite format 3" not in raw
    assert raw.startswith(secure.MAGIC)


def test_wrong_key_cannot_open_the_file(tmp_path, unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="x")
    path = unlocked.path
    unlocked.close()

    imposter = secure.EncryptedDatabase(path, crypto.new_master_key())
    with pytest.raises(crypto.BadPassword):
        imposter.open()


def test_full_text_search_works_when_encrypted(unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="learning", body="pgvector recall tuning")
        store.add_entry(conn, tenant="learning", body="sprint planning notes")
    with db.session() as conn:
        assert len(store.list_entries(conn, query="pgvector")) == 1


def test_search_index_survives_reopen(tmp_path, unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="hnsw parameters")
    key, path = unlocked._key, unlocked.path
    unlocked.close()

    reopened = secure.EncryptedDatabase(path, key)
    conn = reopened.open()
    try:
        assert len(store.list_entries(conn, query="hnsw")) == 1
    finally:
        reopened.close()


def test_no_plaintext_temp_file_is_left_behind(tmp_path, unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="x")
    leftovers = [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []


def test_rekey_re_encrypts_without_losing_data(tmp_path, unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="keep me")
    new_key = crypto.new_master_key()
    unlocked.rekey(new_key)
    path = unlocked.path
    unlocked.close()

    reopened = secure.EncryptedDatabase(path, new_key)
    conn = reopened.open()
    try:
        assert len(store.list_entries(conn, tenant="work")) == 1
    finally:
        reopened.close()


def test_second_process_is_refused_the_lock(tmp_path, unlocked):
    rival = secure.EncryptedDatabase(unlocked.path, unlocked._key)
    with pytest.raises(secure.Locked, match="already open in this process"):
        rival.open()


def test_a_second_os_process_is_refused_the_lock(tmp_path):
    """The on-disk PID lock is what stops the desktop app and the CLI colliding."""
    key = crypto.new_master_key()
    path = tmp_path / "d.dbx"
    first = secure.EncryptedDatabase(path, key)
    first.open()
    try:
        # Simulate another live process: start a real one (PID 1 does not
        # exist on Windows), write its pid into the lock, then clear the
        # in-process registry.
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        lock = path.with_suffix(path.suffix + ".lock")
        lock.write_text(str(other.pid))
        secure._OPEN_IN_PROCESS.discard(lock.resolve())

        rival = secure.EncryptedDatabase(path, key)
        try:
            with pytest.raises(secure.Locked, match="another Daybook process"):
                rival.open()
            assert other.poll() is None, "the lock check must never kill the other process"
        finally:
            other.kill()
            other.wait()
    finally:
        secure._OPEN_IN_PROCESS.discard(lock.resolve())
        first._lock._held = False
        first.close()


def test_a_stale_lock_from_a_dead_process_is_taken_over(tmp_path):
    key = crypto.new_master_key()
    path = tmp_path / "d.dbx"
    lock = path.with_suffix(path.suffix + ".lock")
    lock.write_text("999999")  # a pid that does not exist

    database = secure.EncryptedDatabase(path, key)
    database.open()
    try:
        assert lock.read_text() != "999999"
    finally:
        database.close()


def test_lock_is_released_on_close(tmp_path):
    key = crypto.new_master_key()
    path = tmp_path / "d.dbx"
    first = secure.EncryptedDatabase(path, key)
    first.open()
    first.close()

    second = secure.EncryptedDatabase(path, key)
    second.open()   # must not raise
    second.close()


def test_import_from_a_plaintext_diary(tmp_path, unlocked):
    plain_path = tmp_path / "old.db"
    db.init(plain_path)
    with db.session(plain_path) as conn:
        store.create_tenant(conn, slug="reading", name="Reading",
                            fields=[{"key": "book", "type": "text"}])
        store.add_entry(conn, tenant="work", body="old work entry", day="2026-09-01",
                        minutes=40, meta={"project": "legacy", "status": "done"})
        store.add_entry(conn, tenant="reading", body="old reading entry",
                        meta={"book": "Deep Work"})

    assert unlocked.import_plaintext(plain_path) == 2

    with db.session() as conn:
        slugs = [t["slug"] for t in store.list_tenants(conn)]
        assert "reading" in slugs
        work = store.list_entries(conn, tenant="work")
        assert work[0]["meta"] == {"project": "legacy", "status": "done"}
        assert work[0]["day"] == "2026-09-01"
        assert store.list_entries(conn, tenant="reading")[0]["meta"] == {"book": "Deep Work"}


def test_import_of_a_missing_file_is_a_no_op(tmp_path, unlocked):
    assert unlocked.import_plaintext(tmp_path / "nothing.db") == 0


def test_corrupt_file_is_reported_clearly(tmp_path):
    path = tmp_path / "d.dbx"
    path.write_bytes(b"this is not a daybook file at all")
    database = secure.EncryptedDatabase(path, crypto.new_master_key())
    with pytest.raises(crypto.VaultCorrupt, match="not a Daybook encrypted database"):
        database.open()


def test_parallel_sessions_do_not_race_on_the_temp_file(unlocked):
    """The API serves sync routes on a thread pool; the web UI loads in parallel."""
    from concurrent.futures import ThreadPoolExecutor

    def write(i):
        with db.session() as conn:
            store.add_entry(conn, tenant="work", body=f"Parallel {i}")

    def read(_):
        with db.session() as conn:
            store.list_tenants(conn)

    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(write if i % 2 else read, i) for i in range(200)]
        for f in futures:
            f.result()  # re-raises any FileNotFoundError from a lost race

    with db.session() as conn:
        assert len(store.list_entries(conn, tenant="work", limit=5000)) == 100
    assert not list(unlocked.path.parent.glob("*.tmp"))


def test_a_read_only_session_does_not_rewrite_the_file(unlocked):
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="Written once")
    before = unlocked.path.stat().st_mtime_ns
    with db.session() as conn:
        store.list_entries(conn, tenant="work")
    assert unlocked.path.stat().st_mtime_ns == before
