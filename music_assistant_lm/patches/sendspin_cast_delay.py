"""Expose the Cast receiver's persisted Sendspin delay before it connects.

The pinned server sends the bridge player's saved sendspin_static_delay to the
Cast receiver as syncDelay, including after config changes. Its provisional
bridge role advertises neither SET_OUTPUT_DELAY nor SET_STATIC_DELAY, so
supports_static_delay is false and the normal settings entry is absent while
the Cast receiver is idle (2.11.1 shows a label there only for a client that
has disconnected). A Cast bridge is recognised the way this module already
does it: the Chromecast provider's bridge manager knows the player's protocol
id. The entry keeps the server's own 0..5000 ms range; this patch does not
claim that other bridges support the same control.
"""

from __future__ import annotations

import sys
from pathlib import Path

MARKER = "# trooperthorn: sendspin_cast_delay"
MODULE = "music_assistant.providers.sendspin.player"

ANCHOR = "        if self.supports_static_delay:\n            entries.append(\n"
REPLACEMENT = (
    f"        # Cast's receiver consumes syncDelay from bridge config even while idle.  {MARKER}\n"
    "        cast_bridge_manager = self._get_cast_bridge_manager()\n"
    "        cast_bridge = (\n"
    "            cast_bridge_manager is not None\n"
    "            and cast_bridge_manager.get_bridge_by_client_id(self.protocol_id) is not None\n"
    "        )\n"
    "        if cast_bridge or self.supports_static_delay:\n"
    "            entries.append(\n"
)


def apply(source: str) -> str:
    """Patch exactly the pinned config-entry gate, idempotently."""
    if MARKER in source:
        return source
    count = source.count(ANCHOR)
    if count != 1:
        raise SystemExit(f"Cast delay anchor found {count} times, expected once")
    result = source.replace(ANCHOR, REPLACEMENT, 1)
    compile(result, MODULE, "exec")
    return result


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
