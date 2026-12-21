"""Pure-function tests for scripts/sync_upstream.py (no network)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import sync_upstream as sync  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

DOCKERFILE = 'ARG SERVER_VERSION="2.10.3"\nFROM x\nARG FRONTEND_RELEASE=""\nARG FRONTEND_WHEEL=""\nARG FRONTEND_SHA256=""\n'


def test_set_and_read_args_round_trip() -> None:
    updated = sync.set_args(DOCKERFILE, {"SERVER_VERSION": "2.11.0", "FRONTEND_WHEEL": "a.whl"})
    assert sync.read_args(updated) == {
        "SERVER_VERSION": "2.11.0",
        "FRONTEND_RELEASE": "",
        "FRONTEND_WHEEL": "a.whl",
        "FRONTEND_SHA256": "",
    }


def test_set_args_refuses_a_missing_argument() -> None:
    with pytest.raises(RuntimeError):
        sync.set_args(DOCKERFILE, {"NOPE": "1"})


def test_merge_config_keeps_own_keys_and_follows_upstream() -> None:
    ours = (
        "# header\n"
        "name: Ours\n"
        'version: "2026.09.12.1"\n'
        "slug: music_assistant_lm\n"
        "description: d\n"
        "url: u\n"
        "arch:\n  - amd64\n"
        "host_network: true\n"
    )
    upstream = (
        "name: Music Assistant\n"
        "version: 2.10.3\n"
        "slug: music_assistant\n"
        "image: ghcr.io/x\n"
        "arch:\n  - amd64\n  - aarch64\n"
        "host_network: true\n"
        "ingress_port: 8094\n"
    )
    merged = sync.merge_config(ours, upstream)
    assert merged.startswith("# header\n")
    assert 'version: "2026.09.12.1"' in merged
    assert "slug: music_assistant_lm" in merged
    assert "image:" not in merged
    assert "ingress_port: 8094" in merged
    assert "- aarch64" in merged
    assert sync.merge_config(merged, upstream) == merged


def test_changelog_entry_lists_every_change() -> None:
    entry = sync.changelog_entry(["a", "b"])
    assert entry.count("\n- ") == 2


def test_prepend_changelog_merges_into_todays_heading() -> None:
    today = sync.date.today().strftime("%Y-%m-%d")
    existing = f"# Changelog\n\n## {today}\n\n- first\n\n## 2020-01-01\n\n- old\n"
    merged = sync.prepend_changelog(existing, ["second"])
    assert merged.count(f"## {today}") == 1
    assert merged.index("- second") < merged.index("- first")

    older = "# Changelog\n\n## 2020-01-01\n\n- old\n"
    fresh = sync.prepend_changelog(older, ["new"])
    assert fresh.startswith(f"# Changelog\n\n## {today}\n\n- new\n\n## 2020-01-01")


def test_merge_config_appends_this_apps_backup_exclusions() -> None:
    ours = 'name: Ours\nversion: "2026.09.13.1"\nbackup_exclude:\n  - cache.db\n  - webrtc_private_key.pem\n'
    upstream = "name: Music Assistant\nbackup_exclude:\n  - cache.db\n  - collage_images/*\n"
    merged = sync.merge_config(ours, upstream)
    excluded = __import__("yaml").safe_load(merged)["backup_exclude"]
    # upstream's list wins on content and order, this app's entry is appended
    assert excluded == ["cache.db", "collage_images/*", "webrtc_private_key.pem"]
    # and a second pass over the result does not duplicate it
    assert sync.merge_config(merged, upstream) == merged


def test_merge_config_keeps_the_drive_option_and_privileges() -> None:
    upstream = (
        "name: Music Assistant\nslug: music_assistant\nmap:\n- media:rw\n"
        "options:\n  log_level: info\nschema:\n  log_level: list(debug|info)\n"
    )
    ours = 'name: Ours\nslug: music_assistant_lm\nversion: "1"\n'
    merged = yaml.safe_load(sync.merge_config(ours, upstream))
    assert merged["map"] == ["media:rw", "share:rw"]
    assert merged["options"] == {"log_level": "info", "music_drive_task": "none"}
    assert merged["schema"]["music_drive"] == "device(subsystem=block)?"
    assert merged["schema"]["log_level"] == "list(debug|info)"
    assert merged["udev"] is True
    assert "kernel_modules" not in merged
    # upstream's own value for a key we only default wins
    merged = yaml.safe_load(sync.merge_config(ours, upstream + "udev: false\n"))
    assert merged["udev"] is False


def test_merge_translations_keeps_the_drive_entries() -> None:
    upstream = (
        "configuration:\n  log_level:\n    name: Log Level\n    description: Upstream text\n"
        "network:\n  8095/tcp: Web port\n"
    )
    merged = yaml.safe_load(sync.merge_translations("", upstream))
    config = merged["configuration"]
    assert config["log_level"]["description"] == "Upstream text"
    assert config["music_drive"]["name"] == "Music drive"
    assert config["music_drive_task"]["name"] == "Music drive task"
    assert merged["network"] == {"8095/tcp": "Web port"}


def test_translation_extras_match_the_shipped_file() -> None:
    shipped = yaml.safe_load((ROOT / "music_assistant_lm" / "translations" / "en.yaml").read_text(encoding="utf-8"))
    for key, entry in sync.EXTRA_TRANSLATIONS.items():
        assert shipped["configuration"][key] == entry


def test_apparmor_profile_is_not_synced_and_named_for_the_slug() -> None:
    assert "apparmor.txt" not in sync.SYNCED_FILES
    profile = (ROOT / "music_assistant_lm" / "apparmor.txt").read_text(encoding="utf-8")
    assert "profile music_assistant_lm " in profile
    lines = [line.strip() for line in profile.splitlines()]
    assert "file," not in lines
    assert "mount," not in lines
    assert not any(line.startswith("/dev/* ") for line in lines)


def test_merge_config_adds_the_key_when_upstream_drops_it() -> None:
    ours = 'name: Ours\nversion: "2026.09.13.1"\n'
    upstream = "name: Music Assistant\nhost_network: true\n"
    excluded = __import__("yaml").safe_load(sync.merge_config(ours, upstream))["backup_exclude"]
    assert excluded == ["webrtc_private_key.pem"]


def test_merge_config_leaves_a_non_list_upstream_value_alone() -> None:
    ours = 'name: Ours\nversion: "2026.09.13.1"\n'
    upstream = "name: Music Assistant\nbackup_exclude: false\n"
    assert __import__("yaml").safe_load(sync.merge_config(ours, upstream))["backup_exclude"] is False


@pytest.mark.parametrize("bad", ["", "sha256:short", "nope", "SHA256:" + "a" * 64])
def test_digest_pattern_rejects_malformed_values(bad: str) -> None:
    assert not sync.DIGEST.match(bad)


def test_digest_pattern_accepts_a_real_digest() -> None:
    assert sync.DIGEST.match("sha256:" + "0123456789abcdef" * 4)


def test_dockerfile_pins_every_base_image_by_digest() -> None:
    dockerfile = (Path(__file__).resolve().parents[1] / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    args = sync.read_args(dockerfile)
    for name in ("SERVER_DIGEST", "UV_DIGEST"):
        assert sync.DIGEST.match(args[name]), f"{name} is not a sha256 digest"
    # every image reference carries its digest argument, not just the tag
    assert "FROM ghcr.io/music-assistant/server:${SERVER_VERSION}@${SERVER_DIGEST}" in dockerfile
    # BuildKit refuses variable expansion in COPY --from, so uv is named as a
    # stage and the pin lives on that stage's FROM
    assert "FROM ghcr.io/astral-sh/uv:${UV_VERSION}@${UV_DIGEST} AS uv" in dockerfile
    assert "COPY --from=uv " in dockerfile
    # and no image is reached by a bare tag anywhere in the file
    for line in dockerfile.splitlines():
        if line.startswith("FROM ") and "@${" not in line:
            raise AssertionError(f"unpinned image reference: {line}")


def test_server_frontend_pin_extracts_the_version(monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = 'dependencies = [\n  "aiohttp==3.14.3",\n  "music-assistant-frontend==2.17.297",\n]\n'
    monkeypatch.setattr(sync, "fetch", lambda url, **kw: pyproject)
    assert sync.server_frontend_pin("2.10.3") == "2.17.297"


def test_server_frontend_pin_reads_the_release_wheel_url(monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = (
        'dependencies = [\n  "music-assistant-frontend @ https://github.com/music-assistant/frontend/releases/'
        'download/2.17.405.post1/music_assistant_frontend-2.17.405.post1-py3-none-any.whl#sha256=dd8b",\n]\n'
    )
    monkeypatch.setattr(sync, "fetch", lambda url, **kw: pyproject)
    assert sync.server_frontend_pin("2.11.1") == "2.17.405.post1"


def test_latest_release_uses_version_order_not_github_creation_order(monkeypatch: pytest.MonkeyPatch) -> None:
    releases = [
        {"tag_name": "v2026.09.20.9", "draft": False, "prerelease": False},
        {"tag_name": "v2026.09.20.11", "draft": False, "prerelease": False},
        {"tag_name": "v2026.09.20.12", "draft": True, "prerelease": False},
        {"tag_name": "not-a-release", "draft": False, "prerelease": False},
    ]
    monkeypatch.setattr(sync, "fetch", lambda url, **kw: json.dumps(releases))
    assert sync.latest_release("owner/repo", sync.FORK_TAG.match)["tag_name"] == "v2026.09.20.11"


def test_server_frontend_pin_is_empty_when_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "fetch", lambda url, **kw: 'dependencies = ["aiohttp==3.14.3"]\n')
    assert sync.server_frontend_pin("2.10.3") == ""


def test_server_frontend_pin_ignores_a_non_version_specifier(monkeypatch: pytest.MonkeyPatch) -> None:
    # a git or url form carries no version to record, and must not half-match
    pyproject = 'dependencies = ["music-assistant-frontend @ git+https://example.invalid/x"]\n'
    monkeypatch.setattr(sync, "fetch", lambda url, **kw: pyproject)
    assert sync.server_frontend_pin("2.10.3") == ""


def test_dockerfile_records_what_the_server_expects() -> None:
    dockerfile = (Path(__file__).resolve().parents[1] / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    recorded = sync.read_args(dockerfile)["SERVER_EXPECTS_FRONTEND"]
    assert re.match(r"^[0-9]+\.[0-9]+\.[0-9]+(\.post[0-9]+)?$", recorded), recorded


WHEEL_BYTES = b"wheel bytes"
WHEEL_SHA = __import__("hashlib").sha256(WHEEL_BYTES).hexdigest()
WHEEL_NAME = "music_assistant_frontend-2026.12.6.1-py3-none-any.whl"


def _frontend_release(sums: str | None = None) -> dict:
    assets = [{"name": WHEEL_NAME, "browser_download_url": "https://example.invalid/wheel"}]
    if sums is not None:
        assets.append({"name": "SHA256SUMS", "browser_download_url": "https://example.invalid/sums"})
    return {"tag_name": "v2026.12.06.1", "assets": assets, "_sums": sums}


def _serve(monkeypatch: pytest.MonkeyPatch, release: dict) -> None:
    def fake_fetch(url: str, *, binary: bool = False):
        if url.endswith("/wheel"):
            return WHEEL_BYTES
        return release["_sums"]

    monkeypatch.setattr(sync, "fetch", fake_fetch)


def test_frontend_pin_verifies_the_downloaded_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    release = _frontend_release(f"{WHEEL_SHA}  {WHEEL_NAME}\n")
    _serve(monkeypatch, release)
    seen: list[tuple[str, bytes]] = []
    monkeypatch.setattr(sync, "verify_attestation", lambda name, data: seen.append((name, data)))

    pin = sync.frontend_pin(release)

    assert pin == {
        "FRONTEND_RELEASE": "v2026.12.06.1",
        "FRONTEND_WHEEL": WHEEL_NAME,
        "FRONTEND_SHA256": WHEEL_SHA,
    }
    assert seen == [(WHEEL_NAME, WHEEL_BYTES)]


def test_frontend_pin_refuses_an_unattested_wheel(monkeypatch: pytest.MonkeyPatch) -> None:
    release = _frontend_release()
    _serve(monkeypatch, release)

    def reject(name: str, data: bytes) -> None:
        raise sync.AttestationError("no attestations found")

    monkeypatch.setattr(sync, "verify_attestation", reject)

    with pytest.raises(sync.AttestationError):
        sync.frontend_pin(release)


def test_frontend_pin_refuses_a_checksum_that_disagrees(monkeypatch: pytest.MonkeyPatch) -> None:
    release = _frontend_release(f"{'0' * 64}  {WHEEL_NAME}\n")
    _serve(monkeypatch, release)
    monkeypatch.setattr(sync, "verify_attestation", lambda name, data: None)

    with pytest.raises(RuntimeError, match="SHA256SUMS lists"):
        sync.frontend_pin(release)


def test_verify_attestation_pins_the_signer_and_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(sync.shutil, "which", lambda name: "gh")
    monkeypatch.setattr(sync.subprocess, "run", lambda argv, **kw: calls.append(argv) or Done())

    sync.verify_attestation(WHEEL_NAME, WHEEL_BYTES)

    argv = calls[0]
    assert argv[:3] == ["gh", "attestation", "verify"]
    assert argv[argv.index("--repo") + 1] == "trooperthorn/HA_int_MA-UI"
    assert argv[argv.index("--signer-workflow") + 1] == (
        "trooperthorn/HA_int_MA-UI/.github/workflows/publish-fork.yml"
    )
    assert argv[argv.index("--source-ref") + 1] == "refs/heads/main"
    assert "--deny-self-hosted-runners" in argv


def test_verify_attestation_raises_when_gh_rejects(monkeypatch: pytest.MonkeyPatch) -> None:
    class Failed:
        returncode = 1
        stdout = ""
        stderr = "Error: no attestations found for subject"

    monkeypatch.setattr(sync.shutil, "which", lambda name: "gh")
    monkeypatch.setattr(sync.subprocess, "run", lambda argv, **kw: Failed())

    with pytest.raises(sync.AttestationError, match="no attestations found"):
        sync.verify_attestation(WHEEL_NAME, WHEEL_BYTES)


def test_verify_attestation_fails_closed_without_gh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync.shutil, "which", lambda name: None)

    with pytest.raises(sync.AttestationError, match="gh CLI"):
        sync.verify_attestation(WHEEL_NAME, WHEEL_BYTES)
