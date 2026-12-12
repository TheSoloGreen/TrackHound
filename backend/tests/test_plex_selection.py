"""No user-supplied hostnames, unowned folders or cross-server merges."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.api import plex
from app.api.auth import get_current_user
from app.core.plex_connector import PlexConnector
from app.models.entities import Show, User, MediaFile
from test_jobs import database, queue, enqueue_scan, execute_next
from test_tv_metadata import show


def resource(identifier, *sections):
    server = NS(machineIdentifier=identifier, library=NS(sections=lambda: list(sections)))
    return NS(clientIdentifier=identifier, name="Plex " + identifier, connect=Mock(return_value=server))


def movie(title, path):
    film = NS(ratingKey="7", title=title, media=[NS(parts=[NS(file=path)])])
    return NS(key=1, type="movie", title="Films", locations=["/plex/Films"], all=lambda: [film])


def test_explicit_server_library_mapped_path_and_episode_beat_ambiguous_relative():
    wanted = show(7, "Same", 2001, r"D:\series\Same\Season 01\E1.mkv")
    collision = show(8, "Same", 2010, "/alt/Same/Season 01/E1.mkv")
    section = NS(type="show", key=3, all=lambda: [wanted, collision])
    ignored = NS(type="show", key=4, all=Mock(side_effect=AssertionError("wrong section")))
    other, selected = resource("a"), resource("b", section, ignored)
    client = PlexConnector("synthetic", server_id="b", libraries=["3"], mappings={"D:/series": "/media"})
    client._resources = lambda: [other, selected]
    found = client.sync_show_metadata("/media/Same/Season 01/E1.mkv")
    assert found["server_id"] == "b" and found["plex_rating_key"] == "7"
    assert found["match"] == {"strategy": "mapped path", "confidence": "high"}
    assert found["episodes"][0]["number"] == 1
    assert client._mapped("D:/series2/a.mkv") == "D:/series2/a.mkv"
    assert not other.connect.called and not ignored.all.called


def test_multiple_or_missing_servers_do_not_fall_back_to_first():
    for key in (None, "absent"):
        client = PlexConnector("token", server_id=key)
        clients = [resource("one"), resource("two")]
        client._resources = lambda: clients
        with pytest.raises(ValueError):
            client._get_server()
        assert not any(r.connect.called for r in clients)


@pytest.mark.asyncio
async def test_choice_validated_and_identical_rating_keys_qualified_by_server(queue, monkeypatch):
    queue.app.include_router(plex.router, prefix="/api/settings")
    url = "/api/settings/plex"
    selection = dict(server_id="one", libraries=["1"], mappings=[dict(root="/plex/Films", location_id=queue.location.id)])
    assert (await queue.client.get(url)).status_code == 409
    queue.user.plex_token = "synthetic"
    async with queue.sessions() as db:
        (await db.get(User, queue.user.id)).plex_token = "synthetic"
        await db.commit()
    resources = [resource(key, movie("Movie " + key, "/plex/Films/movie.mkv")) for key in ("one", "two")]
    monkeypatch.setattr(PlexConnector, "_resources", lambda self: resources)
    response = await queue.client.get(url)
    assert "synthetic" not in response.text and len(response.json()["servers"]) == 2
    assert (await queue.client.get(url + "/libraries?server_id=https://invalid")).status_code == 422
    for change in ({"libraries": ["5"]}, {"server_url": "https://invalid"},
                   {"mappings": [dict(root="/plex/../Films", location_id=1)]},
                   {"mappings": [dict(root="/plex/Films", location_id=999)]},
                   {"mappings": [dict(root="/elsewhere", location_id=queue.location.id)]}):
        assert (await queue.client.put(url, json={**selection, **change})).status_code == 422
    for key in ("one", "two"):
        selection["server_id"] = key
        result = await queue.client.put(url, json=selection)
        assert result.status_code == 200, result.text
        assert (await queue.client.get(url)).json()["selection"] == selection
        await enqueue_scan(queue)
        scan = await execute_next(queue)
        assert scan.status == "completed", scan.progress
        async with queue.sessions() as db:
            file = await db.scalar(select(MediaFile))
            title = await db.get(Show, file.show_id)
            assert title.plex_server_id == key and title.plex_rating_key == "7"
            assert file.plex_match["strategy"] == "mapped path"
            if key == "one":
                first = title.id
            else:
                assert first != title.id
    queue.other.plex_token = "synthetic"
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.get(url)).json()["selection"] is None
    assert (await queue.client.put(url, json=selection)).status_code == 422


def test_diagnostics_distinguish_server_choice_from_access(monkeypatch):
    from app.api.maintenance import check_plex
    servers = [resource("a", movie("Test", "/films/test.mkv")), resource("b")]
    monkeypatch.setattr(PlexConnector, "_resources", lambda self: servers)
    assert check_plex("token", None) == (False, "Choose a Plex server")
    assert not any(server.connect.called for server in servers)
    assert check_plex("token", NS(server_id="a", libraries=["1"]))[0]
    assert "libraries" in check_plex("token", NS(server_id="a", libraries=["2"]))[1]
    servers.pop()
    assert check_plex("token", None)[0]
    servers[0].connect.side_effect = RuntimeError("private")
    assert "reach" in check_plex("token", None)[1]
    monkeypatch.setattr(PlexConnector, "servers", Mock(side_effect=ValueError("private")))
    assert "verify" in check_plex("token", None)[1]
