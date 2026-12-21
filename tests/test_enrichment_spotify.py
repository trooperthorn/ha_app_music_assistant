"""Raw archive capture contract against a fake pinned Spotify provider, no network."""

import asyncio
import importlib.util
from copy import deepcopy
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "enrichment_spotify", Path(__file__).resolve().parents[1] / "music_assistant_lm/providers/library_enrichment/spotify.py"
)
spotify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(spotify)
PLAYLIST = "abcdefghijklmnopqrstuv"
TRACK = {"item": {"id": "one", "type": "track"}}


class MediaNotFoundError(Exception):
    pass


class Provider:
    instance_id = "spotify-instance"
    dev_session_active = True

    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [{"item": {"id": "one", "type": "track"}}]
        self.global_required = False
        self.calls = []
        self.metadata_reads = 0
        self.account = "authenticated-listener"
        self.token = "first-token"  # noqa: S105 - fake provider credential
        self.mutate = None

    async def _playlist_requires_global_token(self, playlist_id):
        assert playlist_id == PLAYLIST
        return self.global_required

    async def _set_playlist_requires_global_token(self, playlist_id):
        self.global_required = True

    async def login(self):
        return {"access_token": self.token, "global": True}

    async def login_dev(self):
        return {"access_token": self.token, "global": False}

    async def _get_data(self, endpoint, **kwargs):
        assert kwargs["auth_info"]["global"] == kwargs["use_global_session"]
        self.calls.append((endpoint, kwargs))
        if self.mutate:
            self.mutate(self, endpoint, kwargs)
        if endpoint == "me":
            return {"id": self.account}
        if endpoint.endswith("/items"):
            offset, limit = kwargs["offset"], kwargs["limit"]
            return {"items": deepcopy(self.rows[offset:offset + limit]), "offset": offset, "total": len(self.rows)}
        self.metadata_reads += 1
        return {"name": "Source", "snapshot_id": "snapshot-A", "tracks": {"total": len(self.rows)}, "owner": {"id": "different-owner"}}


def test_preview_is_fresh_metadata_only_and_uses_authenticated_account():
    provider = Provider()
    result = asyncio.run(spotify.preview_playlist(provider, PLAYLIST))
    assert result["account_id"] == "authenticated-listener"
    assert result["snapshot_id"] == "snapshot-A"
    assert result["total"] == 1
    assert result["eligible"] and not result["items_access_verified"]
    assert [call[0] for call in provider.calls] == ["me", f"playlists/{PLAYLIST}", "me"]


def test_capture_preserves_all_ordered_raw_occurrences_and_progress():
    repeated = {"track": {"id": "same", "type": "track"}}
    rows = [repeated, None, {"item": None}, {"item": {"type": "episode", "id": "ep"}},
            {"is_local": True, "track": {"id": None}}, {"track": {"id": "unavailable", "is_playable": False}}, repeated] * 9
    provider = Provider(rows)
    progress = []

    async def on_page(count):
        progress.append(count)

    result = asyncio.run(spotify.capture_playlist(provider, PLAYLIST, on_page=on_page))
    assert [row["source_payload"] for row in result["occurrences"]] == rows
    assert [row["position"] for row in result["occurrences"]] == list(range(len(rows)))
    assert [row["state"] for row in result["occurrences"][:7]] == ["track", "null", "null", "episode", "local", "unavailable", "track"]
    assert result["snapshot_before"] == result["snapshot_after"] == "snapshot-A"
    assert progress == [50, 63]
    assert len([call for call in provider.calls if call[0] == "me"]) == 2


@pytest.mark.parametrize("fault", ["gap", "total", "snapshot"])
def test_rejects_incomplete_or_mixed_version(fault):
    provider = Provider([TRACK] * 51)
    original = provider._get_data

    async def broken(endpoint, **kwargs):
        result = await original(endpoint, **kwargs)
        if endpoint.endswith("/items"):
            if fault == "gap":
                result["offset"] += 1
            if fault == "total":
                result["total"] += 1
        elif fault == "snapshot" and provider.metadata_reads == 2:
            result["snapshot_id"] = "snapshot-B"
        return result

    provider._get_data = broken
    with pytest.raises(spotify.SpotifyCaptureError):
        asyncio.run(spotify.capture_playlist(provider, PLAYLIST))


