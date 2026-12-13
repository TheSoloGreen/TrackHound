"""End-to-end automation exercises only disposable media and mock manager transports."""
import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.api import managers
from app.api.settings import set_user_preference
from app.config import get_settings
from app.core import jobs, replacements, scanner
from app.core.replacement_provider import acceptable
from app.models.entities import (EditRecord, InstanceSettings, MediaFile, ScanLocation)
from test_jobs import database, queue, enqueue_scan, execute_next


async def setup(q, monkeypatch, service="radarr", languages=("fr",), anime=False, inferred=False):
    tv = service == "sonarr"
    q.app.include_router(managers.router, prefix="/api/settings")
    directory = q.source.parent / ("Anime" if anime else "Title")
    directory.mkdir()
    filename = "Title.S01E01.mkv" if tv else "Title.mkv"
    q.source = q.source.rename(directory / filename)
    s = SimpleNamespace(inferred=inferred, posted=[], searches=0, pending=False, file=3, languages=languages,
        monitored=True, approved=True, timeout=False, missing=False, queue_reads=0,
        directory="/library/" + directory.name, url="/api/settings/managers/" + service,
        now=jobs.utcnow(), path=filename)
    s.api = s.url + "/replacements"
    monkeypatch.setattr(jobs, "utcnow", lambda: s.now)
    monkeypatch.setattr(get_settings(), service + "_url", "http://manager.invalid")
    monkeypatch.setattr(get_settings(), "replacement_requests_enabled", True)
    async with q.sessions() as db:
        db.add(InstanceSettings(id=1, owner_user_id=q.user.id, auth_required=False))
        if tv:
            (await db.get(ScanLocation, q.location.id)).media_type = "anime" if anime else "tv"
        if anime:
            await set_user_preference(db, q.user.id, "audio_preferences", json.dumps({
                "require_dual_audio_anime": False, "require_english_subtitles_anime": True}))
        await db.commit()

    def analyze(self, path):
        return {"audio_tracks": [dict(index=i, language=lang, language_raw=None if s.inferred else lang, is_default=i == 0)
                                 for i, lang in enumerate(s.languages)], "subtitle_tracks": [
            dict(language="en", dialogue=True, source="embedded")] if anime else []}
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", analyze)
    await enqueue_scan(q)
    assert (await execute_next(q)).status == "completed"

    async def handler(req):
        assert req.headers["X-Api-Key"] == "syntheticsecret" and req.url.host == "manager.invalid"
        route = req.url.path.split("/v3/")[1]
        title = dict(id=42, tvdbId=500, tmdbId=300, movieFileId=s.file, monitored=s.monitored, path=s.directory)
        if req.method == "POST":
            assert route == "release"
            s.posted.append(json.loads(req.content))
            if s.timeout:
                raise httpx.ReadTimeout("simulated")
            data = s.posted[-1]
        elif route == "system/status":
            data = {"appName": service}
        elif route == "rootfolder":
            data = [dict(path="/library"), dict(path="/other")]
        elif route in ("movie", "series"):
            data = [title]
        elif route in ("movie/42", "series/42"):
            data = title
        elif route in ("moviefile", "episodefile"):
            data = [dict(id=s.file, seriesId=42, movieId=42, path=s.directory + "/" + s.path)]
        elif route == "episode":
            data = [dict(id=99, seriesId=42, seasonNumber=1, episodeNumber=1, episodeFileId=s.file,
                         monitored=True, hasFile=True)]
        elif route == "queue":
            s.queue_reads += 1
            rows = [dict(seriesId=42, movieId=42, episodeId=99)] if s.pending else []
            data = dict(totalRecords=len(rows), records=rows)
        elif route == "release":
            assert req.url.params.get("episodeId" if tv else "movieId") == ("99" if tv else "42")
            s.searches += 1
            row = dict(guid="approved", indexerId=8, mappedMovieId=42, mappedSeriesId=42, mappedSeasonNumber=1,
                mappedEpisodeNumbers=[1], approved=s.approved, downloadAllowed=True, quality={"quality":{"id":3}},
                languages=[dict(name="English"), dict(name="Japanese")])
            data = [dict(row, guid="rejected", rejected=True), dict(row, guid="wrong", languages=[dict(name="French")]), row]
        else:
            raise AssertionError(route)
        return httpx.Response(200, json=data)
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    response = await q.client.put(s.url, json=dict(api_key="syntheticsecret", root="/library", location_id=q.location.id))
    assert response.status_code == 200, response.text
    return s


async def enable(q, s, dubs=False):
    response = await q.client.get(s.api, params={"include_dubs": dubs})
    assert response.status_code == 200, response.text
    preview = response.json()
    assert not s.posted and not s.searches
    body = dict(enabled=True, include_dubs=dubs, confirmation=preview["confirmation"])
    assert (await q.client.put(s.api, json=dict(body, include_dubs=not dubs))).status_code == 409
    assert (await q.client.put(s.api, json=body)).status_code == 200
    return preview["items"]


