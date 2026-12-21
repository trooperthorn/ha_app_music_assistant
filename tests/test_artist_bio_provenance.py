"""Pinned model/metadata patch and biography selection behavior."""

from __future__ import annotations

import ast
import sys
from collections.abc import Sequence
from dataclasses import dataclass, fields
from operator import itemgetter
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "music_assistant_lm" / "patches"))
import artist_bio_provenance as bio  # noqa: E402

MODEL = ROOT / "tests" / "fixtures" / "music_assistant_models_metadata_1_1_264.py"
ENRICHMENT = ROOT / "tests" / "fixtures" / "metadata_enrichment_2_11_1.py"
ARTISTS = ROOT / "tests" / "fixtures" / "artists_2_11_1.py"


@dataclass
class _Meta:
    """The fields of MediaItemMetadata that _apply_fresh_values touches for a biography."""

    description: str | None = None
    description_language: str | None = None
    description_source: str | None = None
    description_observed_at: int | None = None
    life_span: object = None


def _fresh_values(source: str, preferred_language: str = "fr"):
    """Execute the patched selection methods from the pinned module on stand-in metadata."""
    tree = ast.parse(source)
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "MetadataEnrichmentMixin")
    wanted = ("_select_description", "_apply_fresh_values")
    methods = [node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
    assert len(methods) == len(wanted)
    # the source ranks are one tuple assignment from range(); run it as written
    rank_line = next(
        node for node in tree.body
        if isinstance(node, ast.Assign) and "_MUSIC_SERVICE" in ast.unparse(node.targets[0])
    )
    ranks: dict = {}
    exec(ast.unparse(rank_line), {"range": range}, ranks)  # noqa: S102 - one pinned constant assignment
    assert {"_LOCAL_METADATA", "_MUSIC_SERVICE"} <= set(ranks)
    namespace: dict = {
        "Sequence": Sequence,
        "Any": object,
        "itemgetter": itemgetter,
        "MediaItemMetadata": _Meta,
        "merge_metadata": lambda stored, update: stored,
        "time": lambda: 1700000000,
        **ranks,
    }
    selector_class = ast.ClassDef(name="Selector", bases=[], keywords=[], body=methods, decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[selector_class], type_ignores=[]))
    exec(compile(module, "selector", "exec"), namespace)  # noqa: S102 - isolated methods from pinned source
    selector = namespace["Selector"]()
    selector.preferred_language = preferred_language
    return selector._apply_fresh_values, ranks["_MUSIC_SERVICE"]


def _metadata_class(source: str):
    """Run the pinned model's real merge method on a minimal dataclass."""
    tree = ast.parse(source)
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "MediaItemMetadata")
    method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "update")
    method.returns = None
    for argument in (*method.args.posonlyargs, *method.args.args, *method.args.kwonlyargs):
        argument.annotation = None
    namespace = {"fields": fields, "UniqueList": list, "merge_lists": lambda old, new: old + new}
    module = ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[]))
    exec(compile(module, "metadata_merge", "exec"), namespace)  # noqa: S102 - pinned pure method

    @dataclass
    class Metadata:
        description: str | None = None
        description_language: str | None = None
        description_source: str | None = None
        description_observed_at: int | None = None
        last_refresh: int | None = None

    Metadata.update = namespace["update"]
    return Metadata


def test_pinned_artist_bio_patch_is_idempotent_and_preserves_model_fields() -> None:
    model = bio.apply(MODEL.read_text(encoding="utf-8"), bio.MODEL)
    enrichment = bio.apply(ENRICHMENT.read_text(encoding="utf-8"), bio.ENRICHMENT)
    artists = bio.apply(ARTISTS.read_text(encoding="utf-8"), bio.ARTISTS)
    assert bio.apply(model, bio.MODEL) == model
    assert bio.apply(enrichment, bio.ENRICHMENT) == enrichment
    assert bio.apply(artists, bio.ARTISTS) == artists
    assert "description_source: str | None = None" in model
    assert "description_observed_at: int | None = None" in model
    assert '"description_source", "description_observed_at"):' in model
    assert "replace(prov_item.metadata, description_source=prov.instance_id)" in enrichment
    assert "replace(metadata, description_source=provider.instance_id)" in enrichment
    assert '"description_observed_at": metadata.description_observed_at' in enrichment
    assert 'metadata.description_source = ("manual" if metadata.description else None)' in artists
    assert "patches/artist_bio_provenance.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text()


