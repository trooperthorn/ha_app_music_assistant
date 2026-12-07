# Security

## Privileges

Most keys are synced from the official Music Assistant app's `config.yaml`,
so `host_network`, `homeassistant_api`, `auth_api`, the `SYS_ADMIN` and
`DAC_READ_SEARCH` capabilities, audio, `media:rw`, `ssl:ro` and ingress on
8094 are inherited from upstream rather than chosen here. This repository
adds `share:rw` (the drive backup task writes there), `udev` (read-only
access to the host's device database, for the drive's label and type) and
an optional `music_drive` device option through which Supervisor grants one
partition to the container. Protection mode stays on; `full_access` is not
used. See "The music drive" in design.md for what the wrapper does and does
not do with the drive, in particular that it never writes without an
explicit one-off task.

`kernel_modules` was dropped. Nothing in the image calls `modprobe` or
`insmod` (the wrapper runs only `blkid`, `fsck.exfat`, `mount`, `umount`
and `rsync`), and a `mount -t exfat|ntfs3|...` of a filesystem type the
host has not loaded yet is resolved by the host kernel's own module
request, not by the container, so the module mapping and `SYS_MODULE`
bought nothing.

### AppArmor

`apparmor.txt` is this app's own profile, `music_assistant_lm`, and
`sync_upstream.py` no longer overwrites it. It replaces upstream's blanket
`file`, `mount` and `/dev/* mrwkl` rules with explicit paths: read and
execute on the image (`/usr`, `/bin`, `/lib`, `/app`, ...), read-write on
`/data`, `/media`, `/share`, `/music` and scratch space, read-only on
`/ssl`, the audio nodes under `/dev/snd`, and the block device nodes a
granted partition can appear as (`/dev/sd*`, `/dev/nvme*n*p*`,
`/dev/mmcblk*p*`). Mounting is scoped to local filesystem types onto
`/music/**` (the drive) and `cifs`/`nfs` onto `/tmp/**` (upstream's network
share providers). If the server logs a permission error after an update,
add `complain` to the profile flags, reproduce, and read
`journalctl _TRANSPORT="audit" -g 'apparmor="ALLOWED"'` for the missing rule.

### Rating

Supervisor starts every app at 5 (docs/apps/security.md):

| Factor | Change | Running |
| --- | --- | --- |
| Base | | 5 |
| `ingress: true` (supersedes `auth_api`) | +2 | 7 |
| Custom `apparmor.txt` | +1 | 8 |
| `privileged: SYS_ADMIN, DAC_READ_SEARCH` (counted once) | -1 | 7 |
| `host_network: true` (inherited) | -1 | 6 |

Clamped to the 1 to 6 scale, the rating is 6. `kernel_modules` falls in the
same once-only bucket as the privileged capabilities, so dropping it does
not move the number; it removes `SYS_MODULE` and the host module mapping.
`homeassistant_api` carries no rating factor.

### Supervisor 2026.12 reduced default capabilities

Supervisor 2026.12 stops granting `NET_RAW`, `MKNOD`, `AUDIT_WRITE` and
`SETFCAP` to app containers on new installations unless the app lists them
in `privileged`, and applies that to all installations no later than
2027.05 (developer blog, "Apps will lose four default Linux capabilities",
2026-11-06). All four are accepted `privileged` values. This app requests
none of them, and `config.yaml` is unchanged: the audit of 2026-12-03 found
nothing that needs one. The reasoning is recorded in decisions.md.

The multicast plugin deprecation (developer blog, 2026-11-17) does not
apply. The app runs with `host_network: true`, and the post states that
such apps need no change.

What was read, and what it showed:

| Capability | Result | Evidence |
| --- | --- | --- |
| `NET_RAW` | Not needed | No `SOCK_RAW`, `AF_PACKET`, `IPPROTO_ICMP`, `IPPROTO_RAW`, `AF_BLUETOOTH`, scapy or icmplib under `music_assistant/` at server tags 2.10.4, 2.10.14 and 2.10.15, in `music_assistant_lm/`, or in `tests/fixtures/`. |
| `MKNOD` | Not needed | No `mknod` in this app's Dockerfile, in `mass_with_drive.py`, or in the server's `Dockerfile` and `Dockerfile.base`. The only matches are browser JavaScript in the Snapcast web client. |
| `AUDIT_WRITE` | Not needed | The server base image installs no `sshd` and no PAM stack. |
| `SETFCAP` | Not needed | No `setcap` in any Dockerfile; this app adds only `exfatprogs` and `rsync`. |

The operations that come closest to `NET_RAW`, and why they stay clear:

- MAC lookup. `music_assistant/helpers/util.py` calls `getmac` 0.9.5 for
  the player controller and the Bluesound provider. `getmac` reads
  `/proc/net/arp` and otherwise sends one ordinary UDP datagram to fill the
  neighbor table. Its `arping` method runs only when an `arping` binary is
  present, and the image installs none.
- AirPlay 2 timing. `cliairplay` binds UDP 319 and 320 for PTP. Binding a
  low port is `NET_BIND_SERVICE`, which is not one of the four.
- Plex GDM discovery sets `SO_BROADCAST` on a UDP socket, which needs no
  capability.
- mDNS and SSDP discovery (zeroconf, async-upnp-client, pyatv) use ordinary
  UDP multicast sockets.
- The drive wrapper runs `blkid`, `fsck.exfat`, `mount`, `umount` and
  `rsync`, covered by `SYS_ADMIN` and `DAC_READ_SEARCH`.