async def run(q, s, hours=1):
    s.now += timedelta(hours=hours)
    await replacements.run_due(q.manager, s.now)
    result = await execute_next(q)
    assert result.kind == "replacement" and result.status == "completed", result.error or result.result
    assert "syntheticsecret" not in str(result.result)
    return result.result["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("service", ["sonarr", "radarr"])
async def test_verified_manager_import_and_rename(queue, monkeypatch, service):
    s = await setup(queue, monkeypatch, service)
    assert (await enable(queue, s))[0]["eligible"]
    original = queue.source.read_bytes()
    assert "requested" in await run(queue, s)
    assert s.posted == [dict(indexerId=8, guid="approved")] and s.queue_reads == 2
    assert queue.source.read_bytes() == original
    assert "Waiting" in await run(queue, s)
    if service == "sonarr":
        s.path = "Title.S01E01.new.mkv"
        queue.source = queue.source.rename(queue.source.with_name(s.path))
    s.file, s.languages = 4, ["en"]
    queue.source.write_bytes(b"Imported media")
    assert "verified required" in await run(queue, s)
    async with queue.sessions() as db:
        file = await db.scalar(select(MediaFile))
        assert file.filename == s.path and not file.has_issues
    assert len(s.posted) == s.searches == 1


@pytest.mark.asyncio
async def test_sub_first_optional_dub_must_preserve_japanese(queue, monkeypatch):
    s = await setup(queue, monkeypatch, "sonarr", ("ja",), anime=True)
    assert await enable(queue, s) == []
    assert (await enable(queue, s, True))[0]["eligible"]
    assert "requested" in await run(queue, s)
    s.file, s.languages = 4, ["en"]
    queue.source.write_bytes(b"English only")
    assert "audio JA" in await run(queue, s)
    async with queue.sessions() as db:
        assert (await db.scalar(select(MediaFile))).has_issues


@pytest.mark.asyncio
@pytest.mark.parametrize("languages", [("fr", "en"), (None,), ("fr", None)])
async def test_local_fix_or_uncertain_tag_never_requests(queue, monkeypatch, languages):
    s = await setup(queue, monkeypatch, languages=languages)
    assert all(not item["eligible"] for item in await enable(queue, s))
    await run(queue, s)
    assert not s.searches and not s.posted


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["pending", "unmonitored", "timeout", "no_match", "stale"])
async def test_avoid_duplicate_or_unsafe_replacements(queue, monkeypatch, state):
    s = await setup(queue, monkeypatch)
    await enable(queue, s)
    s.pending, s.monitored, s.timeout, s.approved = state == "pending", state != "unmonitored", state == "timeout", state != "no_match"
    if state == "stale":
        queue.source.write_bytes(b"Changed after preview")
    message = await run(queue, s)
    assert {"pending":"Already queued", "unmonitored":"not monitored", "timeout":"unconfirmed",
            "no_match":"No approved", "stale":"changed"}[state] in message
    for _ in range(3):
        await run(queue, s)
    assert len(s.posted) == int(s.timeout)
    assert s.searches == int(state in ("no_match", "timeout"))
    if state == "no_match":
        for _ in range(4):
            await run(queue, s, 8 * 24)
            await run(queue, s)
        assert s.searches == 3


@pytest.mark.asyncio
async def test_opt_in_required_and_revoked_even_after_queue_admission(queue, monkeypatch):
    s = await setup(queue, monkeypatch)
    assert (await queue.client.put(s.api, json={"enabled":True})).status_code == 409
    monkeypatch.setattr(get_settings(), "replacement_requests_enabled", False)
    assert (await queue.client.get(s.api)).status_code == 403
    monkeypatch.setattr(get_settings(), "replacement_requests_enabled", True)
    await enable(queue, s)
    await replacements.run_due(queue.manager, s.now)
    assert (await queue.client.put(s.api, json={"enabled":False})).status_code == 200
    assert "disabled" in (await execute_next(queue)).result["message"]
    assert not s.searches and not s.posted


def test_ambiguous_or_rejected_release_is_never_selected():
    row = dict(mappedSeriesId=1, mappedSeasonNumber=2, mappedEpisodeNumbers=[4], guid="result",
        quality={"quality":{"id":7}}, approved=True, downloadAllowed=True, languages=[dict(name="English")])
    target = dict(episode=9, remote=1, season=2, number=4)
    assert acceptable(row, target, {"en"})
    for change in (dict(mappedSeriesId=4), dict(fullSeason=True), dict(mappedEpisodeNumbers=[4,5]),
                   dict(temporarilyRejected=True), dict(downloadAllowed=False), dict(rejections=["Quality"]),
                   dict(quality={}), dict(languages=[])):
        assert not acceptable(dict(row, **change), target, {"en"})
    assert not acceptable(row, target, {"ja", "en"})


