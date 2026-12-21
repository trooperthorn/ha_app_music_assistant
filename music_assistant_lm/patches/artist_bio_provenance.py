"""Record the provider and observation time of the selected artist biography.

The pinned metadata merge discards which provider supplied the selected bio.
These fields describe where and when Music Assistant observed that text, not
when the provider originally wrote it. Existing biographies remain unattributed
until the next metadata refresh.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

MARKER = "# trooperthorn: artist_bio_provenance"
MODEL = "music_assistant_models.media_items.metadata"
ENRICHMENT = "music_assistant.controllers.metadata.enrichment"
ARTISTS = "music_assistant.controllers.music.media.artists"


def _replace_once(source: str, old: str, new: str, module: str) -> str:
    count = source.count(old)
    if count != 1:
        raise SystemExit(f"Artist bio provenance anchor found {count} times in {module}, expected once")
    return source.replace(old, new, 1)


def apply(source: str, module: str) -> str:
    """Patch one pinned module exactly once, failing on upstream drift."""
    if module not in (MODEL, ENRICHMENT, ARTISTS):
        raise ValueError(f"Unsupported module: {module}")
    if MARKER in source:
        return source
    if module == MODEL:
        source = _replace_once(
            source,
            "    description_language: str | None = None\n    # Artist-specific metadata",
            "    description_language: str | None = None\n"
            "    description_source: str | None = None  " + MARKER + "\n"
            "    description_observed_at: int | None = None\n"
            "    # Artist-specific metadata",
            module,
        )
        source = _replace_once(
            source,
            "            if lang_changed or self.description is None:\n"
            "                self.description = new_values.description\n"
            "                self.description_language = new_lang\n",
            "            if self.description_source == \"manual\" and "
            "new_values.description_source != \"manual\":\n"
            "                pass  # Keep an explicit library override during provider updates.\n"
            "            elif new_values.description_source is not None or "
            "lang_changed or self.description is None:\n"
            "                self.description = new_values.description\n"
            "                self.description_language = new_lang\n"
            "                self.description_source = new_values.description_source\n"
            "                self.description_observed_at = new_values.description_observed_at\n",
            module,
        )
        source = _replace_once(
            source,
            'if fld.name in ("description", "description_language"):',
            'if fld.name in ("description", "description_language", '
            '"description_source", "description_observed_at"):',
            module,
        )
    elif module == ENRICHMENT:
        # 2.11 ranks whole metadata sources and picks the bio in _apply_fresh_values,
        # which no longer knows the provider. Each artist source is therefore stamped
        # with its provider before it is ranked; albums and tracks are left unstamped
        # and so stay unattributed.
        source = _replace_once(
            source,
            "                    sources.append((_music_source_rank(prov), prov_item.metadata))\n"
            "                merge_metadata(artist.metadata, _without_description(prov_item.metadata))\n",
            "                    sources.append(  " + MARKER + "\n"
            "                        (\n"
            "                            _music_source_rank(prov),\n"
            "                            replace(prov_item.metadata, description_source=prov.instance_id),\n"
            "                        )\n"
            "                    )\n"
            "                merge_metadata(artist.metadata, _without_description(prov_item.metadata))\n",
            module,
        )
        source = _replace_once(
            source,
            "                sources.append((_metadata_source_rank(provider), metadata))\n"
            "                merge_metadata(artist.metadata, _without_description(metadata))\n",
            "                sources.append(\n"
            "                    (\n"
            "                        _metadata_source_rank(provider),\n"
            "                        replace(metadata, description_source=provider.instance_id),\n"
            "                    )\n"
            "                )\n"
            "                merge_metadata(artist.metadata, _without_description(metadata))\n",
            module,
        )
        # a biography edited by hand in the library is never replaced by a refresh
        source = _replace_once(
            source,
            "        if winner is not None and (\n            replace_stored\n",
            '        if winner is not None and metadata.description_source != "manual" and (\n'
            "            replace_stored\n",
            module,
        )
        source = _replace_once(
            source,
            "            metadata.description, metadata.description_language = description, language\n",
            "            metadata.description, metadata.description_language = description, language\n"
            "            bio_source = next(\n"
            "                (\n"
            "                    item.description_source\n"
            "                    for rank, item in sources\n"
            "                    if rank == winner and item.description == description\n"
            "                ),\n"
            "                None,\n"
            "            )\n"
            "            if bio_source is not None:\n"
            "                # a library update only fills gaps, so both are written explicitly\n"
            "                metadata.description_source = bio_source\n"
            "                metadata.description_observed_at = int(time())\n"
            "                replacements |= {\n"
            '                    "description_source": bio_source,\n'
            '                    "description_observed_at": metadata.description_observed_at,\n'
            "                }\n",
            module,
        )
        source = _replace_once(
            source,
            '            {"links": None, "description": None, "description_language": None},\n',
            "            {\n"
            '                "links": None,\n'
            '                "description": None,\n'
            '                "description_language": None,\n'
            '                "description_source": None,\n'
            '                "description_observed_at": None,\n'
            "            },\n",
            module,
        )
        source = _replace_once(
            source,
            "    return replace(metadata, description=None, description_language=None)\n",
            "    return replace(\n"
            "        metadata,\n"
            "        description=None,\n"
            "        description_language=None,\n"
            "        description_source=None,\n"
            "        description_observed_at=None,\n"
            "    )\n",
            module,
        )
    else:
        source = _replace_once(
            source,
            "import contextlib\n",
            "import contextlib\nfrom time import time  " + MARKER + "\n",
            module,
        )
        source = _replace_once(
            source,
            "        else:\n            metadata = metadata_for_update(\n",
            "        else:\n"
            "            # read first: the merge below may write into the stored metadata itself\n"
            "            stored = cur_item.metadata\n"
            "            stored_text, stored_language = stored.description, stored.description_language\n"
            "            stored_source = stored.description_source\n"
            "            stored_observed_at = stored.description_observed_at\n"
            "            metadata = metadata_for_update(\n",
            module,
        )
        source = _replace_once(
            source,
            "                cur_item.provider_mappings,\n"
            "                update.provider_mappings,\n"
            "            )\n"
            "        cur_item.external_ids.update(update.external_ids)\n",
            "                cur_item.provider_mappings,\n"
            "                update.provider_mappings,\n"
            "            )\n"
            "            if overwrite:\n"
            "                # An edit saves the library item; a refresh overwrites with a provider's item.\n"
            "                edited = update.provider == \"library\"\n"
            "                if stored_source == \"manual\" and not edited:\n"
            "                    metadata.description = stored_text\n"
            "                    metadata.description_language = stored_language\n"
            "                if metadata.description == stored_text:\n"
            "                    metadata.description_source = stored_source\n"
            "                    metadata.description_observed_at = stored_observed_at\n"
            "                elif metadata.description:\n"
            "                    metadata.description_source = \"manual\" if edited else update.provider\n"
            "                    metadata.description_observed_at = int(time())\n"
            "                else:\n"
            "                    metadata.description_source = None\n"
            "                    metadata.description_observed_at = None\n"
            "        cur_item.external_ids.update(update.external_ids)\n",
            module,
        )
    compile(source, module, "exec")
    return source


def main(argv: list[str]) -> int:
    """Patch installed model and server sources in the pinned app image."""
    if len(argv) not in (1, 4):
        raise SystemExit("expected zero or three source paths")
    if len(argv) == 4:
        paths = (Path(argv[1]), Path(argv[2]), Path(argv[3]))
    else:
        specs = tuple(importlib.util.find_spec(module) for module in (MODEL, ENRICHMENT, ARTISTS))
        if any(spec is None or spec.origin is None for spec in specs):
            raise SystemExit("Music Assistant model or metadata module is not installed")
        paths = tuple(Path(spec.origin) for spec in specs)  # type: ignore[union-attr]
    for path, module in zip(paths, (MODEL, ENRICHMENT, ARTISTS), strict=True):
        source = path.read_text(encoding="utf-8")
        result = apply(source, module)
        if result != source:
            path.write_text(result, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
