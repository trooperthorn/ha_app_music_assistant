# Design

## The problem

The Music Assistant server installs its frontend as the PyPI package
`music-assistant-frontend`, pinned to an exact version in the server's
`pyproject.toml`, and serves it from that package's install directory
(`music_assistant_frontend.where()`). A frontend fork therefore cannot reach
a running Music Assistant by any route except replacing that package inside
the server's environment. The official app pulls a prebuilt registry image,
so there is no hook to do that either.

## The shape

One app, `music_assistant_lm`, whose Dockerfile is:

1. `FROM ghcr.io/music-assistant/server:<SERVER_VERSION>`, the exact image the
   official app runs.
2. `uv` copied in (the final server image ships a venv without pip).
3. The fork's wheel downloaded from a GitHub release of
   `trooperthorn/HA_int_MA-UI`, checked against a pinned SHA-256, and
   installed with `--no-deps --force-reinstall` over the upstream package.
4. The server's own entrypoint, unchanged.

The build also records `SERVER_EXPECTS_FRONTEND`, the frontend version the
server release pins for itself, and prints it beside the installed fork
version. Because the install uses `--no-deps`, that expectation is otherwise
invisible once the image is built; see decisions.md for why it is recorded
rather than enforced.

Supervisor builds this image on the Home Assistant host when the app is
installed or updated (there is no `image:` key), so no registry, image
signing or multi-arch publishing is needed on this side. The cost is a few
minutes of build time on the host per update and the pull of the upstream
image.

Everything else in `music_assistant_lm/` is the upstream app definition:
`config.yaml` (with this app's own `name`, `slug`, `description`, `url` and
`version`) and `translations/en.yaml` (with this app's `music_drive`
entries kept). `apparmor.txt` is this app's own tightened profile and is
not synced; see security.md.

## Build-time edits of the server

`music_assistant_lm/patches/` holds small Python scripts that edit the
installed server in place while the image builds, one script per change,
each documenting what it changes and why. The Dockerfile runs every script
after the frontend wheel is installed.

Today there are sixteen: twelve anchor patches that rewrite exact lines in an
already-installed file, and four plugin providers that add a self-contained
new provider directory instead (see `docs/extension-points.md` for the
distinction). The two shapes fail differently, which is why they are listed
separately below.

An anchor patch is a list of exact upstream lines and their replacements. It
refuses to run when an anchor is missing or ambiguous, so a server release
that reshapes the edited module fails the image build and the sync pull
request instead of shipping without the change. Each anchor patch is a no-op
on a module it already edited.

A plugin installer has no anchors. It writes its provider directory into the
installed `music_assistant/providers/` package and fails the build only when
that package cannot be found or its own sources do not compile or parse.
A server release that reshapes an existing module cannot break it, so the
compatibility risk moves to the provider APIs it calls, which the tests and
the image build's import checks cover instead.

Anchor patches:

- `hass_source_select.py`: the Home Assistant player provider mirrors the
  wrapped entity's `source_list` as selectable player sources (which gives
  the player `select_source` on the server side), mirrors its `source` as
  `extra_attributes.hass_source`, and implements `select_source` as
  `media_player.select_source`. The fork frontend's routing view (`/flow`)
  switches receiver and amplifier zones to the Chromecast feed input with it.
