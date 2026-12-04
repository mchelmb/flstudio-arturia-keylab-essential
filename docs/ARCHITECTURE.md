# Architecture


## Context
A MIDI controller script for FL Studio 2026 (Python embedded in FL, Windows primary). Hardware: Arturia
KeyLab Essential 61 mk2 (DAW port; optional second MIDI port for pads/Analog Lab). Forked from rjuang's
script; the fork adds window navigation, a menu, an auto-mapper, a plugin jog and an LCD status line.
FL calls the script's callbacks on its main thread; there is no real threading.

## Layers (top calls down; lower layers never import upper ones)
| Layer | Files | Job |
|-------|-------|-----|
| FL entry | `device_arturia_keylab_mkii.py`, `device_arturia_keylab_mkii_midi.py` | FL callbacks (OnInit, OnMidiMsg, OnIdle, ...); the second file forwards plain-port events (Analog Lab, pads) |
| Wiring | `arturia.py` | builds the controller: display, pages, lights, scheduler, processor, encoders |
| Dispatch | `arturia_processor.py` | event dispatcher; buttons, long-press, window select/nav, CATEGORY menu, watchdog, idle loop |
| Controls | `arturia_encoders.py`, `arturia_jog.py`, `arturia_navigation.py`, `arturia_macros.py` + `macro_actions.py` + `config_macros.py`, `arturia_playlist.py`, `arturia_metronome.py`, `arturia_recorder.py` | knobs/faders (mixer vs plugin banks), jog patch/parameter modes, legacy navigation modes, button macros |
| Mapping | `arturia_native_plugins.py`, `arturia_auto_mapper.py`, `vst_default_maps.json` | native tables, JSON overlay, heuristic scan/rank, per-project overrides, 3 map modes, 16 banks |
| Persistence | `arturia_savedata.py` | project state encoded in the last real mixer track name (`DO NOT EDIT:SAVEDATA|`) |
| Output | `arturia_status.py`, `arturia_pages.py`, `arturia_display.py`, `arturia_leds.py` | 2x16 LCD (status line, shortcodes, marquee, pages 'status'/'hint'/'menu'), LEDs |
| Infra | `arturia_scheduler.py`, `debug.py`, `config.py`, `stub_guard.py`, `version.py`, `pykeys*` | timers, console (`debug.status` prints, `debug.log` silenced by QUIET), settings, deploy guard, keystroke emulation |
| Unused | `arturia_menu.py`, `arturia_menu_tree.py` | generic menu system, not wired into the processor (the live menu is in the processor) |

Dependency rule: FL modules (`ui`, `plugins`, `mixer`, ...) are used wherever needed but are never shadowed by
project files (`stub_guard.py`, `deploy.ps1` exclusion list).

## Runtime model
- **Events:** `OnMidiMsg` -> `MidiEventDispatcher` -> handler. Long press = `_detect_long_press` (scheduler task vs release; time `LONG_PRESS_MS`).
- **Focus cache:** the focused window is polled in `OnIdle` (throttled), not per event.
- **Modal state:** `_window_select_mode` = the sticky menu (CATEGORY-long or jog-long; own LCD page, LED on, no timeout); `_window_nav_mode` = contextual navigation after picking a window (times out after `WINDOW_MODE_TIMEOUT_MS` of no use).
- **Jog in a plugin:** PATCH mode steps patches via the ladder `fl > param > keys > pc` (`patch_nav` pin per plugin); PARAM mode (arrows) edits the mapped knob/fader under a cursor. FLEX arrows switch its browse column. `PASSTHROUGH_PLUGINS` (Analog Lab) bypass jog and auto-mapper.
- **Auto-mapper pipeline:** settle timer -> time-budgeted chunked scan (scan cache, stub early stop) -> export -> gate -> rank -> JSON overlay (names, `Name#N`, `@index`, truncation tolerant) -> per-project overrides -> mode build (Fixed Slots / Dynamic Ranked / Saved Only) -> 16 banks.
- **Watchdog:** irregular idle spacing triggers a resync (drop modal state, cancel timers, reread focus); `[Watchdog]` and `[Perf]` lines go to the console.
- **LCD:** line 1 = shortcode (`ChanRack[2]` for 1.5 s, then `ChR2:`) + scrolling name; line 2 = last real activity. Transient hints flash then the status returns; the menu page owns the LCD until it is left.

## Data
- Global: `vst_default_maps.json` next to the script (`_types` heuristics, curated entries, optional `patch_nav`); legacy `vst_maps/` is migrated once.
- Per project: auto-map mode and learned/saved overrides in the .flp (savedata).
- Local only: `scan_*.json` exports (gitignored).

## Quality attributes (priority order)
1. Responsiveness: no blocking work in handlers; heavy work is chunked and time-budgeted.
2. Never break native/passthrough plugin modes (Analog Lab).
3. User data safety: maps and project state are never overwritten silently.
4. Quiet console, coherent LCD.
5. Configurability: every behaviour has a `config.py` switch or JSON override.

## Development and delivery
Use deploy.ps1 to copy the controller script to FL Studio's Hardware folder.`deploy.ps1` (`-Preview` lists changes, `-Destination` overrides the target). Changes arrive as numbered
claude.chat question flow.