@pytest.mark.parametrize("fault", ["account", "session", "token-account"])
def test_rejects_account_or_session_drift(fault):
    provider = Provider([TRACK] * 51)

    def mutate(instance, endpoint, kwargs):
        if endpoint.endswith("/items") and kwargs["offset"] == 0:
            if fault == "session":
                instance.dev_session_active = False
            else:
                instance.account = "another-account"
                if fault == "token-account":
                    instance.token = "second-token"  # noqa: S105 - fake provider credential

    provider.mutate = mutate
    with pytest.raises(spotify.SpotifyCaptureError):
        asyncio.run(spotify.capture_playlist(provider, PLAYLIST))


def test_item_access_fallback_restarts_entire_capture_in_global_session():
    provider = Provider()

    def mutate(instance, endpoint, kwargs):
        if endpoint.endswith("/items") and not kwargs["use_global_session"]:
            raise MediaNotFoundError()

    provider.mutate = mutate
    result = asyncio.run(spotify.capture_playlist(provider, PLAYLIST))
    assert [row["source_payload"] for row in result["occurrences"]] == provider.rows
    assert provider.global_required
    assert provider.metadata_reads == 3  # dev before; global before and after


@pytest.mark.parametrize("withheld", [{}, {"item": None}, None])
def test_entries_without_their_tracks_restart_the_capture_in_global_session(withheld):
    """Spotify lists the entries of a playlist the user does not own, but leaves the tracks out."""
    provider = Provider([{"item": {"id": str(n), "type": "track"}} for n in range(60)])
    original = provider._get_data

    async def developer_view(endpoint, **kwargs):
        result = await original(endpoint, **kwargs)
        if endpoint.endswith("/items") and not kwargs["use_global_session"]:
            result["items"] = [withheld] * len(result["items"])
        return result

    provider._get_data = developer_view
    result = asyncio.run(spotify.capture_playlist(provider, PLAYLIST))
    assert {row["state"] for row in result["occurrences"]} == {"track"}
    assert len(result["occurrences"]) == 60
    assert provider.global_required


def test_metadata_without_items_is_read_again_in_global_session():
    provider = Provider()
    original = provider._get_data

    async def developer_view(endpoint, **kwargs):
        result = await original(endpoint, **kwargs)
        if endpoint == f"playlists/{PLAYLIST}" and not kwargs["use_global_session"]:
            del result["tracks"]
        return result

    provider._get_data = developer_view
    assert asyncio.run(spotify.preview_playlist(provider, PLAYLIST))["total"] == 1
    assert not provider.global_required  # a preview still writes nothing
    assert len(asyncio.run(spotify.capture_playlist(provider, PLAYLIST))["occurrences"]) == 1
    assert provider.global_required


def test_a_playlist_of_only_empty_entries_is_stored_once_the_global_session_confirms_it():
    result = asyncio.run(spotify.capture_playlist(Provider([None, {"item": None}]), PLAYLIST))
    assert [row["state"] for row in result["occurrences"]] == ["null", "null"]
    # nor is it a reason to retry when the global session is the only one there is
    provider = Provider([None])
    provider.global_required = True
    assert len(asyncio.run(spotify.capture_playlist(provider, PLAYLIST))["occurrences"]) == 1
    assert provider.metadata_reads == 2


def test_preview_fallback_does_not_write_provider_playlist_cache():
    provider = Provider()

    def mutate(instance, endpoint, kwargs):
        if endpoint.startswith("playlists/") and not kwargs["use_global_session"]:
            raise MediaNotFoundError()

    provider.mutate = mutate
    result = asyncio.run(spotify.preview_playlist(provider, PLAYLIST))
    assert result["snapshot_id"] == "snapshot-A"
    assert not provider.global_required
    assert not any(call[0].endswith("/items") for call in provider.calls)


def test_access_denied_does_not_produce_an_archive():
    provider = Provider()

    def mutate(instance, endpoint, kwargs):
        if endpoint.startswith("playlists/"):
            raise MediaNotFoundError()

    provider.mutate = mutate
    with pytest.raises(spotify.SpotifyCaptureError, match="access is denied") as error:
        asyncio.run(spotify.capture_playlist(provider, PLAYLIST))
    assert error.value.reason == "source_inaccessible"


def test_limit_rejects_before_paging_and_liked_songs_is_unsupported():
    provider = Provider([None] * 2)
    with pytest.raises(spotify.SpotifyCaptureError, match="exceeds"):
        asyncio.run(spotify.capture_playlist(provider, PLAYLIST, max_items=1))
    assert not any(call[0].endswith("/items") for call in provider.calls)
    with pytest.raises(spotify.SpotifyCaptureError, match="concrete"):
        asyncio.run(spotify.preview_playlist(provider, "liked-songs-spotify-instance"))