- `play_source_steer.py`: a play request whose uri names a provider instance
  (`filesystem_local--xyz://track/...`) marks the queue items it produces with
  `extra_attributes.preferred_provider`, and stream resolution pins the
  item's copy on that provider (the mechanism server 2.11 uses for the copy a
  listing had for an item, which ranks ahead of local preference, the user's
  own accounts and quality), falling back to the others when it cannot serve
  the item. The pin holds against per-track quality ranking and quality
  upgrades, as the server's own pin does for an audiobook. Without it every uri resolves to the library item and the
  stream comes from the best-quality provider, so a track that is on Spotify
  and on disk streams from Spotify even from the Filesystem listing. The
  fork frontend's library manager sends such uris for a listing narrowed to
  one source.
  A caller that requires local playback prefixes a direct play uri with
  `local-only:`. A builtin M3U entry uses
  `#EXTPROV:local_only||<provider-instance>` next to the `#EXTPROV` line of its
  local copy, because the server reconstructs playlist tracks from those
  lines, so a path prefix alone is not preserved into queue loading. The
  marker stays on the track and is read where queue items are built, so it
  holds however the track is queued, also while its source is away. Both forms set
  `extra_attributes.strict_provider` on the resulting queue item. The named
  provider must be loaded, available, and non-streaming; initial selection,
  cached details, and capacity retries stay inside that instance/domain, and
  provider-match discovery is disabled. Invalid or unserviceable strict
  requests fail instead of widening to a streaming provider.
- `sendspin_opus_bitrate.py`: a per-player `sendspin_opus_bitrate` setting
  (bits per second, 0 for the encoder default) for Sendspin players. It
  edits aiosendspin as well as the server: the Opus encoder applies the
  `bit_rate` codec option it already accepts, the player role passes the
  option to the transformer pool and the stream requirements and
  re-announces the stream when it changes, and the provider exposes and
  applies the setting next to the preferred format. The fork frontend's
  web player uses it as the lower rungs of its adaptive mode and from the
  phone layout's menu. Its fixtures are pinned to the aiosendspin release
  the server pins (14.0.0 for 2.11.1). From 2.11 the setting sits next to
  the playback quality entry, which replaced the preferred format entries.
- `sendspin_availability.py`: makes a Sendspin player's availability follow
  its client. aiosendspin emits a client-level availability event when a
  client becomes occupied (for example by a solo stopped group), but it does
  not publish the server-level client update the Music Assistant provider
  listens for, and the player assumed it was always available, so an occupied
  client stayed selectable. It edits aiosendspin's client to signal that
  update on every availability change and the provider's player to read the
  client's `available` flag on refresh. Both edits are pinned to the
  aiosendspin release the server pins.
- `sendspin_cast_delay.py`: exposes the Cast receiver's 0–5000 ms
  `sendspin_static_delay` setting on its derived Sendspin player before the
  receiver connects. The pinned Cast bridge already sends the saved value as
  `syncDelay` at launch and after configuration changes, but its provisional
  role does not advertise the generic delay command, hiding the setting while
  idle. Other bridges retain capability-gated delay controls.
- `sendspin_cast_status.py`: publishes bounded Cast receiver state transitions
  (`connecting`, `connected`, `playing`, `stopped`, `error`, `disconnected`) as
  the player's `extra_attributes.sendspin_cast_state` for HTTP/ingress
  clients. From 2.11 a player serves the extra attributes of its device
  protocol only, so the state is written there, not on the Sendspin bridge. On failure it adds a bounded
  `sendspin_cast_failure` code (`device_unavailable`, `launch_timeout`,
  `launch_failed`, `receiver_error`, or `audio_unsupported`) and resolves the
  pending play request promptly. The state is removed when the bridge stops,
  except the reason a device lost its Sendspin output. It suppresses duplicate
  events and does not expose receiver log text.
- `sendspin_timing_status.py`: copies only client-reported output delay,
  startup lead, and minimum buffer values to the Sendspin protocol's attributes,
  and adds those of a Sendspin client riding on another protocol (the Cast
  receiver app) to the attributes its player publishes.
  Missing reports remain unknown, and a replacement connection clears old
  reports rather than treating a saved configuration value as an acknowledgement.
- `sendspin_discovery_status.py`: adds an admin-scoped, read-only
  `sendspin/discovery_status` command. It reports listener, advertising,
  client-discovery, manual-address validity, and connected-client status
  without returning pairing credentials or altering connections. Its
  `api_version: 1` advertises the response shape to newer frontend wheels.
  The same patch provides `sendspin/display_capabilities` at player-control
  scope; the frontend checks its `browser_display_pairing` flag before opening
  a display connection during a frontend-first release.
