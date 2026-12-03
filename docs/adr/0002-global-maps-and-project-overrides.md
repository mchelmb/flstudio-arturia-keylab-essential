# ADR 0002: Global map JSON plus per-project overrides
**Status:** ACCEPTED
**Context:** Plugin parameter names differ per vendor; users want curated maps without code changes and per-song tweaks.
**Decision:** `vst_default_maps.json` next to the script is the global heuristic/curated source (types, name specs, `patch_nav`); Learn/Save/Clear store overrides inside the .flp via savedata. Precedence: native plugin table, per-project override, JSON entry, heuristic.
**Consequences:** Deploy must not clobber the user's JSON; scan exports feed curation (`merge_dumps.py`, `add_entries.py`).
