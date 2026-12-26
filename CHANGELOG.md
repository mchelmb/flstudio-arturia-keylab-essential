# Changelog

This project is a focused fork of the Arturia KeyLab MIDI script originally developed by Ray
Juang. Dates below reflect repository history and describe the major behavior changes, not every
upstream change.

## V1.1.3 - unreleased

- FLEX jog (patch 31): one click crosses from one pack to the next.
- Mod wheel (patch 30): drives FLEX's knob named Mod.
- Pitch wheel (patch 29): bends the selected channel for FL instruments and samplers.
- LCD patch name (patch 28): no more icon characters or '(Master)' after the name.
- FLEX (patch 27): built-in knob/slider map matched by original plugin name; quicker patch name on the LCD.
- Tempo (patch 26): hold Metro + jog (1 BPM) or << >> (10 BPM).
- Record LED (patch 25): goes out reliably when record is off (it could stay lit after a dropped update).
- Record LED (patch 24): stays lit from the end of the count-in until Stop; it could be left off after a dropped update.
- FLEX patch LCD (patch 23): line 1 `VST1: FLEX> STR` (pack tag), line 2 scrolling `Patch > <full name>`; the name is read from the window
  caption / preset / channel (`JOG_NAME_SOURCE`) and polled until stable (`JOG_NAME_SETTLE_MS`), fixing the one-patch-behind lag.
- Layer select (patch 17): Prev long-press cycles Plugin > Mixer > Channel Rack. Channel Rack layer: sliders
  1-8 = channel volume, knobs 1-8 = channel pan, Next/Prev = pages of 8, bank buttons select channels.
- Soft-takeover on channel and plugin sliders (`LAYER_PICKUP_ALL`, `LAYER_PICKUP_TOLERANCE`); LCD shows LOCK.
- Window focus only suggests a layer with an LCD flash (`LAYER_FOCUS_HINT`); it never switches or moves anything.
- New switches: `LAYER_CHANNEL_RACK_ENABLED`, `LAYER_PICKUP_ALL`, `LAYER_PICKUP_TOLERANCE`, `LAYER_FOCUS_HINT`.
- Layer feedback (patch 19): the layer switch shows `Layer / Plugin|Mixer|ChanRack` (Plugin and Channel Rack both read `CHANNEL`
  before); the focus hint reads `<Layer> focused / Hold Prev=switch`, is shown after `LAYER_FOCUS_HINT_DELAY_MS` and is logged as `[Focus]`; `[Layer]` logs each switch.
- FLEX LCD offset (patch 20): the patch name was read before the plugin had updated it (LCD showed the previous patch). It is now read
  `JOG_NAME_DELAY_MS` after the step and re-read once; the LCD shows `...` meanwhile.
- Lost focus stays lost (patch 21): the hint reads `<Layer> focused / Press Prev` and the Prev LED blinks until Prev (switch) or Next (dismiss)
  is pressed, or focus returns to the current layer's window. Outside that state Prev and Next are untouched (nothing is re-mapped permanently).
- Record count-in cue (patch 22): the Record button blinks once per beat during the count-in before recording (`RECORD_LEADIN_BARS` x
  `RECORD_BEATS_PER_BAR` beats at the current tempo) and stays lit while recording (`RECORD_COUNTIN_FLASH`); `[Rec]` logs each state change.
- `deploy.ps1` keeps a live `vst_default_maps.json` that differs from the repository copy; `-OverwriteMaps` replaces it after a backup (patch 18).

## V1.1.2 - 2026-12-04

- FLEX double-browser: Left/Right arrows switch browse column (`FLEX_COLUMN_PLUGINS`, `FLEX_COLUMN_KEYS`).
- One configurable long-press time (`LONG_PRESS_MS`, default 350 ms) for all long-press buttons.
- Menu jog moves one step per click (`MENU_JOG_DETENT` 1, `MENU_JOG_GUARD_MS` 120).
- VS Code tasks + `tools/patch_workflow.py`; `deploy.ps1 -Preview`.
- Docs aligned with README and code (ARCHITECTURE, GUARDRAILS, AUTO_MAPPER, CONFIGURATION, KNOWN_ISSUES, INSTALL, DEV_ENVIRONMENT, map).