- `sendspin_non_audio_clients.py`: a client that negotiated no known role
  family becomes a non-audio device with no features, so it cannot be
  selected as a speaker (server 2.11 classifies artwork, color and
  controller-only clients itself; an unknown role still fell through to an
  audio player). A browser `Music Assistant Display` client is account-paired
  through the existing web pairing command and kept private to its
  authenticated session.
- `sendspin_source_status.py`: adds an admin-scoped, read-only status command
  for connected source clients, reported signal, selected destination, PCM
  activity, and the latency target (a fixed 500 ms from 2.11, where the source
  role moved into the Sendspin provider and lost its setting; the command
  names keep their `sendspin_source/` prefix). Its `api_version: 1` gates the
  frontend source controls during frontend-first releases. It does not claim an acoustic
  end-to-end latency measurement.
- `artist_bio_provenance.py`: records which provider supplied an artist's
  selected biography (`description_source`) and when Music Assistant observed
  it (`description_observed_at`), because the pinned metadata merge otherwise
  discards that. It edits the metadata model, the metadata enrichment
  controller and the artists controller. From 2.11 the server ranks whole
  metadata sources, so each artist source is stamped with its provider before
  ranking and the winner's stamp is stored; a biography edited by hand in the
  library is marked `manual` and kept across later provider refreshes. A
  refresh from a provider's item names that provider and never becomes
  `manual`.
  Biographies stored before the patch stay unattributed until the next
  metadata refresh. The timestamp is when the text was observed, not when the
  provider wrote it.
- `library_last_played.py`: adds a `last_played` field to the album, artist
  and playlist models. The server stores that time for every library item and
  sorts by it, but only the track model has the field, so the fork frontend's
  Last played column stayed empty for the others. It is the time of the last
  play by anyone in the home, as it is for a track. Full rows carry it; a
  listing's short rows say 0, as they do for a track.

Plugin providers:

- `playlist_bridge.py`: a plugin provider registering
  `playlist_bridge/archive_playlists`, which copies library playlists into
  the builtin provider as local `.m3u` files in one background task. The task
  acts as the user that started it: it copies only what that user may see, and
  the copies belong to that user under the server's default sharing. Until
  server 2.11 it also carried the fork's own playlist migration; the server
  now ships `music/playlists/migrate_playlist` itself, so
  `playlist_bridge/migrate_playlist` only forwards to that command for fork
  frontends that still call the old name. See
  [playlist-bridge-vs-upstream.md](playlist-bridge-vs-upstream.md).
- `folder_browser.py`: a plugin provider registering a
  `config/providers/browse_path` command that lists the folders in the
  server's own media storage locations, under the same scope that saves a
  provider config. Locations and listing come from the 2.11 storage
  controller, which refuses any other path, so only folders are offered that
  a Local files source accepts. Fork frontends up to v2026.12.06.1 call it
  from the Filesystem provider's setup and reconfigure flows; newer ones use
  the server's own folder entry. Originally an
  anchor patch on the providers config controller; moved to a plugin
  because the handler had no dependency on that controller (see
  `docs/decisions.md`).
- `library_trash.py`: a plugin provider registering four `music/trash/*`
  commands (`move`, `list`, `restore`, `empty`) that give the fork
  frontend's Duplicates page one reversible step past removing a library
  row. `move` renames a file of a Filesystem provider into
  `.music-assistant-trash/` at the root of that provider's folder, keeping
  its relative path; same filesystem, so no copy is made and the sync skips
  the dot folder. `restore` renames it back and refuses when the original
  path is taken again. `empty` is the only command that deletes anything.
  Every path is checked with the server's own `is_safe_path` against the
  provider's folder, the provider must have a `base_path` (the Filesystem
  family), and the commands carry the scope that already guards provider
  mappings (`LIBRARY_MANAGE`). The server itself never touches files on
  disk. Originally an anchor patch on the music controller; moved to a
  plugin because the handlers had no dependency on that controller beyond
  `self.logger` and `self.mass.get_provider`, both available on the base
  `Provider` class (see `docs/decisions.md`). This retires the last anchor
  patch on `controllers/music/controller.py`.
