"""Pinned model/metadata patch and biography selection behavior."""

from __future__ import annotations

import ast
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass, fields
from operator import itemgetter
from pathlib import Path
from types import SimpleNamespace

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


def _overwritten(stored: _Meta, update: _Meta, provider: str) -> _Meta:
    """Run the patched artists controller update and return the metadata it stores."""
    tree = ast.parse(bio.apply(ARTISTS.read_text(encoding="utf-8"), bio.ARTISTS))
    method = next(node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == "_update_library_item")

    def metadata_for_update(stored, update, overwrite, *_mappings):
        # as in the pinned helper: an item without any metadata leaves the stored one in place
        return update if overwrite and any(getattr(update, field.name) for field in fields(update)) else stored

    namespace = {
        "metadata_for_update": metadata_for_update,
        "provider_mappings_for_update": lambda *_args: set(),
        "ItemMapping": type("ItemMapping", (), {}),
        "compare_strings": lambda *_args: False,
        "VARIOUS_ARTISTS_NAME": "", "VARIOUS_ARTISTS_MBID": "", "UNSET": None,
        "serialize_to_json": lambda value: value,
        "create_safe_string": lambda value, *_args: value,
        "time": lambda: 1700000000,
    }
    exec("from __future__ import annotations\n" + ast.unparse(method), namespace)  # noqa: S102 - pinned method
    written: list[dict] = []

    async def done(*_args):
        return None

    async def get_library_item(_item_id):
        return item(stored, "library")

    async def update_row(_table, _match, values):
        written.append(values)

    def item(metadata, source):
        return SimpleNamespace(
            metadata=metadata, provider=source, provider_mappings=set(), external_ids=set(),
            mbid=None, name="Artist", sort_name="artist", date_added=None, artist_type="person",
        )

    controller = SimpleNamespace(
        get_library_item=get_library_item, set_external_ids=done, set_provider_mappings=done, db_table="artists",
        logger=SimpleNamespace(debug=lambda *_args: None),
        mass=SimpleNamespace(music=SimpleNamespace(database=SimpleNamespace(update=update_row))),
    )
    asyncio.run(namespace["_update_library_item"](controller, 1, item(update, provider), overwrite=True))
    return written[0]["metadata"]


def test_only_a_library_edit_is_a_manual_biography() -> None:
    now = 1700000000
    # a refresh stores the provider's text under the provider, with or without a stored one
    assert _overwritten(_Meta(), _Meta("Tidal", "en"), "tidal--1") == _Meta("Tidal", "en", "tidal--1", now)
    assert _overwritten(_Meta("Old", "en", "qobuz--1", 5), _Meta("Tidal", "en"), "tidal--1") == _Meta("Tidal", "en", "tidal--1", now)
    # the same text again, or an item without any metadata, keeps what was recorded
    assert _overwritten(_Meta("Old", "en", "qobuz--1", 5), _Meta("Old", "en"), "tidal--1") == _Meta("Old", "en", "qobuz--1", 5)
    assert _overwritten(_Meta("Old", "en", "qobuz--1", 5), _Meta(), "tidal--1") == _Meta("Old", "en", "qobuz--1", 5)
    # a provider item that has metadata but no biography takes the text along with its source
    assert _overwritten(_Meta("Old", "en", "qobuz--1", 5), _Meta(life_span=1), "tidal--1") == _Meta(life_span=1)
    # a manual biography outlives every refresh
    for update in (_Meta("Tidal", "fr"), _Meta(life_span=1), _Meta()):
        kept = _overwritten(_Meta("Mine", "en", "manual", 7), update, "tidal--1")
        assert kept == _Meta("Mine", "en", "manual", 7, kept.life_span)
    # the edit dialog saves the library item itself
    edited = _overwritten(_Meta("Old", "en", "qobuz--1", 5), _Meta("Mine", "en", "qobuz--1", 5), "library")
    assert edited == _Meta("Mine", "en", "manual", now)
    assert _overwritten(_Meta("Old", "en", "qobuz--1", 5), _Meta("Old", "en"), "library") == _Meta("Old", "en", "qobuz--1", 5)
    assert _overwritten(_Meta("Mine", "en", "manual", 7), _Meta("Mine 2", "en"), "library") == _Meta("Mine 2", "en", "manual", now)
    # clearing the text gives the biography back to the providers
    assert _overwritten(_Meta("Mine", "en", "manual", 7), _Meta(None, None, "manual", 7), "library") == _Meta()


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