## V1.1.1 - 2026-12-03

- Added a sticky two-level CATEGORY-long menu (Windows / Map Mode / VST Map) with LED, no timeout and
  jog guard/detent (`MENU_JOG_DETENT`); Part/Next long-press cycles the auto-map mode in plugin mode.
- LCD line 1 now shows bracketed shortcodes (`ChanRack[1]`) that condense to `ChR1:` with a scrolling
  name (`STATUS_FULL_MS`, `STATUS_SCROLL_MS`, `STATUS_ABBR`).
- Browser jog shows the highlighted item; nav-mode timeout restarts on jog use and logs `[WindowNav] exit`.
- Unified patch ladder for the jog: `fl` > `param` > `keys` > `pc`, with per-plugin `patch_nav` override.
- Analog Lab passthrough, expanded `vst_default_maps.json`, `add_entries.py`/`merge_dumps.py` helpers.

## V1.1.0 - 2026-10-11

- Added plugin-context jog patch stepping and mapped-parameter editing with Left/Right cursor
  navigation.
- Added a persistent LCD status/context line and transient activity hints.
- Added per-project VST parameter learn/save/clear controls.
- Expanded VST map metadata and type-based ranking, with optional stale-entry healing and automatic
  map creation for new plugins.
- Improved scan time budgeting, diagnostics, and scan-export fallback behavior.
- Updated deployment to include the active root-level `vst_default_maps.json`.
- Added automatic build-number updates through the configured Git pre-commit hook.

## Current development line

- Added a project-local Python 3.12 development environment with the FL Studio API stub package.
- Added Pyright/Pylance configuration for the local environment without placing host-module files
  in the deployable script directory.
- Added explicit deployment protection against copying files that could shadow FL Studio built-in
  modules.
- Added GUI-coherence watchdog behavior to recover stale navigation and modifier state after long
  FL Studio idle gaps.
- Added latency gating for expensive auto-mapper discovery and scan export while recording, with
  optional strict playback gating.
- Added contextual Channel Rack controls for the first three top encoders: volume, panning, and
  target mixer track.
- Added a hierarchical menu implementation and integration path for deliberate Channel, Window,
  Pattern, and Plugin actions.

## 2026-09-18

- Added curated parameter maps for additional VST plugins in `vst_maps`.
- Expanded documentation for auto-mapping, persistence, limitations, and development setup.

## 2026-09-16

- Treated the original Essential LIVE/BANK control as one momentary DAW-mode control.
- Mapped LIVE/BANK and Live Part controls to forward/backward VST parameter-bank navigation.
- Added sixteen VST parameter banks, with bank 0 using the curated or normal auto-map and later
  banks exposing the remaining ranked parameters.
- Added the project-persisted PRESET long-press toggle for the VST Encoder 8 volume override.

## 2026-09-15

- Removed runtime reliance on Encoder 9 in DAW Mode after confirming the original KeyLab Essential
  61 firmware does not emit a usable DAW-mode message for that encoder.
- Added the Encoder 9 limitation and User Mode tradeoff to the documentation.
- Added utility and setup work supporting color conversion, project persistence, and local API
  analysis.
- Added development FL Studio API stubs and dependency configuration for static analysis.

## Auto-mapper line

- Added the debounced, chunked VST parameter scanner.
- Added name/value-based gating for structural parameters, inactive modules, zero effect mixes, and
  engaged bypass controls.
- Added ranked fallback mapping with fixed hardware slots and dynamic ranked modes.
- Added `SAVED_ONLY` mode for strict JSON-controlled mappings.
- Added per-VST JSON maps with case-insensitive parameter-name resolution.
- Added raw scan export to `vst_param_scans` for later map curation.

## Upstream foundation

The project retains the original architecture for MIDI event dispatch, LCD paging, mixer and
Channel Rack integration, playlist and piano-roll control, pad recording, scheduler behavior, and
Arturia LED handling from the upstream KeyLab script.

## Status

The script is maintained as a personal, hardware-tested fork. It has been exercised with the
Arturia KeyLab Essential 61 and FL Studio 2026 on Windows. It does not have a complete automated
FL Studio integration test suite; see [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).
