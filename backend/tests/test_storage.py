from threading import Event
from types import SimpleNamespace
from datetime import datetime

import pytest
from sqlalchemy import select

from app.api.auth import get_current_user
from app.core import media_access, storage
from app.models.entities import MediaFile
from test_jobs import queue, database, execute_next, enqueue_scan


def test_estimates_do_not_overclaim():
    assert storage.estimate(60_000, 128_000, 10_000_000) == 960_000
    assert storage.estimate(60_000, None, 10_000_000) is None
    assert storage.estimate(60_000, 128_000, 100) is None
    assert storage.estimate(-1, 128_000, 100) is None


def test_bounded_hash_cancel_and_recovery_exclusion(monkeypatch, tmp_path):
    monkeypatch.setattr(media_access, "MEDIA_ROOT", tmp_path)
    file = tmp_path / "sample.mkv"
    file.write_bytes(b"a" * (storage.CHUNK + 10))
    stat = file.stat()
    row = SimpleNamespace(file_path=str(file), file_size=stat.st_size, source_identity=None,
                          last_modified=datetime.fromtimestamp(stat.st_mtime))
    event = Event()
    event.set()
    assert storage.read_digest(row, event, 64) == (None, None)
    for suffix in (".mkv.bak", ".mkv.BAK", ".mkv.before-restore-17"):
        with pytest.raises(ValueError):
            storage.safe_path(file.with_suffix(suffix))


@pytest.mark.asyncio
async def test_same_size_variants_and_backups_are_never_reported_as_duplicates(queue, monkeypatch):
    monkeypatch.setattr(media_access, "MEDIA_ROOT", queue.source.parent)
    original = queue.source.read_bytes()
    duplicate = queue.source.with_name("copy.mkv")
    duplicate.write_bytes(original)
    queue.source.with_name("cut.mkv").write_bytes(original[::-1])
    queue.source.with_name("other.mkv").write_bytes(b"shorter")
    queue.source.with_suffix(".mkv.bak").write_bytes(original)
    await enqueue_scan(queue)
    assert (await execute_next(queue)).status == "completed"
    url = "/api/media/storage"
    first = (await queue.client.get(url)).json()
    assert first["candidates"] == 3 and first["bytes"] == 3 * len(original) and not first["items"]
    assert (await queue.client.post(url + "/hash", json={"confirm": False})).status_code == 422
    assert (await queue.client.post(url + "/hash", json={"confirm": True, "rate": 64})).status_code == 202
    result = await execute_next(queue)
    assert result.status == "completed", result.error or result.progress
    assert result.progress["files_scanned"] == 3
    group, = (await queue.client.get(url)).json()["items"]
    assert group["potential_bytes"] == len(original)
    assert {m["path"] for m in group["files"]} == {str(queue.source), str(duplicate)}
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert not (await queue.client.get(url)).json()["items"]
    queue.app.dependency_overrides[get_current_user] = lambda: queue.user
    duplicate.write_bytes(b"replaced")
    assert not (await queue.client.get(url)).json()["items"]
    await enqueue_scan(queue)
    await execute_next(queue)
    async with queue.sessions() as db:
        for row in await db.scalars(select(MediaFile)):
            if row.file_path == str(duplicate):
                assert row.content_sha256 is None
    assert queue.source.read_bytes() == queue.source.with_suffix(".mkv.bak").read_bytes() == original