- `library_enrichment.py`: installs the archive and enrichment provider with
  versioned captures, iTunes import, match review, playback policy, and
  recovery commands. Its data store and operations remain separate from the
  bulk playlist migration/export plugin.

`tests/test_patches.py` applies each script to a copy of the upstream modules
kept under `tests/fixtures/` and pins the copies to the server version in the
Dockerfile, so a server bump is the moment the fixtures and the anchors are
re-checked.

## The music drive

`music_drive` (an app option of schema type `device(subsystem=block)`, a
drop-down of the host's partitions) names a drive that holds music.
Supervisor binds the host's `/dev` into every app and grants access to the
chosen partition through a cgroup rule, and the app's AppArmor profile
(upstream's, needed for the SMB provider's own in-container mounts)
already permits `mount` and `umount` with `SYS_ADMIN`. So the drive is
mounted inside this container only, natively through the host kernel's
driver (HAOS ships exFAT, NTFS, FAT, ext4, btrfs and xfs as modules, loaded
by the kernel on the first mount), with no re-export and no other app
seeing it.

`rootfs/usr/local/bin/mass_with_drive.py` is the image's entrypoint. With
no drive configured it hands over to the server image's own entrypoint
unchanged. With one it waits for the node, reads the filesystem type and
label from the superblock, mounts the partition at `/music/<label>`
(`nosuid,nodev,noexec,relatime`, plus `umask=000,iocharset=utf8` for
filesystems without ownership), runs the server entrypoint as a child,
forwards the stop signal, and unmounts after the server exits. A mount
failure or a missing drive is logged and the server starts without it. A
Filesystem provider is meant to point at a folder under the mount, so an
unmounted drive makes the provider unavailable instead of presenting an
empty library that would mark every track missing.

Nothing writes to the drive on its own. An exFAT volume gets a read-only
check at every start; one that was not cleanly ejected is mounted read-only
and the log says so. Writes happen only through `music_drive_task`, one
task per start, each reporting under `/share/music-drive-backup/<label>`:
`backup` (rsync copy plus independent source/destination SHA-256 snapshots,
published only when the source stayed stable and the copy matches, with the prior
set retained for crash recovery during promotion), `verify` (the drive
against the manifest, a report of missing, changed and new files),
`restore` (the reported files copied back from the backup) and `repair`
(the exFAT check with repair, run before the mount and refused without a
valid completed recovery set, so a verified backup always precedes it). The wrapper is tested in
`tests/test_drive_wrapper.py` with the host commands stubbed.

## Two upstreams and one fork

`scripts/sync_upstream.py` reads three things and writes the pins:

- `music-assistant/server`: latest non-prerelease `X.Y.Z` release tag.
- `trooperthorn/HA_int_MA-UI`: latest `vYYYY.MM.DD.N` release, its wheel and
  its `SHA256SUMS` line (the digest is computed from the wheel if the sums
  file is absent).
- `music-assistant/home-assistant-addon` `music_assistant/`: config,
  AppArmor and translations, merged so this app's own keys win.

The fork publishes that wheel with its `publish-fork.yml` workflow on every
merge to its `main`.

## Versioning

The app version is CalVer `YYYY.MM.DD.N` in `config.yaml`, written only by
`scripts/set_version.py` and validated by `build_release_artifacts.py`
(the shared release scripts). The upstream server version and the frontend
release are Dockerfile arguments and appear in the app changelog, not in the
app version.
