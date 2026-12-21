# Decisions

## Server 2.11.1, stage 1: pins, fixtures, one retirement, the small ports (2026-12-20)

2.11 is a port, not a rename. Players became protocol objects
(`SendspinBasePlayer` and `HomeAssistantPlayer` subclass `PlayerProtocol`,
their id is `protocol_id`), `providers/sendspin_source/` folded into
`providers/sendspin/sources.py`, aiosendspin went 11.0.0 -> 14.0.0, the
models 1.1.205 -> 1.1.264, and the library schema 58 -> 76. The work is
staged; this entry covers the first stage and the image does not build until
the rest lands, because an unported anchor patch fails the build by design.

Done here:

- Fixtures are the 2.11.1, aiosendspin 14.0.0 and models 1.1.264 sources.
  `sendspin_source_provider_2_10_15.py` became `sendspin_sources_2_11_1.py`.
- `sendspin_controller_switch` is retired: aiosendspin's
  `ControllerGroupRole._get_supported_commands` advertises `switch` itself. A
  test pins that against the aiosendspin fixture.
- `sendspin_cast_delay` re-anchors on `if self.supports_static_delay:` and
  recognises a Cast bridge through the Chromecast provider's bridge manager,
  as the module itself does, because `underlying_player_id` is gone.
- `sendspin_discovery_status` reads `self.server_port`; the
  `SENDSPIN_SERVER_PORT` constant was removed. The old test injected that
  name, so it would have passed against a patch that fails when called.
- `hass_source_select` targets `self.protocol_id`.
- `sendspin_non_audio_clients` shrank to what upstream still lacks: the
  unknown-role fallback and the browser display marking. Controller-only
  clients now get upstream's `CONTROLLER` type with `SET_MEMBERS`, not the
  fork's featureless display.
- `sendspin_availability` applies unchanged; `sendspin_timing_status` did too,
  but no longer had its effect (stage 4).
- `playlist_bridge` lost its migration (see
  [playlist-bridge-vs-upstream.md](playlist-bridge-vs-upstream.md)); the
  version tripwire that demanded this review is removed with it.
- The recovery verifier is pinned to 2.11.1 and schema 76. The server ID and
  Fernet key are still read from `settings.json` the same way.