def test_invalid_and_restricted_entries_remain_distinct_from_null_placeholders():
    rows = ["bad-wrapper", {}, {"item": []}, {"item": {}}, {"item": {"id": 23}},
            {"item": {"id": "x", "restrictions": {"reason": "market"}}},
            {"item": {"type": "audiobook"}}, {"item": None, "track": {"id": "stale"}}]
    result = asyncio.run(spotify.capture_playlist(Provider(rows), PLAYLIST))
    entries = result["occurrences"]
    assert [row["state"] for row in entries] == ["invalid", "invalid", "invalid", "unavailable", "unavailable",
                                                "unavailable", "unsupported", "null"]
    assert [row["source_payload"] for row in entries] == rows
    assert entries[4]["source_item_id"] is None
    assert entries[-1]["source_item_id"] is None


@pytest.mark.parametrize("field,value", [("offset", False), ("total", True), ("offset", 0.0), ("total", 1.0)])
def test_rejects_noninteger_pagination_values(field, value):
    provider = Provider()
    original = provider._get_data

    async def malformed(endpoint, **kwargs):
        result = await original(endpoint, **kwargs)
        if endpoint.endswith("/items"):
            result[field] = value
        return result

    provider._get_data = malformed
    with pytest.raises(spotify.SpotifyCaptureError, match="pagination"):
        asyncio.run(spotify.capture_playlist(provider, PLAYLIST))


def test_session_change_inside_authentication_rejects_before_request():
    provider = Provider()

    async def changing_auth():
        provider.dev_session_active = False
        return {"access_token": "fake-session-value"}

    provider.login_dev = changing_auth
    with pytest.raises(spotify.SpotifyCaptureError, match="during authentication"):
        asyncio.run(spotify.preview_playlist(provider, PLAYLIST))
    assert provider.calls == []


def test_failed_developer_login_never_falls_back_to_the_global_session():
    provider = Provider()

    async def failing_login():
        provider.dev_session_active = False
        raise RuntimeError("LoginFailed")

    provider.login_dev = failing_login
    with pytest.raises(spotify.SpotifyCaptureError, match="during authentication") as error:
        asyncio.run(spotify.preview_playlist(provider, PLAYLIST))
    assert error.value.reason == "session_changed"
    assert provider.calls == []


def test_global_only_provider_authenticates_with_the_global_login():
    provider = Provider()
    provider.dev_session_active = False
    seen = []
    original = provider._get_data

    async def recording(endpoint, **kwargs):
        seen.append(kwargs["auth_info"]["global"])
        kwargs["use_global_session"] = True  # the fake's own consistency check
        return await original(endpoint, **kwargs)

    provider._get_data = recording
    asyncio.run(spotify.preview_playlist(provider, PLAYLIST))
    assert seen and all(seen)


def test_the_pinned_server_still_offers_the_hooks_and_honours_a_pinned_token():
    root = Path(__file__).resolve().parent / "fixtures"
    provider_source = (root / "spotify_provider_2_11_1.py").read_text(encoding="utf-8")
    session_source = (root / "spotify_session_2_11_1.py").read_text(encoding="utf-8")
    for hook in ("login", "login_dev", "_get_data", "_playlist_requires_global_token", "_set_playlist_requires_global_token"):
        assert f"    async def {hook}(" in provider_source
    assert "async def _get_auth_info(" not in provider_source
    # the session uses its own token only when none is passed in
    assert "        if not auth_info:\n            auth_info = await self._get_auth()\n" in session_source
    assert 'raise MediaNotFoundError(f"{endpoint} not found")' in session_source


def test_empty_playlist_is_a_complete_capture_without_item_requests():
    provider = Provider([])
    result = asyncio.run(spotify.capture_playlist(provider, PLAYLIST))
    assert result["total"] == 0 and result["occurrences"] == []
    assert provider.metadata_reads == 2
    assert not any(call[0].endswith("/items") for call in provider.calls)


def test_provider_token_refresh_for_same_account_keeps_capture_consistent():
    provider = Provider([TRACK] * 51)

    def refresh(instance, endpoint, kwargs):
        if endpoint.endswith("/items") and kwargs["offset"] == 0:
            instance.token = "rotated-fake-session"  # noqa: S105 - fake provider credential

    provider.mutate = refresh
    result = asyncio.run(spotify.capture_playlist(provider, PLAYLIST))
    assert result["account_id"] == "authenticated-listener"
    assert len(result["occurrences"]) == 51
    assert len([call for call in provider.calls if call[0] == "me"]) == 3
