"""Account rules, language coverage and a genuinely read-only setup flow."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.api.auth import get_current_user
from app.core import scanner
from app.core.audio_policy import suggested_indices
from app.core.issue_catalog import evaluate_evidence, apply_evaluation
from app.core.profiles import PolicyBook, ProfileRules, profile_engine
from app.core.replacements import proposal, Skip
from app.core.schedules import event_for
from app.models.entities import Job, MediaFile, Season, Show
from app.models.schemas import AudioPreferences
from app.models.viewing import ViewingRules

from test_jobs import database, queue, enqueue_scan, execute_next
from test_reevaluation import catalog, cached_file


def track(language, index=0, **extra):
    return dict(index=index, language=language, is_default=index == 0, **extra)


def test_household_options_keep_unsafe_and_uncertain_evidence_visible():
    rules = ProfileRules(name="Household", required_audio=["spa", "en"], audio_match="any",
                         default_language="es", follow_audio=["pt"], default_info=True,
                         preferred_codecs=["FLAC"], quality_info=True, supplemental="info",
                         keep_languages=[])
    book = PolicyBook(AudioPreferences(), ViewingRules(account=rules))
    engine = book.resolve("/movie.mkv", 1)
    tracks = [track("en"), track(None, 1, title="Music only"), track("pt", 2)]
    issues, info, statuses, _ = evaluate_evidence(SimpleNamespace(), engine, tracks)
    assert issues == []
    assert {i["code"] for i in info} == {"WRONG_DEFAULT", "SUPPLEMENTAL_AUDIO", "NO_PREFERRED_CODEC"}
    assert statuses["follow", "pt"] == "available"
    assert suggested_indices(engine, tracks, False) == [0, 1, 2]
    assert {i.code for i in engine.evaluate_detailed([track("fr")])} == {"MISSING_AUDIO_ANY"}
    assert {i.code for i in engine.evaluate_detailed([track(None)])} == {"MISSING_AUDIO_ANY", "UNKNOWN_LANGUAGE"}
    assert [i.code for i in engine.evaluate_detailed([])] == ["NO_AUDIO"]
    dual = profile_engine(rules.model_copy(update={"audio_match": "all"}), "movie")
    assert [i.code for i in dual.evaluate_detailed(tracks)] == ["MISSING_AUDIO_ES"]
    with pytest.raises(ValueError, match="optional"):
        ProfileRules(name="invalid", required_audio=["fr"], follow_audio=["fra"])


def test_independent_dialogue_and_override_order_and_no_optional_replacements():
    rule = ProfileRules(name="Sub first", required_audio=["ja"], required_subtitles=["fr"],
                        follow_audio=["en"], follow_subtitles=["es"], check_default=False)
    book = PolicyBook(AudioPreferences(), ViewingRules(account=ProfileRules(name="Inventory"), anime=rule))
    path = "/test/shows/anime/show.mkv"
    file = SimpleNamespace(file_path=path, show_id=4, show=SimpleNamespace(is_anime=True, media_type="anime"),
        source_identity=[1], analysis_version=1, audio_tracks=[
            SimpleNamespace(language_raw="jpn", verified_language=None, title=None)],
        subtitle_tracks=[dict(language="fr", source="embedded", title="Signs only", dialogue=False, is_forced=True)],
        external_subtitles="missing")
    assert book.for_file(file).source == "anime"
    issues, _, coverage, _ = evaluate_evidence(file, book.for_file(file), [track("ja")], True)
    assert [i.code for i in issues] == ["MISSING_SUBTITLES_FR"]
    assert coverage["optional_sub", "es"] == "missing"
    file.subtitle_tracks.append(dict(language="fr", source="external", dialogue=True))
    assert not evaluate_evidence(file, book.for_file(file), [track("ja")], True)[0]
    with pytest.raises(Skip, match="meets"):
        proposal(file, book, True)
    from pathlib import Path
    book.folders[Path("/test")] = profile_engine(ProfileRules(name="Parent"), "folder")
    book.folders[Path("/test/shows")] = profile_engine(ProfileRules(name="Child"), "folder")
    assert book.for_file(file).profile.name == "Child"
    book.shows[4] = profile_engine(ProfileRules(name="Title"), "title")
    assert book.for_file(file).profile.name == "Title"


@pytest.mark.asyncio
async def test_setup_preview_apply_rule_history_export_and_isolation(catalog, monkeypatch):
    client = catalog.client
    url = "/api/settings/viewing"
    rules = {"account": {"name": "Inventory", "check_default": False},
             "movie": {"name": "Spanish", "required_audio": ["es"], "required_subtitles": ["fr"],
                       "follow_audio": ["it"], "default_language": "es"}}
    before = await cached_file(catalog)
    native = Mock(side_effect=AssertionError("Access to media during setup"))
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", native)
    monkeypatch.setattr(scanner, "set_default_track_by_index", native)
    catalog.source.unlink()
    assert not (await client.get("/api/settings")).json()["setup_complete"]
    assert (await client.post(url + "/skip")).json() == {"setup_complete": True}
    assert (await client.put(url, json={**rules, "enable_writes": True})).status_code == 422
    preview = (await client.post(url + "/preview", json=rules)).json()
    assert preview == dict(total=1, before=0, after=1, cleared=0, newly_flagged=1, needs_scan=0)
    assert not (await cached_file(catalog)).has_issues
    assert (await client.get("/api/settings")).json()["viewing_rules"] is None
    response = await client.put(url, json=rules)
    assert response.status_code == 200 and response.json()["setup_complete"]
    path = f"/api/media/files/{before.id}"
    pending = (await client.get(path)).json()
    assert pending["rule_status"] == "pending"
    assert pending["evaluated_rule"]["source"] == "preferences" and pending["next_rule"]["source"] == "movie"
    job = await execute_next(catalog)
    assert job.status == "completed" and job.kind == "reevaluate" and job.result["reevaluated"] == 1
    current = (await client.get(path)).json()
    assert current["rule_status"] == "current" and current["next_rule"] is None
    assert current["evaluated_rule"]["source"] == "movie"
    assert {i["code"] for i in current["issues"]} == {"MISSING_AUDIO_ES", "MISSING_SUBTITLES_FR", "WRONG_DEFAULT"}
    stats = (await client.get("/api/media/stats")).json()
    assert stats["total_files_with_issues"] == stats["review_counts"]["dialogue_subtitles"] == 1
    assert stats["review_counts"]["missing_required_audio"] == 1
    for category in ("missing_required_audio", "dialogue_subtitles", "preferred_not_default"):
        assert (await client.get("/api/media/files", params={"issue_category": category})).json()["total"] == 1
    filters = {"coverage_kind": "follow", "coverage_language": "it", "coverage_status": "missing"}
    assert (await client.get("/api/media/files", params=filters)).json()["total"] == 1
    rows = (await client.get("/api/media/files-export", params={**filters, "format": "json"})).json()
    assert len(rows) == 1 and rows[0]["coverage"] == current["coverage"]
    assert (await client.post("/api/media/views", json={"name": "Italian", "filters": filters})).status_code == 201
    assert (await client.get("/api/media/views")).json()[0]["filters"]["coverage_language"] == "it"
    assert (await client.get("/api/settings/evaluation")).json()["files_current"] == 1
    assert (await cached_file(catalog)).last_scanned == before.last_scanned
    async with catalog.sessions() as db:
        assert set(await db.scalars(select(Job.kind))) == {"scan", "reevaluate"}
    native.assert_not_called()
    catalog.app.dependency_overrides[get_current_user] = lambda: catalog.other
    assert (await client.get("/api/settings")).json()["viewing_rules"] is None
    assert (await client.post(url + "/preview", json=rules)).json()["total"] == 0
    assert (await client.get("/api/media/stats")).json()["coverage"] == []
    assert (await client.get("/api/media/dubs?language=it")).json()["total"] == 0


@pytest.mark.asyncio
async def test_follow_only_arrives_on_real_missing_to_present_scan(catalog, monkeypatch):
    client = catalog.client
    settings = {"account": {"name": "Optional", "follow_audio": ["es"], "check_default": False}}
    assert (await client.put("/api/settings/viewing", json=settings)).status_code == 200
    job = await execute_next(catalog)
    assert job.kind == "reevaluate" and "changes" not in job.result
    assert not (await cached_file(catalog)).has_issues
    await enqueue_scan(catalog)
    assert not (await execute_next(catalog)).result["changes"].get("audio_added")
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {
        "container": "Matroska", "audio_tracks": [track("en"), track("es", 1)]})
    catalog.source.write_bytes(b"new audio file")
    await enqueue_scan(catalog)
    scan = await execute_next(catalog)
    assert scan.result["changes"]["audio_added"] == {"es": 1}
    assert event_for(scan.id, scan.status, scan.result)["audio_added"] == {"es": 1}
    for lang, expected in (("es", 1), ("en", 0)):
        changes = (await client.get(f"/api/jobs/{scan.id}/changes?state=audio&language={lang}")).json()
        assert len(changes["items"]) == expected
        if expected:
            assert changes["items"][0]["audio_added"] == ["es"]
    assert (await client.get("/api/media/dubs?language=es")).json()["counts"] == {"full": 1}
    # Merely starting to follow English already present in the file is not an arrival.
    settings["account"]["follow_audio"].append("en")
    await client.put("/api/settings/viewing", json=settings)
    await execute_next(catalog)
    catalog.source.write_bytes(b"same two tracks")
    await enqueue_scan(catalog)
    assert "audio_added" not in (await execute_next(catalog)).result["changes"]


@pytest.mark.asyncio
async def test_title_season_coverage_reconciles_with_episodes_and_legacy_links(catalog):
    engine = profile_engine(ProfileRules(name="Sub first", required_audio=["ja"], follow_audio=["en"],
                                          check_default=False), "anime")
    uid = catalog.user.id
    async with catalog.sessions() as db:
        for index, languages in enumerate((("en", "en"), ("en", "ja"), ("ja", "ja"), ("ja", None))):
            show = Show(user_id=uid, title="Synthetic " + str(index), media_type="anime", is_anime=True)
            db.add(show)
            await db.flush()
            season = Season(show_id=show.id, season_number=1)
            db.add(season)
            await db.flush()
            for n, language in enumerate(languages):
                file = MediaFile(user_id=uid, show_id=show.id, season_id=season.id, filename=f"{n}.mkv",
                     file_path=f"/synthetic/{index}/{n}.mkv", file_size=2, last_modified=datetime(2026, 1, 1),
                     analysis_version=1, episode_number=n + 1)
                apply_evaluation(file, engine, [track("ja"), track(language, 1)], True)
                db.add(file)
        await db.commit()
    client = catalog.client
    for legacy in (False, True):
        groups = (await client.get("/api/media/dubs", params={"language": "en", "legacy_anime": legacy})).json()
        assert groups["counts"] == {"full": 1, "partial": 1, "missing": 1, "unknown": 1}
        for group in groups["items"]:
            season, = group["seasons"]
            assert season["total"] == group["total"] == 2
            for state in ("available", "missing", "unknown"):
                params = ({"anime_filter": "dub_" + state} if legacy else
                          {"coverage_kind": "follow", "coverage_language": "en", "coverage_status": state})
                files = (await client.get("/api/media/files", params={**params, "season_id": season["season_id"]})).json()
                assert files["total"] == season[state] == group[state]


def test_inventory_only_does_not_suggest_removing_known_dialogue():
    rule = ProfileRules(name="Inventory", check_default=False, keep_languages=[])
    tracks = [track("es"), track("en", 1), track(None, 2), track("pt", 3, title="Commentary")]
    assert suggested_indices(profile_engine(rule, "account"), tracks, False) == [0, 1, 2, 3]
    requested = ProfileRules(name="Japanese", required_audio=["ja"], keep_languages=[])
    supplemental = [track("fr"), track(None, 1, language_raw="zxx")]
    assert suggested_indices(profile_engine(requested, "tv"), supplemental, False) == [0, 1]


@pytest.mark.asyncio
async def test_language_arrivals_ignore_unselected_english_and_keep_the_old_filter(catalog, monkeypatch):
    client = catalog.client
    languages = ["ja"]
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {
        "container": "Matroska", "audio_tracks": [track(code, i) for i, code in enumerate(languages)]})

    async def scan():
        catalog.source.write_bytes(" ".join(languages).encode())
        await enqueue_scan(catalog)
        result = await execute_next(catalog)
        assert result.status == "completed"
        return result

    rules = {"account": {"name": "Household", "required_audio": ["es"], "check_default": False}}
    assert (await client.put("/api/settings/viewing", json=rules)).status_code == 200
    await execute_next(catalog)
    await scan()
    languages.append("en")
    english = await scan()
    assert english.result["changes"]["english_added"] == 0
    assert event_for(english.id, english.status, english.result) is None
    languages.append("es")
    spanish = await scan()
    assert event_for(spanish.id, spanish.status, spanish.result)["audio_added"] == {"es": 1}
    rules["account"]["follow_audio"] = ["en"]
    await client.put("/api/settings/viewing", json=rules)
    await execute_next(catalog)
    languages.remove("en")
    await scan()
    languages.append("en")
    followed = await scan()
    assert followed.result["changes"]["english_added"] == 1
    assert followed.result["changes"]["audio_added"] == {"en": 1}
    url = f"/api/jobs/{followed.id}/changes"
    assert (await client.get(url + "?state=english")).json()["items"] == (
        await client.get(url + "?state=audio&language=en")).json()["items"]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["previews", "viewing", "still_busy"])
async def test_sqlite_setting_saves_during_a_background_write(catalog, monkeypatch, action):
    import asyncio
    from sqlalchemy import update
    from app.core import jobs
    from app.models.entities import InstanceSettings, UserPreference

    async with catalog.sessions() as writer:
        if writer.get_bind().dialect.name != "sqlite":
            pytest.skip("SQLite writer conflict")
        writer.add(InstanceSettings(id=1, owner_user_id=catalog.user.id))
        await writer.commit()
        await writer.execute(update(Job).values(status=Job.status))
        reserve = jobs.reserve_admission
        attempts = 0

        async def wait_for_worker(db):
            nonlocal attempts
            attempts += 1
            if attempts == 2 and action != "still_busy":
                await writer.commit()
            await reserve(db)

        monkeypatch.setattr(jobs, "reserve_admission", wait_for_worker)
        if action == "previews":
            save = catalog.client.put("/api/settings/audio-previews", json={"enabled": True})
        else:
            save = catalog.client.put("/api/settings/viewing", json={"account": {"name": "New preferences"}})
        response = await asyncio.wait_for(save, timeout=5)
        await writer.rollback()
        keys = list(await writer.scalars(select(UserPreference.key)))
        queued = list(await writer.scalars(select(Job.kind).where(Job.status == "queued")))
        if action == "still_busy":
            assert attempts == 4 and response.status_code == 503 and response.headers["Retry-After"] == "2"
            assert "No changes were saved" in response.json()["detail"]
            assert not keys and not queued
        elif action == "previews":
            assert attempts == 2 and response.status_code == 200 and response.json()["enabled"]
            assert len(keys) == 1 and not queued
        else:
            assert attempts == 2 and response.status_code == 200
            assert sorted(keys) == ["viewing_rules", "viewing_setup"] and queued == ["reevaluate"]


@pytest.mark.asyncio
@pytest.mark.parametrize("writes,scheduled", [(True, False), (True, True), (False, False)])
async def test_viewing_rule_save_cannot_silently_leave_a_running_auto_edit_scan(catalog, monkeypatch, writes, scheduled):
    from app.config import get_settings
    from app.models.entities import UserPreference

    monkeypatch.setattr(get_settings(), "media_writes_enabled", writes)
    async with catalog.sessions() as db:
        db.add(UserPreference(user_id=catalog.user.id, key="audio_preferences",
                               value='{"auto_fix_english_default_non_anime":true}'))
        scan = Job(user_id=catalog.user.id, kind="scan", status="running", payload={"scheduled":scheduled})
        db.add(scan)
        await db.commit()
    client = catalog.client
    rules = {"account": {"name": "Inventory", "required_audio": [], "check_default": False}}
    response = await client.put("/api/settings/viewing", json=rules)
    if writes and not scheduled:
        assert response.status_code == 409 and "manual scan" in response.json()["detail"]
        assert (await client.get("/api/settings")).json()["viewing_rules"] is None
        assert (await client.delete("/api/settings")).status_code == 409
        assert (await client.put("/api/settings/profiles/assign/folder/" + str(catalog.location.id),
                                 json={"profile_id": None})).status_code == 409
        async with catalog.sessions() as db:
            assert not await db.scalar(select(Job).where(Job.kind == "reevaluate"))
            (await db.get(Job, scan.id)).status = "completed"
            await db.commit()
        response = await client.put("/api/settings/viewing", json=rules)
    assert response.status_code == 200 and response.json()["viewing_rules"]["account"]["name"] == "Inventory"


def test_verified_dialogue_blocks_an_unnecessary_replacement():
    from app.core.analyzer import ANALYSIS_VERSION

    book = PolicyBook(AudioPreferences(), ViewingRules(account=ProfileRules(name="English", required_audio=["en"])))
    correction = SimpleNamespace(title=None, verified_language="en", language_raw="zxx")
    file = SimpleNamespace(file_path="/test/movie.mkv", show_id=4,
        show=SimpleNamespace(is_anime=False, media_type="movie"), source_identity=[1],
        analysis_version=ANALYSIS_VERSION, subtitle_tracks=[], audio_tracks=[
            SimpleNamespace(language_raw="jpn", verified_language=None, title=None), correction])
    with pytest.raises(Skip, match="meets"):
        proposal(file, book, False)
    correction.title = "Isolated score"
    with pytest.raises(Skip, match="conflicting"):
        proposal(file, book, False)


@pytest.mark.asyncio
async def test_loading_type_rules_does_not_read_the_whole_title_catalog(catalog, monkeypatch):
    from app.core.profiles import load_policies
    from app.core.user_settings import load_user_settings
    from sqlalchemy import event

    async with catalog.sessions() as db:
        settings = await load_user_settings(db, catalog.user.id)
        settings.viewing_rules = ViewingRules(account=ProfileRules(name="Standard"), movie=ProfileRules(name="Films"))
        queries = []
        connection = (await db.connection()).sync_connection
        def record(conn, cursor, statement, parameters, context, executemany):
            queries.append(" ".join(statement.lower().split()))
        event.listen(connection, "before_cursor_execute", record)
        try:
            book = await load_policies(db, catalog.user.id, settings)
        finally:
            event.remove(connection, "before_cursor_execute", record)
        assert not any(" from shows " in query for query in queries)
        assert book.resolve("/test.mkv", 12345, "movie").profile.name == "Films"