def test_bio_source_follows_language_selection_and_preserved_copy() -> None:
    patched = bio.apply(ENRICHMENT.read_text(encoding="utf-8"), bio.ENRICHMENT)
    apply_fresh, rank = _fresh_values(patched)
    english = (rank, _Meta("English", "en", "spotify--one"))
    french = (rank + 1, _Meta("French", "fr", "wikipedia--two"))

    # the preferred language wins over rank, and its provider is recorded
    stored = _Meta()
    replacements = apply_fresh(stored, [english, french], [], True)
    assert (stored.description, stored.description_source, stored.description_observed_at) == (
        "French", "wikipedia--two", 1700000000
    )
    assert replacements == {
        "description": "French",
        "description_language": "fr",
        "description_source": "wikipedia--two",
        "description_observed_at": 1700000000,
    }

    # a stored preferred-language bio is kept rather than downgraded, with its provenance
    stored = _Meta("Saved French", "fr", "qobuz--three", 5)
    assert apply_fresh(stored, [english], [], True) == {}
    assert (stored.description, stored.description_source, stored.description_observed_at) == (
        "Saved French", "qobuz--three", 5
    )

    # nothing offered: the stored bio and its provenance stay
    stored = _Meta("Saved", "es", "local--four", 6)
    assert apply_fresh(stored, [], [], True) == {}
    assert (stored.description, stored.description_source, stored.description_observed_at) == ("Saved", "local--four", 6)

    # a bio stored before the patch is attributed once its text is observed again
    stored = _Meta("French", "fr")
    replacements = apply_fresh(stored, [french], [], True)
    assert stored.description_source == "wikipedia--two"
    assert replacements == {"description_source": "wikipedia--two", "description_observed_at": 1700000000}

    # a biography edited by hand is never replaced by a refresh, forced or not
    stored = _Meta("My biography", "es", "manual", 7)
    assert apply_fresh(stored, [english, french], [], True) == {}
    assert (stored.description, stored.description_source, stored.description_observed_at) == ("My biography", "manual", 7)

    # albums and tracks share the method but their sources are not stamped: no provenance is invented
    stored = _Meta()
    assert apply_fresh(stored, [(rank, _Meta("Album text", "fr"))], [], True) == {
        "description": "Album text", "description_language": "fr",
    }
    assert stored.description_source is None
    assert stored.description_observed_at is None


def test_biography_provenance_persists_and_manual_override_wins() -> None:
    model = bio.apply(MODEL.read_text(encoding="utf-8"), bio.MODEL)
    Metadata = _metadata_class(model)
    stored = Metadata("Old", "en", "provider-a", 100, 100)
    stored.update(Metadata("New", "en", "provider-b", 200, 200))
    assert (stored.description, stored.description_source, stored.description_observed_at) == (
        "New", "provider-b", 200
    )
    manual = Metadata("Mine", "en", "manual", 300, 300)
    manual.update(Metadata("Provider text", "fr", "provider-c", 400, 400))
    assert (manual.description, manual.description_source, manual.description_observed_at) == (
        "Mine", "manual", 300
    )
    assert manual.last_refresh == 400


def test_pinned_patch_rejects_unknown_model_anchor() -> None:
    with pytest.raises(SystemExit, match="anchor"):
        bio.apply("class MediaItemMetadata: pass", bio.MODEL)
