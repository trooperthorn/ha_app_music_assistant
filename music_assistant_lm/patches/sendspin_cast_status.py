"""Publish bounded Cast receiver state on its Sendspin player.

The pinned bridge receives periodic receiver status but only logs errors.
Expose state transitions through the existing player API so HTTP/ingress
clients can distinguish idle, connecting, ready, playing, and failed.
Receiver log text and arbitrary status messages are not forwarded.
The state goes away with the bridge, except the reason a device was found
unable to run Sendspin, which is what took the bridge away.
"""

from __future__ import annotations

import sys
from pathlib import Path

MARKER = "# trooperthorn: sendspin_cast_status"
MODULE = "music_assistant.providers.chromecast.sendspin_bridge"

EDITS: list[tuple[str, str]] = [
    (
        "        on_cast_identity: Callable[[str, str], None] | None = None,\n    ) -> None:\n",
        "        on_cast_identity: Callable[[str, str], None] | None = None,\n"
        "        on_cast_status: Callable[[str], None] | None = None,\n"
        "    ) -> None:\n",
    ),
    (
        "        self._on_cast_connected = on_cast_connected\n",
        "        self._on_cast_connected = on_cast_connected\n        self._on_cast_status = on_cast_status\n",
    ),
    (
        '        state = data.get("state")\n        message = data.get("message", "")\n        if state == "error":\n',
        '        state = data.get("state")\n'
        '        message = data.get("message", "")\n'
        f'        if state in ("connecting", "connected", "playing", "stopped", "error") and self._on_cast_status:  {MARKER}\n'
        "            self._on_cast_status(state)\n"
        '        if state == "error":\n',
    ),
    (
        "            on_cast_identity=self._on_cast_identity,\n        )\n",
        "            on_cast_identity=self._on_cast_identity,\n            on_cast_status=self._on_cast_receiver_status,\n        )\n",
    ),
    (
        "        self._cast_app_ready: asyncio.Future[None] | None = None\n\n    def reset_cast_app_ready(",
        "        self._cast_app_ready: asyncio.Future[None] | None = None\n"
        "        # the protocol the receiver state was last written to\n"
        "        self._cast_status_protocol: PlayerProtocol | None = None\n"
        "        self._cast_status_stopped: bool = False\n"
        "\n"
        "    def reset_cast_app_ready(",
    ),
    (
        '        """Stop and unregister the Sendspin bridge."""\n',
        '        """Stop and unregister the Sendspin bridge."""\n'
        "        # nothing reports the receiver from here on, so its last state would stay for good;\n"
        "        # the reason a device lost its Sendspin output is the one thing that must stay\n"
        "        self._cast_status_stopped = True\n"
        "        written = self._cast_status_protocol\n"
        "        if (\n"
        "            written is None\n"
        '            or written.extra_attributes.get("sendspin_cast_state") != "error"\n'
        "            or not self.mass.config.get_protocol_value(\n"
        "                self.cast_player.protocol_id, CONF_SENDSPIN_UNSUPPORTED\n"
        "            )\n"
        "        ):\n"
        "            self._clear_cast_receiver_status()\n",
    ),
    # not in _stop_offering_sendspin: a refused or unanswered launch ends there as well,
    # and has published its own reason by then
    (
        "        await self._stop_offering_sendspin()\n",
        '        self._publish_cast_receiver_status("error", "audio_unsupported")\n'
        "        await self._stop_offering_sendspin()\n",
    ),
    (
        '    def _on_cast_connected(self) -> None:\n        """Handle Cast app "connected" status (called from socket thread)."""\n',
        "    def _on_cast_receiver_status(self, state: str) -> None:\n"
        '        """Transfer a validated receiver state from the Cast socket thread."""\n'
        "        self.mass.loop.call_soon_threadsafe(self._publish_cast_receiver_status, state)\n"
        "\n"
        "    def _publish_cast_receiver_status(self, state: str, reason: str | None = None) -> None:\n"
        '        """Send one state transition through the normal player event stream."""\n'
        "        if self._cast_status_stopped:\n"
        "            # a status that was still queued when the bridge stopped\n"
        "            return\n"
        "        # From 2.11 a player's extra attributes are those of its device protocol, so the\n"
        "        # state goes there; before the Cast protocol is attached it is kept on that.\n"
        "        owner = self.cast_player.player\n"
        "        player = (owner.device_protocol if owner is not None else None) or self.cast_player\n"
        "        if self._cast_status_protocol is not player:\n"
        "            self._clear_cast_receiver_status()\n"
        "            self._cast_status_protocol = player\n"
        '        if state == "error":\n'
        "            reason = reason if reason in (\n"
        '                "device_unavailable", "launch_timeout", "launch_failed",\n'
        '                "receiver_error", "audio_unsupported",\n'
        '            ) else "receiver_error"\n'
        "        else:\n"
        "            reason = None\n"
        "        if (\n"
        '            player.extra_attributes.get("sendspin_cast_state") == state\n'
        '            and player.extra_attributes.get("sendspin_cast_failure") == reason\n'
        "        ):\n"
        "            return\n"
        '        player.extra_attributes["sendspin_cast_state"] = state\n'
        "        if reason is None:\n"
        '            player.extra_attributes.pop("sendspin_cast_failure", None)\n'
        "        else:\n"
        '            player.extra_attributes["sendspin_cast_failure"] = reason\n'
        "        player.update_state()\n"
        "\n"
        "    def _clear_cast_receiver_status(self) -> None:\n"
        '        """Take the receiver state off the protocol it was last written to."""\n'
        "        if (protocol := self._cast_status_protocol) is None:\n"
        "            return\n"
        "        self._cast_status_protocol = None\n"
        '        protocol.extra_attributes.pop("sendspin_cast_state", None)\n'
        '        protocol.extra_attributes.pop("sendspin_cast_failure", None)\n'
        "        # an update of a detached protocol would have it matched to a player again\n"
        "        if protocol.player is not None:\n"
        "            protocol.update_state()\n"
        "\n"
        "    def _on_cast_connected(self) -> None:\n"
        '        """Handle Cast app "connected" status (called from socket thread)."""\n',
    ),
    (
        "        self._cast_app_was_active = False\n        self._cast_app_connected = False\n        self.logger.info(\n",
        "        self._cast_app_was_active = False\n"
        "        self._cast_app_connected = False\n"
        '        self._publish_cast_receiver_status("disconnected")\n'
        "        self.logger.info(\n",
    ),
    (
        "            self.logger.warning(\n"
        '                "Cannot start Sendspin stream for %s: player not available",\n'
        "                self.cast_player.display_name,\n"
        "            )\n"
        "            return\n",
        "            self.logger.warning(\n"
        '                "Cannot start Sendspin stream for %s: player not available",\n'
        "                self.cast_player.display_name,\n"
        "            )\n"
        '            self._publish_cast_receiver_status("error", "device_unavailable")\n'
        '            self._resolve_cast_app_ready(PlayerCommandFailed(f"{self.cast_player.display_name} is unavailable."))\n'
        "            return\n",
    ),
    (
        "        self.cast_player.cancel_pending_app_quit()\n        self._cast_app_connected = False\n",
        '        self._publish_cast_receiver_status("connecting")\n'
        "        self.cast_player.cancel_pending_app_quit()\n"
        "        self._cast_app_connected = False\n",
    ),
    (
        "                # Bubbles up to the frontend toast via play_media / set_members awaiting\n"
        "                # this future.\n",
        '                self._publish_cast_receiver_status("error", "launch_failed")\n'
        "                # Bubbles up to the frontend toast via play_media / set_members awaiting\n"
        "                # this future.\n",
    ),
    # 2.11 fails the waiting command itself when the launch times out; only the state is added
    (
        "        except TimeoutError:\n"
        "            # a receiver whose Cast firmware is too old to run the app may never answer\n",
        "        except TimeoutError:\n"
        '            self._publish_cast_receiver_status("error", "launch_timeout")\n'
        "            # a receiver whose Cast firmware is too old to run the app may never answer\n",
    ),
    (
        "        except Exception as err:  # noqa: BLE001 - library code, a failed launch is only logged\n"
        "            self.logger.error(\n"
        '                "Failed to launch Sendspin Cast App on %s: %s",\n',
        "        except Exception as err:  # noqa: BLE001 - library code, a failed launch is only logged\n"
        '            self._publish_cast_receiver_status("error", "launch_failed")\n'
        '            self._resolve_cast_app_ready(PlayerCommandFailed(f"Failed to launch Sendspin on {self.cast_player.display_name}."))\n'
        "            self.logger.error(\n"
        '                "Failed to launch Sendspin Cast App on %s: %s",\n',
    ),
]


def apply(source: str) -> str:
    """Patch exact pinned-server anchors and fail on upstream drift."""
    if MARKER in source:
        return source
    for anchor, replacement in EDITS:
        count = source.count(anchor)
        if count != 1:
            raise SystemExit(f"Cast status anchor found {count} times, expected once:\n{anchor}")
        source = source.replace(anchor, replacement, 1)
    compile(source, MODULE, "exec")
    return source


def main(argv: list[str]) -> int:
    if len(argv) > 2:
        raise SystemExit("expected zero or one source path")
    if len(argv) == 2:
        path = Path(argv[1])
    else:
        import importlib.util

        spec = importlib.util.find_spec(MODULE)
        if spec is None or spec.origin is None:
            raise SystemExit(f"{MODULE} is not installed")
        path = Path(spec.origin)
    source = path.read_text(encoding="utf-8")
    result = apply(source)
    if result != source:
        path.write_text(result, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