@pytest.mark.asyncio
async def test_review_follows_renamed_import_indexed_by_scan(queue, monkeypatch):
    s = await setup(queue, monkeypatch, "sonarr")
    await enable(queue, s)
    assert "requested" in await run(queue, s)
    async with queue.sessions() as db:
        old_id = await db.scalar(select(MediaFile.id))
    s.path, s.file = "Title.S01E01.new.mkv", 4
    queue.source = queue.source.rename(queue.source.with_name(s.path))
    queue.source.write_bytes(b"Still only French")
    await enqueue_scan(queue)
    assert (await execute_next(queue)).status == "completed"
    async with queue.sessions() as db:
        assert await db.scalar(select(MediaFile.id).where(MediaFile.filename == s.path)) != old_id
    assert "audio EN" in await run(queue, s)
    await run(queue, s, 8 * 24)
    await run(queue, s)
    assert not (await queue.client.get(s.api)).json()["items"][0]["eligible"]
    assert len(s.posted) == s.searches == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["review", "inferred"])
async def test_unresolved_edit_or_title_only_evidence_blocks_search(queue, monkeypatch, reason):
    s = await setup(queue, monkeypatch, inferred=reason == "inferred")
    if reason == "review":
        async with queue.sessions() as db:
            db.add(EditRecord(user_id=queue.user.id, job_id=1, path=str(queue.source),
                              kind="default_audio", stage="review", evidence={}))
            await db.commit()
    assert not (await enable(queue, s))[0]["eligible"]
    await run(queue, s)
    assert not s.posted and not s.searches


@pytest.mark.asyncio
async def test_import_requires_more_than_inferred_language(queue, monkeypatch):
    s = await setup(queue, monkeypatch)
    await enable(queue, s)
    assert "requested" in await run(queue, s)
    s.file, s.languages, s.inferred = 4, ["en"], True
    queue.source.write_bytes(b"English title only")
    assert "audio EN" in await run(queue, s)


@pytest.mark.asyncio
async def test_preflight_failures_do_not_consume_search_budget(queue, monkeypatch):
    s = await setup(queue, monkeypatch)
    await enable(queue, s)
    s.monitored = False
    for _ in range(3):
        assert "not monitored" in await run(queue, s, 24 * 8)
        await run(queue, s)
    assert not s.searches
    s.monitored = True
    assert "requested" in await run(queue, s, 13)
    assert s.searches == 1


def test_manager_language_names():
    row = dict(mappedMovieId=1, guid="release", quality={"quality": {"id": 7}}, approved=True,
               downloadAllowed=True, languages=[dict(name=n) for n in
               ("Dutch", "Polish", "Swedish", "Portuguese (Brazil)", "Spanish (Latino)")])
    assert acceptable(row, {"remote": 1}, {"nl", "pl", "sv", "pt", "es"})
    assert not acceptable(row, {"remote": 1}, {"en"})


@pytest.mark.asyncio
async def test_expired_request_cannot_be_replayed_under_new_catalog_id(queue, monkeypatch):
    s = await setup(queue, monkeypatch, "sonarr")
    await enable(queue, s)
    assert "requested" in await run(queue, s)
    s.path, s.file = "Title.S01E01.new.mkv", 4
    queue.source = queue.source.rename(queue.source.with_name(s.path))
    queue.source.write_bytes(b"Unknown import")
    await enqueue_scan(queue)
    await execute_next(queue)
    assert "not confirmed" in await run(queue, s, 73)
    assert "Prior request" in await run(queue, s, 24 * 8)
    assert len(s.posted) == s.searches == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("service", ["sonarr", "radarr"])
async def test_settings_only_server_routes_second_folder_without_env(queue, monkeypatch, service):
    s = await setup(queue, monkeypatch, service)
    await queue.client.delete(s.url)
    monkeypatch.setattr(get_settings(), service + "_url", "")
    monkeypatch.setattr(get_settings(), "replacement_requests_enabled", False)
    async with queue.sessions() as db:
        other = ScanLocation(user_id=queue.user.id, path=str(queue.source.parent.parent.parent / "unused"),
                             label="Unused", media_type="movie")
        db.add(other)
        await db.commit()
    body = dict(host="manager.invalid", port=8989 if service == "sonarr" else 7878,
                api_key="syntheticsecret", name="Test", allow_requests=True,
                mappings=[dict(root="/other", location_id=other.id),
                          dict(root="/library", location_id=queue.location.id)])
    saved = await queue.client.put(s.url + "/server", json=body)
    assert saved.status_code == 200, saved.text
    params = dict(location_id=queue.location.id)
    assert not (await queue.client.get(s.api, params={"location_id": other.id})).json()["items"]
    preview = (await queue.client.get(s.api, params=params)).json()
    assert preview["items"][0]["eligible"]
    result = await queue.client.put(s.api, params=params, json=dict(enabled=True, confirmation=preview["confirmation"]))
    assert result.status_code == 200
    assert "requested" in await run(queue, s)
    assert s.searches == len(s.posted) == 1
    s.file, s.languages = 4, ["en"]
    queue.source.write_bytes(b"New import")
    assert "verified required" in await run(queue, s)
