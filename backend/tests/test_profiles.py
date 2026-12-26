import pytest
from app.api.auth import get_current_user
from app.core.audio_policy import suggested_indices
from app.core.preference_engine import AudioPreferences, PreferenceEngine
from app.core.profiles import ProfileRules
from test_jobs import queue, database, execute_next, enqueue_scan
from test_reevaluation import catalog, cached_file


def test_profile_checks_and_retention():
    profile = ProfileRules(name="Original", required_audio=["jpn", "fr"], required_subtitles=["eng"],
                           default_language="ja", keep_languages=[], min_channels=6, commentary="review")
    engine = PreferenceEngine(AudioPreferences(require_english_non_anime=False), profile=profile, keep=profile.keep_languages)
    tracks = [{"index": 0, "language": "ja", "channels": 2},
              {"index": 1, "language": "en", "is_default": True},
              {"index": 2, "language": "en", "title": "commentary"},
              {"index": 3, "language": None}]
    assert suggested_indices(engine, tracks, False) == [0, 2, 3]
    assert {i.code for i in engine.evaluate_detailed(tracks)} == {
        "MISSING_AUDIO_FR", "LOW_CHANNEL_COUNT", "COMMENTARY_REVIEW", "UNKNOWN_LANGUAGE", "WRONG_DEFAULT"}


@pytest.mark.asyncio
async def test_profiles_crud_precedence_reevaluation_and_isolation(catalog):
    client = catalog.client
    api = "/api/settings/profiles"
    before = await cached_file(catalog)
    assert before.profile_snapshot is None and not before.has_issues
    assert (await client.post(api, json={"name": "test", "required_audio": ["xinvalid"]})).status_code == 422
    folder = (await client.post(api, json={"name": "Japanese", "required_audio": ["ja"],
                                         "required_subtitles": ["en"]})).json()["id"]
    title = (await client.post(api, json={"name": "English", "required_audio": ["en"]})).json()["id"]
    assign_folder = f"{api}/assign/folder/{catalog.location.id}"
    assign_title = f"{api}/assign/title/{before.show_id}"
    assert (await client.put(assign_folder, json={"profile_id": folder})).status_code == 200
    await execute_next(catalog)
    current = await cached_file(catalog)
    assert current.profile_snapshot["source"] == "folder"
    url = f"/api/media/files/{current.id}"
    assert (await client.get(url)).json()["evaluated_rule"]["profile_id"] == folder
    assert {i.code for i in current.issue_records} == {"MISSING_JAPANESE", "UNKNOWN_SUBTITLES"}
    assert (await client.put(assign_title, json={"profile_id": title})).status_code == 200
    assert (await client.get("/api/settings/evaluation")).json()["files_pending"] == 1
    pending = (await client.get(url)).json()
    assert "profile_id" not in pending["evaluated_rule"] and pending["next_rule"]["profile_id"] == title
    await execute_next(catalog)
    assert (await client.get("/api/settings/evaluation")).json()["files_current"] == 1
    assert not (await cached_file(catalog)).has_issues
    await enqueue_scan(catalog)
    await execute_next(catalog)
    assert (await cached_file(catalog)).profile_snapshot["source"] == "title"
    assert (await client.put(f"{api}/{title}", json={"name": "German", "required_audio": ["de"]})).status_code == 200
    await execute_next(catalog)
    plan = (await client.get(f"/api/media/files/{before.id}/audio-tracks/plan")).json()
    assert plan["required_languages"] == ["de"]
    assert (await cached_file(catalog)).has_issues
    catalog.app.dependency_overrides[get_current_user] = lambda: catalog.other
    assert (await client.get(api)).json() == []
    assert (await client.put(assign_title, json={"profile_id": None})).status_code == 404
    assert (await client.delete(f"{api}/{title}")).status_code == 404
    catalog.app.dependency_overrides[get_current_user] = lambda: catalog.user
    assert (await client.delete(f"{api}/{title}")).status_code == 200
    await execute_next(catalog)
    assert (await cached_file(catalog)).profile_snapshot["source"] == "folder"
    assert (await client.put(assign_folder, json={"profile_id": None})).status_code == 200
    await execute_next(catalog)
    assert (await cached_file(catalog)).profile_snapshot is None
    assert not (await cached_file(catalog)).has_issues


def test_trusted_profile_roundtrips_with_reserved_unknown_language():
    from app.core.analyzer import KNOWN_LANGUAGE_CODES
    languages = sorted(KNOWN_LANGUAGE_CODES)[:50]
    with pytest.raises(ValueError, match="49 languages"):
        ProfileRules(name="Full", keep_languages=languages)
    profile = ProfileRules(name="Max", keep_languages=languages[:49])
    assert len(profile.keep_languages) == 50
    assert ProfileRules.model_validate(profile.model_dump()) == profile