`privileged` stays `[SYS_ADMIN, DAC_READ_SEARCH]`. Upstream removed both
from its stable app on 2026-12-17 ("Drop the mount privileges from the
stable app", home-assistant-addon #52) and `privileged` was a synced key, so
the sync dropped them here too. This app's drive wrapper still mounts the
music drive and runs `rsync` over it, so the two are now appended through
`EXTRA_LIST_ITEMS` and survive upstream's removal.

`SERVER_EXPECTS_FRONTEND` is 2.17.405.post1. The server now pins its
frontend as a release wheel URL, not `==`, which the sync script's pattern
did not match, so the recorded value had silently stayed at 2.17.297.

Stage 2, the same day, ported the five patches stage 1 left failing:

- `sendspin_opus_bitrate`: the server half anchors on the playback quality
  entry, which replaced the preferred format and sample rate entries. The
  bitrate entry is hidden for a bridge, as the quality entry is.
- `artist_bio_provenance`: 2.11 ranks whole metadata sources in
  `_apply_fresh_values`, which does not know the provider. Each artist source
  is stamped with `description_source` before it is ranked, the winner's
  stamp and the observation time are written with the description, and a
  `manual` biography is skipped by the selection. The method is shared with
  albums and tracks; their sources are not stamped, so nothing is attributed.
- `sendspin_cast_status`: 2.11 serves a player's `extra_attributes` from its
  device protocol only, so the state is written to the device protocol of
  the player the Cast protocol is attached to (the Cast protocol itself until
  it is attached). 2.11 already fails the waiting command on a launch
  timeout; the patch only adds the state there.
- `sendspin_source_status`: the commands register from `SendspinSources`,
  keep their `sendspin_source/` names, and report the fixed
  `TARGET_LATENCY_MS`. Source URIs carry the Sendspin provider's instance.
- `play_source_steer`: prepending the steer to `preferred_providers` would
  do nothing in 2.11, where "preferred" is the set of the user's own
  accounts and a pinned copy ranks first. The steer becomes that pin. Like
  the server's audiobook pin it switches off quality upgrades and per-track
  ranking for the item. A strict request is filtered to its provider and
  fails before the server searches other providers. A test runs the server's
  own `_sort_key` to hold the ranking assumption.

Stage 3, the same day, moved Library Enrichment to 2.11.1. Every server call
it makes was compared between the two tags; only the Spotify adapter needed
code.

- 2.11 removed `_get_auth_info`. The adapter takes the token from `login()`
  for the global session and `login_dev()` for the developer one, and still
  passes it to `_get_data` as `auth_info`. That is no longer optional: 2.11
  picks the session by throttler state and request priority and re-sends a
  failed developer request on the global session, so a request without a
  pinned token could be answered for the other account. A test reads the
  pinned `session.py` for the line that honours a passed token.
- `_get_auth_info` fell back to the global login when the developer login
  failed. `login_dev()` turns the developer session off and raises; the
  adapter reports that as a session change and captures nothing.
- No change was needed for the builtin playlist hooks (`_get_playlist_lock`,
  `_read_m3u_file`, `_write_m3u_file`), `parse_m3u`, the task controller or
  the auth context variables.
- Left as is: `mass.music.providers` now lists only the sources the bound
  user may see under 2.11's per-provider access, with no admin exception, so
  an administrator cannot archive from another user's private Spotify
  account. The plugin's own `provider_filter` checks never match now, since
  `get_user` no longer fills that field; the server's filter does the work.
- Left as is: a mirror playlist created through `import_playlist` is now
  owned by the administrator who applied it and shared with members, not
  guests. Before 2.11 playlists had no owner. The plugin's direct M3U
  rewrite does not go through 2.11's `check_edit_allowed`.

Stage 4, 2026-12-21, closed two items stages 1 to 3 had left open. Both were
checked against the modules inside the pinned server image, not only fixtures.

- `sendspin_timing_status`: a Cast bridge reports its timing on its own
  Sendspin protocol, and 2.11 publishes the device protocol's attributes
  only. `Player._extra_attributes` now adds the timing keys of the other
  attached protocols. Reading them there, rather than writing them to the
  device protocol, means they go when the bridge is detached. The client is
  also only followed once its protocol is attached, so a value the role
  already holds by then is taken over, unless it equals the role's default
  and may never have been reported.
- Local-only playlists had never worked, on 2.10 either. The marker is on the
  tracks, but the play request names only the playlist, so nothing read it;
  2.11 also leaves entries of a builtin playlist unpinned, so the best
  quality source won. It is now read in `build_queue_item`, which every
  queued track passes through. Three more defects hid behind that one:
  - The plugin wrote only the marker. The server takes the `#EXTPROV` lines
    as all of an entry's sources, so the entry had no playable copy. The
    local copy is now listed next to the marker.
  - The server writes `#EXTPROV` back with seven fields, which the plugin's
    check of the saved file did not accept, so applying a local-only policy
    always ended as "outcome uncertain". The test's stand-in for the server
    returned the text unchanged; it now returns the saved form.
  - The builtin provider swaps an entry whose source is away for its library
    item, and its startup repair replaces the sources of a bare entry. Both
    dropped the marker and brought in the streaming copies. Both now keep it.

An audit of all fork code against the 2.11.1 source, also 2026-12-21, found
six more defects. Every patch was then applied twice in the pinned image and
the patched modules imported there.

- `playlist_bridge`: 2.11 runs a background task without a user, and the
  server takes that for a trusted internal caller. Archiving therefore copied
  every member's private playlists into playlists of the whole home. The run
  now acts as the user that asked for it, checks the account again when it
  starts, lists with `library_items` (which filters by user, as
  `iter_library_items` does not) and has a task id per user. Another member's
  copy of the same name no longer counts as already archived. Reproduced and
  confirmed fixed with two accounts on the real server.
- `sendspin_cast_status`: in 2.11 a refused and an unanswered launch end in
  the helper that also handles unsupported audio, so all three were reported
  as `audio_unsupported`. It is now published only by the unsupported path.
  The state also outlived its bridge, because it moved to a protocol that
  stays; stopping the bridge removes it, except the reason that ended it.
- `artist_bio_provenance`: any overwrite counted as an edit by hand, and a
  refresh overwrites too, so a refreshed biography was marked `manual` and
  never updated again. Only a saved library item is an edit now. A biography
  marked by mistake before this cannot be told from a real edit and stays as
  it is until it is cleared or edited.
- Library Enrichment: Spotify answers a developer session without an error
  but without the items of a playlist the user does not own. The capture
  stored that as a complete, empty version. It now starts over in the global
  session, as the server does.
- `folder_browser` offered `/share` and `/music`, which the 2.11 setup of a
  Local files source refuses. It now lists the server's storage locations.

One patch is new, `library_last_played`, for the library manager's Last
played column. The models are edited rather than the listings: the row
already holds the value and is turned into the model by field name, so the
field alone is enough. It can go once upstream sends the time for more than
tracks; a test on the pinned model says so.

Still open:

- Library Enrichment has not captured from a live Spotify account on 2.11.1.
- The startup repair rewrites bare entries, so a playback playlist it has
  touched no longer matches the digest the plugin stored, and applying again
  asks to reconcile it. That is as before and applies to every policy.
- Nothing here has run on a live server. The app still pins fork frontend
  v2026.12.06.1, built on an older upstream than the 2.17.405.post1 this
  server expects; its successor is a separate pull request on the fork.

## Server 2.10.15: a rename of the 2.10.14 move, no anchor changes (2026-12-06)

2.10.15 shipped before the 2.10.14 move merged, and the sync always takes the
latest stable server, so the move goes straight to 2.10.15. Its seven
commits touch Smart Fades, SoundCloud, WiiM, WebDAV, Local files, config
migrations and provider loading. Every fixture under `tests/fixtures/` is
byte-identical (same git blob) to its source file at both tags, aiosendspin
stays at 11.0.0, the library schema stays 58, and the Spotify provider that
Library Enrichment hooks into is unchanged. The one renamed server API
(`load_provider(remove_if_unsupported=...)` -> `auto_setup`) is not called
by this app, and the fork's plugin providers keep the three-argument
`setup()` that 2.10.15 still calls for them. The fixtures were renamed
`*_2_10_15.py`, and `SUPPORTED_SERVER` and `PINNED_SERVER_VERSION` moved to
2.10.15. A new `settings.json` marker for Smart Fades leaves the server ID
and encryption key, which the recovery verifier checks, where they were.

The same sync pinned fork frontend `v2026.12.06.1`, the first release whose
build attestation `scripts/sync_upstream.py` can verify.

## NET_RAW and the other dropped defaults are not requested (2026-12-03)

Supervisor 2026.12 removes `NET_RAW`, `MKNOD`, `AUDIT_WRITE` and `SETFCAP`
from the default capability set of app containers on new installations,
and on all installations no later than 2027.05. An app that needs one has
to list it in `privileged`.

`config.yaml` keeps `privileged: [SYS_ADMIN, DAC_READ_SEARCH]` and adds
nothing. A read of the server source at tags 2.10.4 and 2.10.14, the
server's `Dockerfile` and `Dockerfile.base`, this app's Dockerfile, the
drive wrapper and the AppArmor profile found no raw or packet socket, no
`mknod`, no `setcap` and no audit-log writer. The evidence, the two things
that reading source cannot settle, and the device test are in security.md
under "Supervisor 2026.12 reduced default capabilities". The device test
has not been run.

Upstream agrees for now: `music_assistant/config.yaml` in
`music-assistant/home-assistant-addon` at version 2.10.15 (2026-12-02)
and the beta manifest at 2.11.0b14 both list only `SYS_ADMIN` and
`DAC_READ_SEARCH`. `privileged` is a synced key, so if upstream adds
`NET_RAW` later it arrives in a sync pull request, where it should be read
against this entry instead of merged on sight.

Requesting `NET_RAW` as a precaution was rejected. It is the capability
the change exists to remove, because it lets a compromised app open raw
and packet sockets on the host network this app already shares.

Revisit when any of these happens: the device test logs
`Operation not permitted` from a call that is confirmed to need one of the
four; the server image gains an `arping` binary (`getmac` would then
prefer it over the neighbor table); a provider starts opening `SOCK_RAW`
or `AF_PACKET`; or upstream adds one of the four to its manifest.

## Server 2.10.14 compat: aiosendspin 11, anchor moves, one patch retired (2026-12-01)

Every scheduled `Sync upstream` run since the 2.10.5 release failed at
`test_the_fixture_matches_the_pinned_server_release`, so the app stayed on
server 2.10.4 and fork frontend `v2026.09.23.2` while newer wheels piled up.
Moving to 2.10.14 (the latest stable; 2.11 is still beta and not adopted) also
moves aiosendspin from 9.1.1 to 11.0.0 (`requirements_all.txt`), so every
`*_2_10_4.py` and `*_9_1_1.py` fixture was refreshed verbatim from the 2.10.14
tag and the aiosendspin 11.0.0 wheel and renamed. Library DB schema (58) and
API schema (65) are unchanged.

Anchor changes, each re-checked for what the patch claims to do:

- `sendspin_opus_bitrate`: aiosendspin now encodes Opus from a local 16-bit
  `bit_depth`, and the Sendspin format entry gained a sample-rate entry after
  it; the bitrate entry now follows that sample-rate entry.
- `sendspin_availability`: availability moved into `set_availability`, which
  emits a client-level `ClientAvailabilityChangedEvent` that the MA player does
  not handle. The patch signals the server-level client update there instead.
- `sendspin_cast_delay`: the delay gate is now `_OUTPUT_DELAY_COMMANDS`.
- `sendspin_cast_status`: the controller gained `on_cast_synced`, the launch
  path clears `_cast_app_connected`; the new "receiver refused the launch"
  path now also publishes `launch_failed`.
- `sendspin_timing_status`: `StaticDelayChangedEvent` is now
  `OutputDelayChangedEvent(output_delay_ms=...)`.
- `sendspin_controller_switch`: only the comment after the command list moved.
  aiosendspin's controller group role advertises `switch` itself, so this
  patch is a candidate for retirement.
- `play_source_steer`: the resolve loop is wrapped in
  `async with play_request_deadline(...)`; the four loop anchors moved one
  indent level, logic unchanged. The six `streams/audio.py` anchors held.

`sendspin_output_delay_compat` was retired, not ported: aiosendspin 11.0.0 and
server 2.10.14 ship everything it backported (see
[Sendspin output delay wire compatibility](sendspin-wire-compatibility.md)).
Its test now asserts the same behavior against the unpatched modules.

`SUPPORTED_SERVER` (Library Enrichment) and `PINNED_SERVER_VERSION`
(`scripts/recovery_set.py`) moved to 2.10.14 after a review of every server
symbol, Spotify private hook, table and settings key they use: all present and
unchanged in meaning. Recovery sets created under 2.10.4 no longer verify with
the current script; use the script from an earlier commit for those.

## Server 2.10.4 compat: fixtures carried a latent bare-except bug (2026-09-19)

`Sync upstream pins (#45)` moved `SERVER_VERSION` from 2.10.3 to 2.10.4
without refreshing `tests/fixtures/*_2_10_3.py` or re-running
`tests/test_patches.py`, so `test_the_fixture_matches_the_pinned_server_release`
started failing (it asserts the Dockerfile pin) and the fixture stopped
matching what the app actually ships.

Refreshing the fixtures from the real `music-assistant/server` tag `2.10.4`
(fetched from `raw.githubusercontent.com`) showed only one file actually
changed: `controllers/music/controller.py` gained a `candidate_titles` CTE
and a `TRACK_RECONCILIATION_MAX_TITLE_ROWS` bound parameter in the duplicate
track query, to keep the self-join's pairing bounded per title instead of
scanning every track pair. `config/providers.py`, `player_queues/queue_loader.py`,
`streams/audio.py`, `providers/hass_players/player.py` and
`providers/sendspin/player.py` are byte-identical to 2.10.3. aiosendspin
stays pinned at 9.1.1 for 2.10.4 (the server's `requirements_all.txt`
pin did not move), so the `aiosendspin_*_9_1_1.py` fixtures needed no change.

Separately, and **not caused by the version bump**: `music_controller_2_10_3.py`,
`streams_audio_2_10_3.py` and `sendspin_player_2_10_3.py` each carried several
bare multi-exception clauses (`except A, B:` instead of `except (A, B):`),
which is not valid Python 3 syntax. Checking out the commit immediately
before the sync (`Sync upstream pins (#45)`'s parent) and running the same
suite reproduces 6 of the 7 failures already, unrelated to the pin: the
`ast.parse`/`compile` calls in `test_music_trash_*`, `test_steer_*` and
`test_opus_bitrate_*` were breaking on this pre-existing syntax before the
bump too, since PR #37 first vendored `music_controller_2_10_3.py`. None of
the three affected patches (`music_trash.py`, `play_source_steer.py`,
`sendspin_opus_bitrate.py`) touch the lines in question, so their anchors
and splices were never the problem; the vendored copies themselves were
invalid syntax. Fixed by parenthesizing the exception tuples in the
refreshed fixtures (behavior unchanged, only the grouping needed for valid
Python 3), and renaming every server-pinned fixture from `*_2_10_3.py` to
`*_2_10_4.py`. Only `test_the_fixture_matches_the_pinned_server_release`'s
failure was actually caused by the version bump; the other six were a
latent gap in test coverage that the bump happened to surface at the same
time.

**Compatibility gate.** `scripts/sync_upstream.py` resolves and writes
`SERVER_VERSION`/`SERVER_DIGEST` and the upstream app config, but does not
refresh `tests/fixtures/`. The sync workflow now runs the patch fixture suite
after updating pins and before publishing its auto-merging PR. A server bump
must wait for reviewed fixtures and patch anchors when that suite fails;
frontend-only or digest-only changes continue if the current fixtures pass.

## Build on the host, no registry image (2026-09-12)

The official app pulls `ghcr.io/music-assistant/server`; this app has no
`image:` key and lets Supervisor build the Dockerfile locally. Reason: the
image is the upstream one plus a single wheel, so publishing our own
multi-arch image would duplicate upstream's registry for no gain and add
signing and storage to maintain. Cost: a few minutes of build time on the
Home Assistant host per update.

## The image vulnerability scan reports, it does not gate (2026-09-12)

The baseline gates on high and critical findings. Here the OS layer is the
upstream Debian server image, which this repository cannot patch; a gate
would only block following the very upstream release that fixes it.
`security.yml` runs the scan with `fail-build: false`.

## The app version is CalVer, the upstream versions are arguments (2026-09-12)

Home Assistant compares app versions to decide whether an update exists.
Using the upstream server version as the app version would break when only
the frontend pin moves. CalVer via the shared release scripts keeps every
release a new version; the changelog records which server and frontend each
one carries.

## Own keys in config.yaml (2026-09-12)

`name`, `version`, `slug`, `description` and `url` are this app's; every
other key follows upstream verbatim so a change in upstream privileges or
options arrives with the next sync PR, where it is visible in the diff.

## Base images are pinned by digest, not only by tag (2026-09-13)

`FROM` and `COPY --from` carry `:<version>@sha256:...`. A tag is mutable, so
pinning only the version means an upstream re-push changes every rebuild with
no diff to review. `sync_upstream.py` resolves the multi-arch index digest for
both images on every run — not only when the version moves — so a re-publish
over the same version becomes a change in its own right and lands in a sync PR.

The tags stay alongside the digests. The daemon ignores them when a digest is
present, but they keep the file readable and the changelog meaningful.

This is also the only mitigation available for upstream's `aiolibdatachannel`
branch dependency (see security.md): the digest cannot make that pin
reproducible, but it fixes which build of it this app ships.

## backup_exclude is appended to, not owned (2026-09-13)

`webrtc_private_key.pem` has to be excluded from backups, but adding
`backup_exclude` to `OWN_KEYS` would freeze the whole list and stop upstream's
future additions arriving. Instead `EXTRA_LIST_ITEMS` appends this app's
entries to the upstream list during the merge, so upstream still owns the
contents and this app only adds. The merge is idempotent and the entry is
re-added if upstream ever drops the key.

## The server's frontend pin is recorded, not enforced (2026-09-13)

The fork wheel is installed over `music-assistant-frontend` with `--no-deps`,
so the version the server pinned for itself is gone by the time the image runs
and nothing notices the two drifting apart. `sync_upstream.py` now resolves
that pin from the server release and writes it as `SERVER_EXPECTS_FRONTEND`.

It is deliberately informational. Enforcing it is not possible from here: the
fork uses CalVer and does not record which upstream frontend release it was
built from, so there is no version to compare against. What this buys is
visibility — the pair appears in the build log, and the server's expectation
moving shows up as a line in the sync PR, which is the point at which the fork
may need a rebase. Making it enforceable means the fork publishing its upstream
base alongside the wheel; that is work for `HA_int_MA-UI`, not here.

## Server changes ship as anchored build-time edits, not a fork (2026-09-14)

The routing view needs the Home Assistant player provider to select inputs
on receiver zones, which upstream does not do. Contributing it upstream is out
(the Open Home Foundation AI policy and this repository's own rule), and
forking the server would mean owning its release train. Instead the change is
a script under `music_assistant_lm/patches/` that rewrites exact upstream
lines in the installed module during the image build. Anchoring on exact
lines is the point: when the server release changes the module, the anchor
is gone, the build fails, and the sync pull request shows it. A `patch(1)`
file would need the tool in the image and give worse errors; a sed would
apply blindly. The unit test applies the script to a vendored copy of the
upstream module pinned to the Dockerfile's server version, so the fixture
and the script move together with every server bump.

## Playback steers to the browsed source through the same mechanism (2026-09-14)

Playing from the Filesystem listing still streamed from Spotify: the server
resolves every uri to the library item and orders the stream candidates by
quality, with the playback user's provider filter as the only preference.
That filter is an account-wide access restriction, so setting it from a
listing toggle was out, and a per-play hint has no place in the API. The
`play_source_steer.py` edit reads the provider from the uri a play request
names, keeps it on the queue items as `extra_attributes.preferred_provider`
(the field the server already uses for playback speed, so it persists with
the queue), and puts it ahead of the quality order at stream time. The
frontend only has to name the source's own item in the uri it sends.

Phase 4 adds an explicit strict form without a global or per-user setting.
Direct callers send `local-only:<provider-uri>`. Builtin M3U producers put
`#EXTPROV:local_only||<provider-instance>` immediately before the entry's
normal provider directives and path. The separate M3U form is required by
the pinned 2.10.4 load path: `parse_m3u` preserves the raw path, but builtin
playlist retrieval reconstructs the returned media item from `#EXTPROV`
mappings, so the raw prefix does not reach `queue_loader`. The sentinel
mapping does, and `queue_loader` removes it before normal resolution. Strict
mode rejects missing, unavailable, or streaming targets and restricts cached
reuse, normal candidates, and stream-capacity retry to the named non-streaming
instance/domain; it also disables cross-provider match discovery.

## Opus bitrate is a build-time edit of aiosendspin too (2026-09-14)

Network-aware playback (Music Assistant discussion 5264) has no upstream
code yet; the maintainers point at future Sendspin work. The fork frontend
builds its own adaptive mode on what exists: the server already changes a
player's codec in place through the preferred-format setting, the browser
player reports resyncs and sync error, and aiosendspin's transformer pool
already carries codec options. The only missing piece was the Opus
encoder ignoring those options and no setting to feed them, which is a
small anchored edit of a dependency inside the image, handled exactly like
the server edits. A fork of aiosendspin would mean owning its release
train for three lines. Fixtures are pinned to the aiosendspin version the
server release pins, so a server bump that moves aiosendspin re-checks
the anchors the same way.


## Migrate Playlist ships as a new provider, not a patch or a port (2026-09-19)

The fork frontend's "Migrate Playlist" dialog called
`music/playlists/migrate_playlist`, a command that does not exist upstream.
It traces to music-assistant/server PR #5926, authored by the project's own
lead maintainer but closed unmerged with several unresolved CRITICAL review
findings: an authorization bug (a migration task could end up reading from a
provider outside the calling user's permitted scope, because it resolved the
destination with `mass.get_provider(domain)`, which returns the first
globally loaded instance of a domain regardless of the caller's session) and
a false-success bug (the task reported a full migration even when a
destination provider silently dropped tracks). Porting that code would bring
both bugs into this fork.

Every other entry in `music_assistant_lm/patches/` edits an already-existing
installed file at an exact anchor. `playlist_bridge.py` is deliberately
different: it writes a small, self-contained plugin provider
(`music_assistant/providers/playlist_bridge/`) instead. Music Assistant
discovers providers by listing directories under its providers path at
runtime (`os.listdir(PROVIDERS_PATH)` in `mass.py`), not through a central
registry, so a new provider directory is purely additive and cannot conflict
with any future upstream diff the way an anchored edit to an existing file
can.

The plugin reuses only the parts of the upstream playlist pipeline that are
already merged and tested — `export_playlist`, `import_playlist` with
library matching (PR #3387), and the same `create_playlist`/
`add_playlist_tracks` path the frontend already uses for manual playlist
creation — and adds only the one thing genuinely missing upstream: writing
the matched tracks into the destination provider's own playlist via the
generic `MusicProvider.create_playlist`/`add_playlist_tracks` methods every
playlist-capable provider already implements. It never touches PR #5926's
matching/confidence code, so neither of its CRITICAL findings apply here:
the destination is resolved by filtering the caller's own configured
provider list (`self.mass.music.providers`) rather than a global domain
lookup, and every provider write is awaited directly in the plugin's own
background task so a real failure surfaces as this task's own failure
instead of being silently swallowed by a separately-tracked task.

`match_policy` is accepted from the existing frontend request shape but not
yet actionable: the already-merged matching pipeline this plugin calls into
does not expose a confidence knob today. Fabricating one client-side would
be dishonest about what's actually happening; this is left as a follow-up
for whenever upstream's matcher grows one.

## The PEP 758 syntax was never broken; the fixtures are restored verbatim (2026-09-19)

The "Server 2.10.4 compat" entry above concluded that the shipped server
source carried a latent bare-except bug, because `except A, B:` (without
parentheses) does not compile on the Python this repository's tooling ran
at the time. That conclusion was wrong. Music Assistant's server targets
Python 3.14 (`requires-python = ">=3.14"`, and the server's own ruff config
sets `target-version = "py314"`), and upstream deliberately adopted PEP 758
("parenthesis-free" multi-exception `except` clauses) across the codebase
in server PR #4254. `except A, B:` is valid syntax on Python 3.14 and only
invalid on 3.13 and earlier. The container this app ships runs
`python3.14`, so nothing is broken there; nothing needed fixing in the
vendored source at all.

The earlier fix parenthesized the exception tuples in
`tests/fixtures/music_controller_2_10_4.py`, `streams_audio_2_10_4.py` and
`sendspin_player_2_10_4.py`, on the false premise that upstream's own
source was invalid. Those fixtures exist to be byte-identical pinned copies
of the real upstream release, precisely so a diff against a fresh checkout
reveals genuine upstream drift; silently "fixing" them made them diverge
from upstream for no reason and would have hidden a real future change
under the same three lines. They have been restored to verbatim upstream
content from the real `music-assistant/server` tag 2.10.4.

The actual, narrower consequence for this repository is that any local
tool that parses or compiles those vendored files - this includes
`tests/test_patches.py`'s `ast.parse`/`compile` checks and the patch
scripts' own `compile()` validation - needs Python 3.14 to do it. Below
3.14, those specific tests are skipped with an explicit reason instead of
failing, so a contributor on an older local interpreter sees why, while CI
(which runs on 3.14) exercises them for real.

## `playlist_bridge` retires itself once the server pin reaches 2.11.0 (2026-09-19)

Upstream server#5989 ("cross-provider playlist migration"), authored and
merged by the project's own maintainers on 2026-09-03, registers
`music/playlists/migrate_playlist` starting in server release 2.11.0 - the
exact command name the fork frontend originally called before this
repository's `playlist_bridge` plugin took over serving it under
`playlist_bridge/migrate_playlist`. As of this writing 2.10.4 is still the
Latest stable release and 2.11.0 is nightly-only, so `playlist_bridge`
remains the only implementation available to this fork.

Because `scripts/sync_upstream.py` bumps `SERVER_VERSION` in
`music_assistant_lm/Dockerfile` automatically, nothing here would otherwise
notice the day that pin crosses into 2.11.0 and upstream's own command
becomes available. `tests/test_patches.py` carries a tripwire test next to
`test_the_fixture_matches_the_pinned_server_release` that fails as soon as
the pinned version reaches 2.11.0, with a message pointing at exactly what
to do: retire the `playlist_bridge` plugin (this includes its patch script,
Dockerfile wiring and `docs/upstream-review.md` references), and revert
`api.migratePlaylist()` in `trooperthorn/HA_int_MA-UI` back to calling
`music/playlists/migrate_playlist` directly.

The full side-by-side against upstream's merged implementation, and the
pre-decided verdict for that retirement (drop, not keep or modify), is in
[playlist-bridge-vs-upstream.md](playlist-bridge-vs-upstream.md).

## `playlist_bridge` guards ported from upstream #5989 (2026-09-19)

Upstream's merged `migrate_playlist` (server PR #5989) carries validation
this plugin initially lacked: excluding unavailable provider instances
before matching, rejecting dynamic source playlists, rejecting destinations
that are neither `builtin` nor a streaming provider, requiring
`PLAYLIST_TRACKS_EDIT` and `MediaType.TRACK` support on the destination, and
validating the destination playlist name with `is_safe_name`. All six were
verified against the real, pinned 2.10.4 server source (not just upstream's
`dev` branch) before being ported: `provider.available`,
`provider.is_streaming_provider`, `provider.supported_media_types`,
`ProviderFeature.PLAYLIST_TRACKS_EDIT`, `Playlist.is_dynamic`, and
`is_safe_name` (importable from `music_assistant.helpers.security` in
2.10.4, same as upstream's `dev`) all exist unchanged in 2.10.4. None had to
be skipped.

Upstream also validates that the *source* playlist's own provider is within
the caller's allowed, available instances, using `get_current_user()` and an
explicit `allowed_provider_instances` set built from the request's
authorization context. This plugin approximates the same intent with what
it already has: it checks whether any of the source playlist's provider
mappings are on the caller's own `self.mass.music.providers` list (already
scope-filtered for the destination check) or are `builtin`. This is not
identical to upstream's user-context-aware check and is recorded as the
plugin's weakest remaining point in
[playlist-bridge-vs-upstream.md](playlist-bridge-vs-upstream.md), rather
than presented as equivalent.

## `browse_path` moves from an anchor patch to a plugin (2026-09-19)

`browse_path.py` used to be an anchor patch: it string-replaced exact lines
in the installed `music_assistant.controllers.config.providers` module to
add a `config/providers/browse_path` command listing the folders under the
app's music roots for the fork frontend's folder picker. Reading the code
it injected made clear the anchor bought nothing: the handler had zero
`self.` references and needed nothing from that controller beyond a place
to be registered from. The anchor's only real job was delivery, and an
anchor is the fragile way to deliver something with no dependency on the
file it edits -- any upstream reshape of that module would break the build
even though the feature itself has nothing to do with the shape of that
module.

`folder_browser.py` replaces it with a plugin provider, following the same
shape `playlist_bridge.py` established: a `DOMAIN` constant, string
constants for `manifest.json`, `strings.json` and `__init__.py`, a
`locate()` that resolves the installed `music_assistant.providers` package,
a `write_provider()` that compile/json-validates before writing, and a
`main()` accepting an optional path override for tests. Music Assistant
discovers providers by listing directories under its providers path at
runtime, not through a registry, so this is purely additive and cannot
conflict with a future upstream diff the way the anchor could.

The command name (`config/providers/browse_path`) and required scope
(`Scope.CONFIG_PROVIDERS_WRITE`) carried over unchanged, so nothing
downstream had to move: `mass.register_api_command` accepts any command
string with no namespace ownership, so the fork frontend's folder picker
needed no change at all. The manifest sets `builtin: true` and
`allow_disable: false`, because this backs the Filesystem provider's
folder-picker setup flow and a user disabling it would silently break that
flow rather than fail loudly.

`register_api_command` raises `RuntimeError` if a command is already
registered, so the old anchor patch and this plugin can never both ship --
duplicate registration would fail the server at load. That same tripwire is
also what protects this plugin going forward: if a future upstream release
ever adds its own `config/providers/browse_path` command, loading this
plugin on top of it fails loudly instead of silently shadowing or
conflicting with upstream's own implementation.

This is step 1 of moving the remaining anchor-shaped-but-anchor-independent
patches to plugins; `music_trash.py`'s `library_trash` migration is next
and follows this same template.

## `music_trash` moves from an anchor patch to a plugin (2026-09-19)

`music_trash.py` was an anchor patch: it string-replaced exact lines in the
installed `music_assistant.controllers.music.controller` module to add four
`music/trash/*` commands (`move`, `list`, `restore`, `empty`) that give the
fork frontend's Duplicates page a reversible step past removing a library
row. Reading the code it injected showed the same thing `browse_path.py`
showed before it: the handlers had no real dependency on `MusicController`.
They only ever touched `self.logger` and `self.mass.get_provider`, both of
which exist on the `Provider` base class every plugin provider already
subclasses. The anchor's only job was delivery, and an anchor is the
fragile way to deliver something with no dependency on the file it edits.

`library_trash.py` replaces it with a plugin provider, following the exact
template `folder_browser.py` established (and the shape `playlist_bridge.py`
established before that): a `DOMAIN` constant, string constants for
`manifest.json`, `strings.json` and `__init__.py`, a `locate()` that
resolves the installed `music_assistant.providers` package, a
`write_provider()` that compile/json-validates before writing, and a
`main()` accepting an optional path override for tests. Music Assistant
discovers providers by listing directories under its providers path at
runtime, not through a registry, so this is purely additive and cannot
conflict with a future upstream diff the way the anchor could.

The four command names (`music/trash/move`, `music/trash/list`,
`music/trash/restore`, `music/trash/empty`) and the required scope
(`Scope.LIBRARY_MANAGE`, the same scope that already guards provider
mappings) carried over unchanged, so nothing downstream had to move:
`mass.register_api_command` accepts any command string with no namespace
ownership, so the fork frontend's Duplicates page needed no change at all.
The manifest sets `builtin: true` and `allow_disable: false`, because this
backs the Duplicates page's trash actions and a user disabling it would
silently break that flow rather than fail loudly.

`register_api_command` raises `RuntimeError` if a command is already
registered, so the old anchor patch and this plugin can never both ship;
both the anchor script and its Dockerfile `RUN` line were removed in the
same change that added the plugin.

This retires the last anchor patch on `controllers/music/controller.py`,
the single upstream file that has churned the most across server releases
so far (it is also where the retired `music_trash.py` anchor and, earlier,
several now-obsolete anchors before it, all lived). With this migration,
none of this fork's build-time edits still anchor to that file; the only
anchor patches remaining touch `hass_players/player.py`,
`controllers/player_queues/queue_loader.py` plus
`controllers/streams/audio.py`, and the `aiosendspin` package for the Opus
bitrate setting, none of which have this same anchor-with-no-real-
dependency shape, so no further plugin migrations are planned for now.

This was step 2 of 2 of moving the remaining anchor-shaped-but-anchor-
independent patches to plugins that started with `folder_browser.py`.

## Playlist import keeps the builtin destination (2026-09-19)

`TODO.md` item 3a asked whether Spotify playlist import should target a
"local playlist file on the filesystem" rather than a builtin playlist,
on the assumption that a builtin playlist is a database row. That
assumption was wrong, and the research below replaces it.

A builtin playlist already is a file on disk. `BuiltinProvider.loaded_in_mass`
sets `_playlists_dir` to `<storage_path>/playlists` and every mutation goes
through `_write_m3u_file`, which writes `<playlist_id>.m3u` there;
`get_library_playlists` enumerates the directory with `os.listdir` and treats
each `*.m3u` filename as a playlist id. This app runs the server with
`--data-dir /data`, so builtin playlists are `/data/playlists/*.m3u`, inside
the persisted volume and covered by the app backup (nothing under
`playlists/` is in `config.yaml`'s `backup_exclude`). Storing playlists as
JSON under the provider config is legacy and only read by the one-way
`_migrate_playlists` migration. Server 2.11.0b2 keeps the same layout, so
this is not a 2.10.x-only detail.

The real difference between the two destinations is what the M3U path line
holds, and what may go in it at all. Builtin writes a Music Assistant URI
(`media_item_to_playlist_item` builds it with `create_uri`) plus `#EXTMA`
carrying ISRC and MusicBrainz recording id, and `#EXTPROV` per provider
mapping. `filesystem_local.add_playlist_tracks` instead appends the provider
item id verbatim, which for that provider is a base-relative file path, with
a plain `#EXTINF` line and nothing else.

That makes the filesystem destination unusable for the case that motivated
the question. Its `add_playlist_tracks` resolves each id through
`get_track(file_path)`, so an entry can only be a track that exists as a
local file. A Spotify playlist is precisely the case where most tracks do
not, so a filesystem destination could hold only the subset already owned
locally.

The filesystem destination is also fragile in ways the builtin one is not.
A filesystem track's identity is its `relative_path` and its checksum is
only `str(int(st_mtime))`, with no content hash, so a move is seen as one
delete plus one add; `_process_deletions` then calls
`remove_item_from_library` on the old path, destroying the library row along
with its provider mappings and playlog, and cascading into album and artist
cleanup. A playlist entry that no longer resolves raises inside
`_parse_playlist_line`, is caught, logged, and skipped silently with no
placeholder. `get_playlist_tracks` caches its result for a year keyed on the
playlist file's own mtime, so moving a track does not invalidate the cached
listing. `remove_playlist_tracks` rebuilds the file from scratch as
`#EXTM3U` plus `#EXTINF` and path pairs, discarding comments, `#PLAYLIST`
and every extension tag. `create_playlist` always writes to the provider
root, and `get_playlist` forces `is_editable` false for any playlist outside
it. On the cloud and WebDAV providers `write_access` never becomes true, so
playlists there are read-only.

By contrast the builtin destination repairs itself. Matching stores ISRC and
MusicBrainz id, `_resolve_playlist_item` rebuilds from stored metadata and
falls back to a library lookup, and a scheduled pass re-enriches unresolved
or outdated entries every 24 hours. Its orphan drop is narrow: it fires only
for a path containing none of `/`, `\` or `:`, which is leftover text from a
value that once held a line break, never a track that merely failed to
match. An unmatched track therefore survives with its metadata and is
retried.

Decision: playlist import keeps the builtin destination and nothing is built
for it, because the capability the item asked for already exists. The
filesystem destination is rejected rather than deferred. Beyond the reasons
above, `playlist_bridge._resolve_destination` already refuses any
destination that is neither `builtin` nor a streaming provider, and server
2.11.0b2's own `migrate_playlist` carries the identical guard, so building a
filesystem destination would mean diverging from upstream permanently on a
decision upstream made twice.

Two genuine gaps were found while answering this, both recorded in `TODO.md`
rather than built, because each needs a product call first.

The first is portability. Both the builtin M3U files and
`music/playlists/export_playlist` emit Music Assistant URIs through the same
`media_item_to_playlist_item` and `generate_m3u` pair, so neither is readable
by an external player. That, not the destination, is what "sync to another
tool" actually needs, and it is a smaller change: rewrite path lines to real
file paths for tracks that carry a filesystem provider mapping, and report
the tracks that had to be omitted.

The second is that import matching is a fallback, not a preference.
`match_imported_playlist_tracks` only considers an entry when
`self.mass.get_provider(prov_instance)` returns nothing for the URI's own
provider, so with Spotify configured a Spotify entry is never re-resolved to
a local file. The `match_providers` argument, which this fork's frontend
already passes, filters which providers are searched once that fallback
triggers; it cannot express "prefer local even though the source provider
works". Where several providers match the same ISRC, the winner is whichever
`get_unique_providers()` yields first, which is not something this fork
controls. Closing this would suit a `playlist_bridge` command that
re-resolves a playlist after import, since that needs no server edit.

A separate SQLite database for import provenance was considered and
deferred. It is feasible and would fit the extension points: `aiosqlite` is
already a server dependency, so it would add no requirement, and
`<storage_path>/<domain>/` is the established place for provider-owned state
(the spotify, sendspin, ai_radio, smart_playlist and sonic_similarity
providers all keep files there), which also means it would land in `/data`
and be backed up. It would have to be its own file rather than a table in
`library.db`, because a failed library migration removes that database and
recreates it empty, and a user-facing action resets it too. It was deferred
because most of what it would buy already exists: unmatched entries persist
with their ISRC and MusicBrainz id and are retried every 24 hours. What it
would genuinely add is provenance, idempotent re-sync and match auditing,
which only pay for themselves if recurring incremental re-sync from a
streaming provider is wanted. Revisit it then, not before.

## Bulk playlist archival ships as a plugin command (2026-09-19)

The playlist import destination question settled on builtin (see "Playlist
import keeps the builtin destination" above), which left the real remaining
need unmet: copying a large number of streaming-provider playlists into
builtin so the playlist structure survives independently of that provider.
The motivating case is a library of roughly 400 Spotify playlists with no
local files at all, where the curation work is the thing worth preserving.

Two facts from the source decided the shape of this.

First, nothing in the server ever re-points a stored builtin playlist entry
at a provider mapping that appears later. The 24-hourly repair pass skips any
entry that already has a title, `#EXTPROV` lines and `#EXTMA`, because
`_stored_details_differ` compares only a manually set name and thumbnail and
knows nothing about provider mappings; it also unregisters itself after one
clean run. `match_imported_playlist_tracks` only considers an entry whose
provider instance is not loaded, so while the source provider is configured
it is a no-op. An archive is therefore a point-in-time copy, not a live view,
and a separate re-resolve step will be needed once local files exist.

Second, the cost is dominated by the source provider's rate limit, not by
anything local. `export_playlist` resolves a library playlist to a provider
id and pages through `get_playlist_tracks` against the live provider, so a
50-track playlist is roughly four or five HTTP calls. Spotify is throttled at
1 request per 2 seconds on Music Assistant's shared client id and 45 per 30
seconds on a user's own, so 400 playlists is roughly 45 to 55 minutes in the
first case and 15 in the second. Responses are cached for 3 hours, so a
re-run shortly after is cheap.

`playlist_bridge/archive_playlists` is therefore one background task rather
than one task per playlist. The background task controller runs at most 2
concurrent tasks by default, so queueing 400 would simply serialize behind
that limit while filling the task list and the 100-entry history. It does not
pass `priority=True`, because a bulk job must not jump ahead of interactive
work, and it adds no sleeps of its own: the provider already throttles and
honours `Retry-After` through `throttle_with_retries`. It does not
parallelize either, since the builtin provider guards all M3U file writes
with a single global lock.

Matching is deliberately off (`import_playlist(..., library_matching=False)`).
With hundreds of playlists, matching would issue tens of thousands of
provider searches to find cross-provider equivalents that the archive does
not need, since the point is a local copy of the playlist rather than a
matched one. `migrate_playlist` remains the command for a matched copy on a
chosen destination.

Idempotency is by name: a playlist is skipped when a builtin playlist with
its exact name already exists. That makes a re-run resume a partial run and
pick up newly added playlists without duplicating anything, with no new
persistent state to own. The accepted limitation is that it does not detect
renames, so renaming either the source playlist or its archived copy breaks
the link and the next run archives it again under the new name. Two source
playlists sharing one name also both get archived, the second landing under
the builtin provider's own `" (n)"` suffix. Both were preferred over adding a
mapping store, whose absence is also why the deferred SQLite sidecar stays
deferred.

The task id is deterministic (`playlist_bridge_archive_<source or all>`)
because the tasks controller returns the existing task when one with the same
id is already active, which makes a double invocation a no-op for free. Per
playlist failures call `report_current_task_failure` and continue rather than
aborting, and the run ends with a Markdown summary through
`set_current_task_report` giving archived, failed and per-reason skipped
counts.

Fixed in the same change: `_migrate_playlist` created a throwaway builtin
playlist to run the matching pipeline through and never removed it, leaking
an orphaned `.m3u` on every single call. It is now removed in a `finally`,
after the matched track ids have been read from it, so cleanup happens
whether the migration succeeded or raised. A cleanup failure is logged rather
than raised, so it can neither turn a successful migration into a failure nor
mask a real migration error. This mattered more than it looked: at 400
playlists the old behaviour would have left 400 orphans behind.

Not built yet, and the next piece of work: a command that walks an archived
playlist's entries, re-looks each up by ISRC or MusicBrainz id, and rewrites
its `#EXTPROV` lines from current library state. That is what will make local
files usable in an archived playlist, given the server never does it. It is
inert until local files exist, which is why it is not in this change.
Playback source selection itself needs nothing new: `ProviderMapping.quality`
scores a lossless local file around 60 against roughly 2 for Spotify at
320 kbps, so a local mapping becomes the primary automatically once it
exists, and the `play_source_steer` patch already lets a play request name a
different source explicitly.
