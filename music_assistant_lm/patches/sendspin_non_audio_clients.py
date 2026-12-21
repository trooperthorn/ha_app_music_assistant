"""Keep unknown Sendspin roles out of the audio-player path and mark browser displays.

Server 2.11.1 classifies artwork, color and controller-only clients itself
(display, light and controller players), which the earlier form of this patch
had to add. Two things remain the fork's own:

- a client that negotiated none of the known role families still falls
  through to an audio SendspinPlayer upstream; here it becomes a non-audio
  player with no features, so it can never be offered as an audio destination;
- a browser "Music Assistant Display" client is paired through the web-player
  endpoint, which refuses a player that is not marked as a web player, and
  the server's own heuristic for that lives on the audio player class only.
"""

from __future__ import annotations

import sys
from pathlib import Path

MARKER = "# trooperthorn: classify non-audio Sendspin clients"
MODULE = "music_assistant.providers.sendspin.provider"

ANCHOR = (
    "        else:\n"
    "            audio_player = SendspinPlayer(self, client_id, initial_hello=initial_hello)\n"
    "            if previous_player is not None:\n"
    "                audio_player.preserve_control_features_from(previous_player)\n"
    "            player = audio_player\n"
    "\n"
    "        if extra_ids:\n"
)
REPLACEMENT = (
    "        else:\n"
    f"            {MARKER}\n"
    "            # Unknown roles must never create an audio destination.\n"
    "            unknown = SendspinVisualizerPlayer(self, client_id, initial_hello=initial_hello)\n"
    "            unknown._attr_type = bridge_player_type or PlayerType.DISPLAY\n"
    "            unknown._attr_supported_features = set()\n"
    "            player = unknown\n"
    "\n"
    "        if isinstance(player, SendspinVisualizerPlayer):\n"
    "            client_info = initial_hello or sendspin_client.info\n"
    "            device_info = client_info.device_info\n"
    "            # The account-bound web pairing endpoint also serves browser displays.\n"
    "            player.is_web_player = bool(\n"
    '                device_info and device_info.product_name == "Music Assistant Display"\n'
    "            )\n"
    "            if player.is_web_player:\n"
    "                player._attr_private = True\n"
    "\n"
    "        if extra_ids:\n"
)


def apply(source: str) -> str:
    """Patch the pinned provider once, failing closed on upstream drift."""
    if MARKER in source:
        return source
    count = source.count(ANCHOR)
    if count != 1:
        raise SystemExit(f"Sendspin non-audio anchor found {count} times, expected once")
    source = source.replace(ANCHOR, REPLACEMENT, 1)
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
