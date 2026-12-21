"""Send the last played time of library albums, artists and playlists.

The server stores this time for every library item and sorts listings by it, but
only the Track model has a field for it, so it is dropped when the row of any
other item is turned into its model. This adds the field to the three models the
fork frontend's library manager shows it for. A listing's short rows leave it at
0, as they do for a track.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

MARKER = "# trooperthorn: library_last_played"
MODEL = "music_assistant_models.media_items.media_item"

# the first two fields of each model
ANCHORS = (
    ("    media_type: MediaType = MediaType.ARTIST\n", "    artist_type: ArtistType = ArtistType.SINGER\n"),
    ("    media_type: MediaType = MediaType.ALBUM\n", "    year: int | None = None\n"),
    ("    media_type: MediaType = MediaType.PLAYLIST\n", '    owner: str = ""\n'),
)


def apply(source: str) -> str:
    """Patch the pinned model exactly once, failing on upstream drift."""
    if MARKER in source:
        return source
    for media_type, following in ANCHORS:
        anchor = media_type + following
        if (count := source.count(anchor)) != 1:
            raise SystemExit(f"Last played anchor {media_type.strip()!r} found {count} times, expected once")
        # the column allows NULL, which must not fail a whole listing
        source = source.replace(anchor, f"{media_type}    last_played: int | None = 0  {MARKER}\n{following}")
    compile(source, MODEL, "exec")
    return source


def main(argv: list[str]) -> int:
    """Patch the installed model in the pinned app image, or the file given."""
    if len(argv) > 2:
        raise SystemExit("expected at most one source path")
    if len(argv) == 2:
        path = Path(argv[1])
    else:
        spec = importlib.util.find_spec(MODEL)
        if spec is None or spec.origin is None:
            raise SystemExit("Music Assistant models are not installed")
        path = Path(spec.origin)
    source = path.read_text(encoding="utf-8")
    result = apply(source)
    if result != source:
        path.write_text(result, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
