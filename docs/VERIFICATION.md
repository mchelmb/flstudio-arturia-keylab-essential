# Verification


**VERIFIED (stubbed FL modules, Python 3.13, 2026-10/12)**
- Menu navigation, mode setting, sticky exit, jog guard/detent.
- Patch ladder fallback (fl > param > keys), param wrap-around.
- LCD shortcode expand/condense and marquee; smoke test of the processor.
- Patches apply cleanly to a clean checkout (`ckit patch check`).

**VERIFIED by the owner in FL Studio**
- MIDI connection survives alt-tab and hibernate (2026-10-11).
- Earlier V1.1.0 behaviour: fast auto-mapping, persistent LCD, jog patch/param modes.

**UNVERIFIED in real FL**
- CATEGORY-long menu feel and LED, Part/Next-long map-mode cycle, menu LCD page.
- Browser highlighted-item name on the LCD (`ui.getFocusedNodeCaption`).
- Patch ladder on varied plugins; the `pc` method.
- Nav-mode timeout fix.
- FLEX Left/Right column switching; `LONG_PRESS_MS` 350 feel; menu jog one step per click.
- `tools/patch_workflow.py` and the VS Code tasks inside VS Code (script itself tested on a scratch repo).
- Pyright cleanliness of all edited files.

**Definition of done**
- `python -m py_compile` and `tests_import.py` pass; pyright clean; patch applies; docs and CHANGELOG updated; behaviour tested in FL where marked UNVERIFIED.
