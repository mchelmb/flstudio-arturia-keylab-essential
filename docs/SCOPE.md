# Scope


**Core ring**
- Auto-mapper (scan, rank, JSON overlay, overrides, three modes) and 16-bank knob/slider paging.
- Window select/navigation and the CATEGORY-long menu; jog patch/parameter editing; LCD status line.
- Per-project Learn/Save/Clear of VST maps; Analog Lab passthrough.

**Framework ring**
- Helper tools: `add_entries.py`, `merge_dumps.py`, scan exports; deploy/version scripts.
- Docs and the ckit patch workflow.

**Deferred**
- MIDI Program Change patch method beyond experimental use; more controllers (KeyLab mkII untested); macOS keystroke path.

**Non-goals**
- Encoder 9 on the original Essential (firmware limitation, see KNOWN_ISSUES).
- Editing plugin patch content itself; replacing FL's native mixer/browser behaviour.

**Scope gate for any new feature**
1. Does it keep handlers fast (no blocking work outside the time-budgeted idle scan)?
2. Does it leave Analog Lab/native-plugin modes untouched?
3. Can it be switched off or overridden in `config.py` or the JSON?
4. Is it documented in README/docs and CHANGELOG in the same patch?
