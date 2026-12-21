"""The last played field the pinned models lack for albums, artists and playlists."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "music_assistant_lm" / "patches"))
import library_last_played as patch  # noqa: E402

MODEL = ROOT / "tests" / "fixtures" / "music_assistant_models_media_item_1_1_264.py"


def _models_with_field(source: str) -> set[str]:
    return {
        cls.name
        for cls in ast.parse(source).body
        if isinstance(cls, ast.ClassDef)
        and any(isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == "last_played" for node in cls.body)
    }


def test_adds_the_field_to_the_three_models_only() -> None:
    source = MODEL.read_text(encoding="utf-8")
    # when upstream sends it for more than tracks, this patch can go
    assert _models_with_field(source) == {"Track"}
    assert _models_with_field(patch.apply(source)) == {"Track", "Artist", "Album", "Playlist"}


def test_runs_once_and_fails_on_drift(tmp_path: Path) -> None:
    path = tmp_path / "media_item.py"
    path.write_text(MODEL.read_text(encoding="utf-8"), encoding="utf-8")
    assert patch.main(["library_last_played.py", str(path)]) == 0
    patched = path.read_bytes()
    assert patch.main(["library_last_played.py", str(path)]) == 0
    assert path.read_bytes() == patched

    with pytest.raises(SystemExit, match="ALBUM.*found 0 times"):
        patch.apply(MODEL.read_text(encoding="utf-8").replace("    year: int | None = None\n", ""))


def test_is_part_of_the_image_build() -> None:
    assert "patches/library_last_played.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
