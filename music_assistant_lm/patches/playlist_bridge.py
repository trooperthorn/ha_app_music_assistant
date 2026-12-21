"""
Add a plugin that archives library playlists as local .m3u files.

On the 2.10.x line this plugin also carried the fork's own playlist
migration, because ``music/playlists/migrate_playlist`` did not exist there
(the first upstream attempt, music-assistant/server PR #5926, was closed
unmerged with unresolved authorization and false-success findings). Server
2.11.0 ships the reworked upstream command (PR #5989), and the fork's
implementation was removed at the 2.11.1 pin: it was a strictly weaker copy,
and four of the server functions it called changed shape in 2.11. See
docs/playlist-bridge-vs-upstream.md for the comparison that decision rests on.

Two things remain here:

- ``playlist_bridge/archive_playlists``, the bulk copy of library playlists
  into the builtin provider. Upstream has no equivalent, so this is why the
  plugin still exists.
- ``playlist_bridge/migrate_playlist``, kept only as a forwarder to the
  upstream command, because released fork frontends call it by this name.
  It goes once the frontend calls ``music/playlists/migrate_playlist``.

Every anchor patch in this directory edits an already-installed file. This
one adds a small, self-contained **plugin provider** instead. Music Assistant
discovers providers by listing directories under its providers path at
runtime (``os.listdir(PROVIDERS_PATH)`` in ``music_assistant/mass.py``), not
through a central registry file. Adding a new provider directory is therefore
purely additive: it cannot conflict with any future upstream diff to an
existing file, unlike an anchor-based edit. This script has no anchors to
fail on; it always (re)writes the same three files (``manifest.json``,
``strings.json`` and ``__init__.py``).

Usage: ``python playlist_bridge.py [path/to/music_assistant/providers]``.
Without a path the installed providers package is located through
``importlib``.
"""

from __future__ import annotations

import sys
from pathlib import Path

DOMAIN = "playlist_bridge"

MANIFEST_JSON = """\
{
  "type": "plugin",
  "stage": "stable",
  "domain": "playlist_bridge",
  "name": "Playlist Bridge",
  "description": "Archive library playlists as local playlists in Music Assistant.",
  "codeowners": ["@trooperthorn"],
  "requirements": [],
  "documentation": "https://github.com/trooperthorn/ha_app_music_assistant/blob/main/docs/upstream-review.md",
  "multi_instance": false,
  "builtin": true,
  "icon": "archive-arrow-down"
}
"""

STRINGS_JSON = """\
{
  "manifest": {
    "description": "Archive library playlists as local playlists in Music Assistant."
  },
  "background_task": {
    "playlist_bridge_archive": "Archive playlists ({0})"
  }
}
"""