`apparmor.txt` still carries `capability net_raw,`. An AppArmor allow rule
cannot grant a capability that is outside the container's bounding set, so
the line has no effect once `NET_RAW` is dropped. It stays until the device
test below has passed, and can be removed after that.

Not verified. The audit read source; it did not run the image:

- File capabilities on binaries in the image. A binary carrying
  `cap_net_raw+ep` fails to execute once `NET_RAW` is outside the bounding
  set. No Dockerfile sets one and `iputils-ping` is not installed, so none
  is expected, but the image itself was not inspected.
- The compiled helpers (`cliairplay`, `snapserver`, `go-librespot`,
  `shairport-sync`, `ffmpeg`, and the Soloist binary the Spotify provider
  downloads at run time) were not audited at source level.

Both are settled by the device test. It has not been run.

Device test, from the 2026-11-06 post (Supervisor 2026.09.3 or newer, `ha`
CLI 5.1.0 or newer):

1. Turn on both flags, then confirm them with `ha supervisor info`:

   ```shell
   ha supervisor options \
     --feature-flag app_drop_net_raw=true \
     --feature-flag app_reduced_capabilities=true
   ```

2. Restart the app. Capabilities are fixed when the container is created,
   and a restart recreates it.
3. In the container, run `grep CapBnd /proc/1/status`. The post gives
   `00000000000405fb` for an app that requests nothing, down from the
   Docker default `00000000a80425fb`. This app keeps `SYS_ADMIN` (bit 21)
   and `DAC_READ_SEARCH` (bit 2), so the expected value is
   `00000000002405ff`. That figure is derived by arithmetic, not quoted
   from the post. What matters is that bits 13 (`NET_RAW`), 27 (`MKNOD`),
   29 (`AUDIT_WRITE`) and 31 (`SETFCAP`) are clear.
4. List file capabilities. The post uses `getcap -r /`; if `getcap` is not
   in the image, this prints every file under `/usr` that carries one:

   ```shell
   python3 -c "import os
   for d, _, fs in os.walk('/usr'):
       for f in fs:
           p = os.path.join(d, f)
           try:
               os.getxattr(p, 'security.capability'); print(p)
           except OSError:
               pass"
   ```

   No output is the expected result.
5. Exercise each of these and watch the app log for
   `Operation not permitted`:
   - AirPlay: discovery, playback, and an AirPlay 2 multi-room group
   - AirPlay receiver
   - Chromecast, and a Chromecast behind the Sendspin bridge
   - Snapcast
   - Spotify Connect
   - Sonos and Sonos S1
   - DLNA
   - Bluesound: add a player, which runs the MAC lookup
   - Plex Connect
   - an SMB or NFS share in the Filesystem provider
   - the music drive mount and one backup task
6. An `Operation not permitted` line is a starting point, not proof.
   Confirm which capability the failing call needs before adding anything
   to `privileged`.
7. To go back, set both flags to `false` and restart the app.

## What is verified

- Both base images are pinned by digest as well as version tag
  (`ghcr.io/music-assistant/server:<version>@sha256:...`, and the same for
  `ghcr.io/astral-sh/uv`), so the bytes are fixed rather than merely named.
  A tag is mutable: the same version can be re-published and every rebuild
  would then ship different content with nothing to show for it. The pins
  are multi-arch index digests, so amd64 and aarch64 resolve from one value,
  and `sync_upstream.py` re-resolves them on every run — an upstream re-push
  surfaces as a digest change in the sync PR instead of a silent swap.
- The fork wheel is downloaded from a GitHub release of
  `trooperthorn/HA_int_MA-UI` and checked against the SHA-256 pinned in the
  Dockerfile before `uv pip install`. The sync script writes that pin from
  the sha256 of the bytes it downloaded, only after
  `gh attestation verify` confirms the wheel was built by the fork's
  `publish-fork.yml` on `refs/heads/main` on a GitHub-hosted runner. A
  release's `SHA256SUMS` is uploaded with the same token as the wheel, so it
  is only cross-checked, never trusted on its own. A wheel that fails
  verification is not pinned: the sync warns and keeps the current wheel,
  while the server and app pins still move. Fork releases are immutable, so
  a published wheel cannot be swapped afterwards.
- Every workflow runs with `contents: read` unless a job needs more, and
  every action is pinned to a commit SHA.

## What is not

- Vulnerabilities inside the upstream image (Debian packages, Python
  dependencies, the server itself). `security.yml` reports them; fixing
  them is upstream's release, which this repository follows automatically.
- The provenance of what the upstream server itself depends on. Released
  server tags `2.10.2` and `2.10.3` both carry
  `aiolibdatachannel @ git+https://github.com/music-assistant/aiolibdatachannel@feat/certpem-testdrive`
  — a dependency on a mutable branch rather than a tag or commit, marked
  "TEMPORARY" in upstream's own comment. It is the WebRTC peer behind Remote
  Access, and the frontend pins its DTLS certificate fingerprint. Nothing
  here can fix that; the digest pin above is the mitigation, because it
  fixes which build of it this app ships and makes any change visible.
- The frontend fork's own supply chain (its `pnpm` lockfile and build); see
  that repository's workflows.

## Data written to the app's `/data`

The server generates a persistent WebRTC DTLS keypair
(`webrtc_certificate.pem`, `webrtc_private_key.pem`, ten-year validity,
unencrypted PKCS8) on **every** start, whether or not Remote Access is
enabled, because the Remote ID is derived from it. The server writes the key
`0600`, but file mode is not a boundary inside a backup archive, so
`webrtc_private_key.pem` is listed in `backup_exclude`. If Remote Access is
ever enabled on an instance whose backups have been shared, delete both PEMs
first so a fresh identity is minted.
