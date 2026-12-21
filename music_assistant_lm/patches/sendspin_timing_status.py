"""Expose timing values reported by Sendspin clients through player state.

The pinned aiosendspin role emits changes only after a client/state report.
These are observed values, separate from Music Assistant's saved config.
Missing reports remain unknown instead of being inferred from config or zeros.

From server 2.11 a player is made up of protocols and publishes the attributes
of its device protocol only. A Sendspin client that rides on another protocol
(the Cast receiver app) keeps its reports on its own protocol, so the player
model is edited too: it adds the timing its other protocols report.
"""

from __future__ import annotations

import sys
from pathlib import Path

MARKER = "# trooperthorn: sendspin_timing_status"
MODULE = "music_assistant.providers.sendspin.player"
PLAYER_MODEL = "music_assistant.models.player"

SENDSPIN_EDITS: list[tuple[str, str]] = [
    (
        "from aiosendspin.server.roles.player.events import OutputDelayChangedEvent\n",
        "from aiosendspin.server.roles.player.events import (\n"
        "    MinBufferChangedEvent,\n"
        "    OutputDelayChangedEvent,\n"
        "    RequiredLeadTimeChangedEvent,\n"
        ")\n",
    ),
    (
        "        super()._refresh_client_info(sendspin_client, hello_payload=hello_payload)\n"
        "        client_info = hello_payload or sendspin_client.info\n",
        "        super()._refresh_client_info(sendspin_client, hello_payload=hello_payload)\n"
        f"        # A replacement transport must report its own timing.  {MARKER}\n"
        '        for key in ("sendspin_output_delay_ms", "sendspin_startup_lead_ms",\n'
        '                    "sendspin_min_buffer_ms", "sendspin_timing_reported_at"):\n'
        "            self.extra_attributes.pop(key, None)\n"
        "        client_info = hello_payload or sendspin_client.info\n",
    ),
    (
        "            case OutputDelayChangedEvent(output_delay_ms=delay_ms):\n"
        '                self.logger.debug("Output delay changed to %d ms", delay_ms)\n',
        "            case OutputDelayChangedEvent(output_delay_ms=delay_ms):\n"
        '                self.extra_attributes["sendspin_output_delay_ms"] = delay_ms\n'
        '                self.extra_attributes["sendspin_timing_reported_at"] = time.time()\n'
        "                self.update_state()\n"
        '                self.logger.debug("Output delay changed to %d ms", delay_ms)\n',
    ),
    (
        "            case _:\n                super().event_cb(client, event)\n\n    def group_event_cb(",
        "            case RequiredLeadTimeChangedEvent(required_lead_time_ms=lead_ms):\n"
        '                self.extra_attributes["sendspin_startup_lead_ms"] = lead_ms\n'
        '                self.extra_attributes["sendspin_timing_reported_at"] = time.time()\n'
        "                self.update_state()\n"
        "            case MinBufferChangedEvent(min_buffer_ms=buffer_ms):\n"
        '                self.extra_attributes["sendspin_min_buffer_ms"] = buffer_ms\n'
        '                self.extra_attributes["sendspin_timing_reported_at"] = time.time()\n'
        "                self.update_state()\n"
        "            case _:\n                super().event_cb(client, event)\n\n    def group_event_cb(",
    ),
    # The client is only followed once its protocol is attached, and the role emits changes
    # only. A value that differs from the role's default was reported before that.
    (
        "                self._sync_control_features(role.state_supported_commands)\n"
        "\n"
        "    async def on_detach(self) -> None:\n",
        "                self._sync_control_features(role.state_supported_commands)\n"
        "            unreported = PlayerPersistentState()\n"
        "            for key, value, default in (\n"
        '                ("sendspin_output_delay_ms", role.output_delay_ms, unreported.output_delay_ms),\n'
        '                ("sendspin_startup_lead_ms", role.required_lead_time_ms, unreported.required_lead_time_ms),\n'
        '                ("sendspin_min_buffer_ms", role.min_buffer_ms, unreported.min_buffer_ms),\n'
        "            ):\n"
        "                if value != default:\n"
        "                    self.extra_attributes[key] = value\n"
        '                    self.extra_attributes["sendspin_timing_reported_at"] = time.time()\n'
        "\n"
        "    async def on_detach(self) -> None:\n",
    ),
]

PLAYER_MODEL_EDITS: list[tuple[str, str]] = [
    (
        "        if (protocol := self.device_protocol) is not None:\n"
        "            return protocol.extra_attributes\n"
        "        return {}\n",
        "        if (protocol := self.device_protocol) is not None:\n"
        f"            # what a Sendspin client riding on another protocol reports  {MARKER}\n"
        "            timing = {\n"
        "                key: value\n"
        "                for other in self._protocols.values()\n"
        "                if other is not protocol\n"
        "                for key, value in other.extra_attributes.items()\n"
        '                if key in ("sendspin_output_delay_ms", "sendspin_startup_lead_ms",\n'
        '                           "sendspin_min_buffer_ms", "sendspin_timing_reported_at")\n'
        "            }\n"
        "            return {**timing, **protocol.extra_attributes}\n"
        "        return {}\n",
    ),
]

EDITS: dict[str, list[tuple[str, str]]] = {MODULE: SENDSPIN_EDITS, PLAYER_MODEL: PLAYER_MODEL_EDITS}


def apply(source: str, module: str = MODULE) -> str:
    """Patch exact pinned-server anchors and fail on upstream drift."""
    if MARKER in source:
        return source
    for anchor, replacement in EDITS[module]:
        count = source.count(anchor)
        if count != 1:
            raise SystemExit(f"Sendspin timing anchor found {count} times, expected once:\n{anchor}")
        source = source.replace(anchor, replacement, 1)
    compile(source, module, "exec")
    return source


def locate(module: str) -> Path:
    import importlib.util

    spec = importlib.util.find_spec(module)
    if spec is None or spec.origin is None:
        raise SystemExit(f"{module} is not installed")
    return Path(spec.origin)


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 1 + len(EDITS)):
        raise SystemExit(f"expected no paths or {len(EDITS)}, in the order {', '.join(EDITS)}")
    paths = [Path(arg) for arg in argv[1:]] or [locate(module) for module in EDITS]
    for module, path in zip(EDITS, paths, strict=True):
        source = path.read_text(encoding="utf-8")
        result = apply(source, module)
        if result != source:
            path.write_text(result, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