INIT_PY = '''\
"""
Archive library playlists as local .m3u playlists in the builtin provider.

Added by trooperthorn/ha_app_music_assistant (see
music_assistant_lm/patches/playlist_bridge.py for why this is a plugin
rather than a patch).

Playlist migration is the server's own ``music/playlists/migrate_playlist``
from 2.11. ``playlist_bridge/migrate_playlist`` only forwards to it, for the
fork frontends that still call the old command name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from music_assistant_models.auth import Scope
from music_assistant_models.enums import PlaylistMatchPolicy
from music_assistant_models.errors import (
    InsufficientPermissions,
    InvalidDataError,
    MusicAssistantError,
)

from music_assistant.controllers.tasks.context import (
    report_current_task_failure,
    set_current_task_report,
    update_current_task_progress_from_index,
)
from music_assistant.controllers.webserver.helpers.auth_middleware import (
    get_current_user,
    has_scope,
    set_current_user,
)
from music_assistant.models.plugin import PluginProvider

if TYPE_CHECKING:
    from collections.abc import Callable
    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType
    from music_assistant_models.background_task import BackgroundTask
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.media_items import Playlist
    from music_assistant_models.provider import ProviderManifest


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize provider(instance) with given configuration."""
    return PlaylistBridgeProvider(mass, manifest, config)


class PlaylistBridgeProvider(PluginProvider):
    """Archives library playlists locally; forwards migration to the server's own command."""

    _unregister_handles: list[Callable[[], None]]

    async def loaded_in_mass(self) -> None:
        """Register API commands after the provider is loaded."""
        self._unregister_handles = [
            self.mass.register_api_command(
                "playlist_bridge/migrate_playlist",
                self.migrate_playlist,
                required_scope=Scope.LIBRARY_WRITE,
            ),
            self.mass.register_api_command(
                "playlist_bridge/archive_playlists",
                self.archive_playlists,
                required_scope=Scope.LIBRARY_WRITE,
            ),
        ]

    async def unload(self, is_removed: bool = False) -> None:
        """Unregister API commands when the provider is unloaded."""
        for unregister in getattr(self, "_unregister_handles", []):
            unregister()

    async def migrate_playlist(
        self,
        db_playlist_id: str,
        destination_provider: str,
        match_policy: str = "same_recording",
        name: str | None = None,
    ) -> BackgroundTask:
        """
        Forward to the server's own ``music/playlists/migrate_playlist``.

        Kept because released fork frontends call this command name. All
        validation, scoping, matching and reporting are the server's.

        :param db_playlist_id: Library playlist id to migrate.
        :param destination_provider: Instance id or domain of the destination.
        :param match_policy: A ``PlaylistMatchPolicy`` value. It is honoured
            now; the fork's own migration on 2.10.x ignored it.
        :param name: Optional name for the new playlist.
        """
        try:
            policy = PlaylistMatchPolicy(match_policy)
        except ValueError:
            msg = f"{match_policy} is not a playlist match policy"
            raise InvalidDataError(msg) from None
        return await self.mass.music.playlists.migrate_playlist(
            db_playlist_id, destination_provider, name=name, match_policy=policy
        )

    async def archive_playlists(self, source_provider: str | None = None) -> BackgroundTask:
        """
        Queue copying many library playlists into the builtin provider as local .m3u files.

        This exists so a library built up on a streaming provider (with no
        local files at all) can still have a durable, offline copy of its
        playlist structure that survives independently of that provider.

        :param source_provider: Instance id or domain of a provider to
            archive from (e.g. "spotify"). None archives every eligible
            library playlist regardless of provider.

        Idempotent and resumable by design: a playlist is skipped when a
        builtin playlist with its exact name already exists, so re-running
        this command (after a partial run, a restart, or just to pick up
        newly added playlists) only archives what is not already archived.
        It does not detect renames, so renaming either the source or the
        archived copy breaks that link and the next run archives it again
        under the new name.

        The run acts as the user that asked for it: it copies the playlists
        that user may see, and the copies belong to that user.

        Matching against other providers is deliberately left off
        (``import_playlist(..., library_matching=False)``): with hundreds of
        playlists this would otherwise trigger tens of thousands of provider
        searches for no benefit, since the goal here is a local copy of the
        playlist, not a cross-provider match. Use the server's
        ``music/playlists/migrate_playlist`` when a matched copy on a specific
        destination provider is actually wanted.
        """
        if (user := get_current_user()) is None:
            raise InsufficientPermissions("Archiving playlists requires a user")
        user_id = user.user_id
        return self.mass.tasks.run_background_task(
            name=f"Archive playlists ({source_provider or 'all providers'})",
            handler=lambda: self._archive_playlists(source_provider, user_id),
            # per user: an active task with this id is handed to whoever asks for it again
            task_id=f"playlist_bridge_archive_{user_id}_{source_provider or 'all'}",
            user_id=user_id,
            translation_key="playlist_bridge_archive",
            translation_owner=self.translation_owner,
            translation_args=[source_provider or "all providers"],
            metadata={
                "task_domain": "playlist_bridge_archive",
                "source_provider": source_provider or "",
            },
            allow_retry=True,
        )

    async def _archive_playlists(self, source_provider: str | None, user_id: str) -> None:
        """Copy eligible library playlists into the builtin provider, one at a time."""
        # a task runs without a user, which the server takes for a trusted internal
        # caller that sees everything; the account may also have changed while it waited
        user = await self.mass.webserver.auth.get_user(user_id)
        if user is None or not has_scope(user, Scope.LIBRARY_WRITE):
            raise InsufficientPermissions("The user that queued this archive may no longer do so")
        set_current_user(user)
        # a single enumeration serves both the existing-names check and the
        # progress total, so a large library is only scanned once. library_items,
        # because iter_library_items does not leave out what the user may not see
        playlists: list[Playlist] = []
        while page := await self.mass.music.playlists.library_items(
            limit=500, offset=len(playlists), summary=False
        ):
            playlists.extend(page)
        total = len(playlists)
        # another member's copy is of that member's playlist, which may only share the name;
        # one without access belongs to the whole home, as every copy before 2.11 does
        existing_builtin_names = {
            item.name
            for item in playlists
            if any(mapping.provider_domain == "builtin" for mapping in item.provider_mappings)
            and (item.access is None or item.access.owner == user_id)
        }

        archived = 0
        failed: list[str] = []
        skipped_dynamic = 0
        skipped_builtin_only = 0
        skipped_provider_mismatch = 0
        skipped_already_archived = 0

        for index, playlist in enumerate(playlists):
            # a dynamic (smart) playlist has no fixed track list to export
            if playlist.is_dynamic:
                skipped_dynamic += 1
                continue
            # never archive an archive
            if all(mapping.provider_domain == "builtin" for mapping in playlist.provider_mappings):
                skipped_builtin_only += 1
                continue
            if source_provider is not None and not any(
                mapping.provider_domain == source_provider or mapping.provider_instance == source_provider
                for mapping in playlist.provider_mappings
            ):
                skipped_provider_mismatch += 1
                continue
            # the idempotency/resumability rule: a prior run already archived this name
            if playlist.name in existing_builtin_names:
                skipped_already_archived += 1
                continue

            update_current_task_progress_from_index(index, total, f"Archiving {playlist.name}")
            try:
                m3u_data = await self.mass.music.playlists.export_playlist(playlist.item_id)
                # the controller's import_playlist, not the provider's: only the
                # controller also adds the result to the library so it shows in
                # the UI. library_matching=False on purpose, see the docstring
                # on archive_playlists above.
                await self.mass.music.playlists.import_playlist(m3u_data, library_matching=False)
            except MusicAssistantError as err:
                # one bad playlist must never abort the run
                report_current_task_failure(f"{playlist.name}: {err}")
                failed.append(playlist.name)
                continue
            archived += 1

        report_lines = [
            "# Playlist archive summary",
            f"- Archived: {archived}",
            f"- Skipped (dynamic): {skipped_dynamic}",
            f"- Skipped (builtin-only): {skipped_builtin_only}",
            f"- Skipped (provider mismatch): {skipped_provider_mismatch}",
            f"- Skipped (already archived): {skipped_already_archived}",
            f"- Failed: {len(failed)}",
        ]
        if failed:
            report_lines.append("")
            report_lines.append("Failed playlists:")
            report_lines.extend(f"- {name}" for name in failed)
        set_current_task_report("\\n".join(report_lines))
'''


def locate() -> Path:
    """The installed providers package directory."""
    import importlib.util

    spec = importlib.util.find_spec("music_assistant.providers")
    if spec is None or spec.origin is None:
        raise SystemExit("music_assistant.providers is not installed")
    return Path(spec.origin).parent


def write_provider(providers_dir: Path) -> None:
    """Write the plugin's manifest, strings and module, creating its directory if needed."""
    import json

    provider_dir = providers_dir / DOMAIN
    provider_dir.mkdir(exist_ok=True)
    manifest_path = provider_dir / "manifest.json"
    strings_path = provider_dir / "strings.json"
    init_path = provider_dir / "__init__.py"
    compile(INIT_PY, str(init_path), "exec")
    json.loads(STRINGS_JSON)
    manifest_path.write_text(MANIFEST_JSON, encoding="utf-8", newline="\n")
    strings_path.write_text(STRINGS_JSON, encoding="utf-8", newline="\n")
    init_path.write_text(INIT_PY, encoding="utf-8", newline="\n")


def main(argv: list[str]) -> int:
    providers_dir = Path(argv[1]) if len(argv) > 1 else locate()
    write_provider(providers_dir)
    print(f"playlist_bridge: installed to {providers_dir / DOMAIN}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
