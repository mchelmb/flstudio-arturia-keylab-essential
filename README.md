# FL Studio Arturia KeyLab Essential — Navigation & Auto-Mapping Fork

> A fork of [rjuang/flstudio-arturia-keylab-mk2](https://github.com/rjuang/flstudio-arturia-keylab-mk2),
> extended with contextual window navigation, FLEX pack-browser handling, a dedicated
> mixer-master / VST-channel-volume control scheme, and a heuristic auto-mapping system for
> unmapped VST parameters.

This is **not** the original project. If you just want the well-established, widely-used base
script for Arturia KeyLab (mkII or Essential) in FL Studio, start with
[rjuang's repository](https://github.com/rjuang/flstudio-arturia-keylab-mk2) — it has a larger
user base, an active discussion thread, and a track record this fork doesn't have yet. Come here
if you specifically want the features described below and are comfortable with a newer,
less-tested codebase.

---

## Credit where it's due

All of the original architecture — the MIDI event dispatcher, the paged LCD display system, the
mixer/channel-rack/playlist integration, the drum pad recorder, the scheduler that works around FL
Studio's lack of real threading, and the core control mapping for the KeyLab hardware — is
[**Ray Juang's**](https://github.com/rjuang) work. This fork would not exist without it. If
you find this useful, the original project (and its
[Discord](https://discord.gg/aqA8rnnTFp) / [discussion thread](https://forum.image-line.com/viewtopic.php?f=1994&t=243170))
deserves your first stop, your stars, and your thanks.

## Built with AI assistance

Substantial parts of this fork — the new navigation logic, the FLEX-specific handling, the
auto-mapping system, and various bug fixes to the original codebase — were built through
extended, iterative collaboration with an AI coding assistant (Claude, Anthropic), directed and
tested by a human throughout. This is disclosed plainly because it's relevant to how much you
should trust any given piece of this code: the AI did not have access to a running FL Studio
instance to verify its own output. Everything here has been tested only as thoroughly as the
maintainer's own real-world use has exercised it — see [Known Issues & Limitations](docs/KNOWN_ISSUES.md)
for an honest accounting of what that does and doesn't cover.

## No warranty, no liability

This software is provided **as-is**, with no guarantee it will work correctly, safely, or at all
on your system. By using it, you accept that:

- The maintainer(s) are **not responsible** for any data loss, project corruption, crashes, or
  other issues arising from using this script.
- This script writes a small amount of persistent state into your FL Studio project file itself
  (encoded into the name of your last mixer track — see [Persistence & Side Effects](docs/KNOWN_ISSUES.md#persistence)).
  Back up your projects as you normally would.
- This is a community project maintained on a best-effort basis, not a commercial product with
  support guarantees.

See the [LICENSE](LICENSE) (MIT) for the full legal terms.

---

## What's different from upstream

This fork adds, on top of everything in rjuang's original:

- **Contextual window navigation** — a long-press of CATEGORY (or of the navigation encoder) opens a
  sticky menu (no timeout, CATEGORY LED lit; long-press again to leave): *Windows* (Browser, Plugin,
  Mixer, Channel Rack, Playlist, Piano Roll), *Map Mode* and *VST Map* (Learn / Save / Clear). Once a
  window is selected, the encoder and nav arrows behave differently depending on which window is
  targeted, instead of one fixed behavior for all of them.
- **FLEX-aware browsing** — encoder scroll and Enter drive FLEX's own preset list correctly
  (works best with FLEX's "flatten all packs" display mode); in FLEX 2026.2+ the Left/Right arrows
  switch between its two browse columns.
- **A dedicated master/VST-volume control scheme** — on the original Essential, encoder 9 is
  unavailable in DAW mode (firmware limit, see [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md)), so a long
  PRESET press maps encoder 8 to the plugin's own volume instead; fader 9 always controls
  the mixer master, in every mode, never forwarded to a plugin as a generic CC.
- **A heuristic auto-mapper** for plugins with no hand-curated entry in `arturia_native_plugins.py`
  — scans a newly-selected plugin's exposed parameters, filters out inactive/structural ones,
  ranks the rest by a synthesis-performance priority hierarchy, and maps the results onto the
  physical knobs/sliders. A middle layer, `vst_default_maps.json` (next to the script), lets you (or your own
  external tooling) define per-VST default maps by parameter name in plain JSON, checked before
  the heuristic fallback — every scan is also auto-exported to `vst_param_scans/` as raw material
  for building these (if FL's Python can't create that folder, create it by hand once, or the
  export falls back to `scan_<plugin>.json` in the script folder). Map names match
  case-/punctuation-insensitively, tolerate names FL truncates (`Resonance` finds `Resonanc`), and
  can address plugins that reuse a name: `"Wave#2"` is the 2nd parameter called Wave, a bare
  repeated name takes the next unused one, and `39` / `"@39"` is a raw parameter index. Runs on a debounced settle timer so it doesn't remap mid-scroll while
  browsing presets, and scans in small chunks across multiple idle ticks so a large plugin can't
  block controller responsiveness. Three modes (fixed hardware-label slots, fully
  dynamic ranking, or saved maps only), changed from the menu or by long-pressing Part/Next,
  persisted per-project; maps you learn on the hardware can be saved into the project. See
  [docs/AUTO_MAPPER.md](docs/AUTO_MAPPER.md).
- **A persistent LCD status line** — line 1 shows where you are in FL (`ChanRack[2]`, then `ChR2:`
  with a scrolling name), line 2 keeps the last real activity; hints and unmapped presses flash and then
  the coherent state returns.
- **A plugin-aware jog** — in a plugin window the jog steps patches through a ladder of methods
  (FL preset calls, a Program/Preset parameter, Up/Down keys, MIDI Program Change); the arrows move a
  cursor over the mapped knobs/faders and the jog edits the value. Analog Lab is left untouched
  (passthrough).
- **A GUI-coherence watchdog** — FL Studio's scripting engine has no true threading and no direct
  way to detect a GUI stall; this fork infers one from irregular idle-tick spacing and resynchronizes
  script state (cancelling stale timers, dropping stuck navigation modes) when it happens, rather
  than silently trusting state that may have gone stale during a freeze.
- Assorted correctness fixes to the original codebase (an escape/enter path that wasn't reaching
  its full fallback chain, a scheduler that could crash the whole idle loop on one bad task, a
  timing bug where the auto-mapper's own scan time could be misattributed as an external freeze).

Full technical changelog: [CHANGELOG.md](CHANGELOG.md).

---

## Supported devices & software

| | This fork |
|---|---|
| **Hardware tested on** | Arturia KeyLab Essential 61 mk2 |
| **Hardware likely compatible, untested** | Arturia KeyLab mkII (same underlying script family) |
| **FL Studio tested on** | 2026 (build 26.1.6) |
| **OS tested on** | Windows |
| **OS partially supported** | macOS — the FLEX/plugin keystroke-emulation path (`ctypes` `SendInput`) is Windows-only by construction; on Mac it silently falls back to FL's native API calls, which is weaker but shouldn't error |
| **Python** | Whatever FL Studio 2026 embeds (3.12.1 at time of writing) |

If you're running something outside this table, it may well work — the base project supports a
wide range of configurations — but nothing here has been verified against it. Please report back
(see [Contributing](CONTRIBUTING.md)) so this table can grow.

---

## Installation

1. Clone or download this repository into:
   ```
   Documents/Image-Line/FL Studio/Settings/Hardware/
   ```
   Make sure the scripts end up in their own subfolder inside `Hardware/` — FL Studio ignores
   files placed directly in `Hardware/` itself.
2. In FL Studio, go to `Options -> MIDI Settings` and select your Arturia device (the **DAW** port)
   under **Input**. Choose this project's script (`Arturia Keylab mkII DAW (MIDIIN2/MIDIOUT2) NAV`)
   from the **Controller type** dropdown, not "(generic controller)".
3. Set your keyboard to **DAW mode** (not User or Analog Lab mode) on the hardware itself.
4. Optional: the second port (`Arturia Keylab mkII (MIDI) NAV`) enables Analog Lab / drum pad
   support — set it up the same way if you use those features.

For the full walkthrough with port-configuration screenshots (Arturia's own port-setup guide is
still accurate for this fork — the port names differ slightly but the process is identical):
[docs/INSTALL.md](docs/INSTALL.md).

**Visual aids & tutorials:** rjuang's original videos (linked in his repository) still cover the
base navigation, mixer, and Analog Lab features accurately, since this fork builds on top of that
without changing them. Fork-specific features (auto-mapper, FLEX pack browsing, window
navigation) don't have their own tutorial video/PDF yet — see
[docs/INSTALL.md](docs/INSTALL.md) for text-based setup steps in the meantime, and
[Contributing](CONTRIBUTING.md) if you'd like to help produce one.

---

## Configuration

Most day-to-day settings live in `config.py` — auto-mapper mode and settle time, long-press time,
menu/jog behaviour, LCD shortcodes, the plugin exclusion list, debug logging. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for what each
setting does and which are safe to change without understanding the code.

---

## Known Issues & Limitations

Read before reporting a bug — it might already be a known, open issue:
[docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).

---

## Feedback & Contributing

Bug reports, feature requests, and pull requests are welcome. Please read
[CONTRIBUTING.md](CONTRIBUTING.md) first — in particular the bug report template, since precise
diagnostic detail (FL Studio version, OS, the exact plugin involved, and steps to reproduce) is
what actually gets issues fixed here, as opposed to vague reports that can't be reproduced.

## License

[MIT](LICENSE) — inherited from the original project, with the same permissions and the same "as
is, no warranty" terms.

## VST maps: types, learn, save

`vst_default_maps.json` (next to the script) is the single global heuristic file. Its `_types` section says
what each kind of plugin favours (subtractive, wavetable, fm, sampler, modeled): 8 knob + 8 slider
keyword slots, ranking tiers, and name hints used to classify an unknown plugin. A plugin entry can
force its type with `"type"`. A plugin with no entry is added automatically (`"auto": true`) the
first time it is scanned (`AUTO_MAP_ADD_NEW_VSTS` in `config.py`); delete `"auto"` once curated.

Per-project customisation (stored in the .flp, outranks the JSON in every mode): hold **LOOP** and
press bank button **3** = Learn (touch a knob/fader, then move the parameter in the plugin),
**4** = Save to project, **5** = Clear. Rebind in `config_macros.py`.

Notes: the map is `vst_default_maps.json` in the script folder (an old `vst_maps/` copy is merged in
automatically, never overwritten). An existing entry whose names no longer match the plugin has just
its unresolved slots rewritten from the heuristic (`"healed": date`, `.bak` kept); add
`"locked": true` to opt an entry out (`AUTO_MAP_HEAL_STALE_ENTRIES` in `config.py`).

## LCD status, shortcodes and jog (plugin window)

The LCD always shows a coherent state: line 1 = where you are (`BRW`, `CHR3`, `PR2`, `TRK5`, `VST3` + name),
line 2 = the last real activity (e.g. `Cutoff  63%`). New hints flash for `STATUS_FLASH_MS`, unmapped
buttons and notes flash briefly, and the last activity returns. Codes: `STATUS_CODES` in `config.py`.

In a plugin window the jog steps **patches** by default (FL's preset calls when the plugin has presets;
FLEX uses Up/Down keys; plugins with only an internal patch browser are detected and reported once on the
console). **Left/Right arrows** enter parameter mode (`VST3>`): the arrows move a cursor over the 16 mapped
knobs/faders (K1-K8, S1-S8, then the next curated page) and the jog edits that parameter; stepping past the
end returns to patch mode. Override per plugin with `"patch_nav": "fl" | "keys" | "none"` in the JSON.
`python add_entries.py <your vst_default_maps.json>` adds the curated Podolski / ATROPA / Vaporizer2 entries.

## Menu (long-press CATEGORY)
- Long-press CATEGORY (or the jog) toggles a sticky menu: no timeout, CATEGORY LED lit while active. Long-press again to exit.
- Two-level menu: Windows > (6 windows) / Map Mode > (Fixed, Dynamic, Saved; current marked *) / VST Map > (Learn, Save, Clear). Jog press enters a submenu (first item < Back), picks a window (leaves the menu), sets a mode or runs an action (stays). Jog turns need MENU_JOG_DETENT clicks per step and are ignored 250 ms around a press.
- Short-press CATEGORY keeps its plugin-browser / up-a-level behaviour.
- Long-press Part/Next in plugin mode cycles Fixed / Dynamic / Saved map mode (mixer mode keeps its toggle).
- LCD line 1 shows e.g. `ChanRack[1]`, `PianoRoll[2]`, `Playlist[7]`, `Mixer[5]`, `VST[3]`, `Browser`; the name is appended if it fits; `>` marks jog parameter mode.

## LCD line 1 expand/collapse
On a context change line 1 shows the full form (`ChanRack[2] Samp`) for STATUS_FULL_MS, then condenses to `ChR2: Sampler`; names too long for the line scroll left/right while idle. Tune STATUS_FULL_MS, STATUS_SCROLL_MS, STATUS_ABBR in config.py.

## Unified patch ladder (jog in a plugin)
Per plugin the jog tries, in order, until a step visibly changes the plugin: `fl` (FL preset calls) -> `param` (a Program/Preset/Patch/Bank parameter found by name, stepped with wrap-around) -> `keys` (Up/Down keystrokes) -> `pc` (MIDI Program Change, experimental). The working method is printed as a ready-to-paste `"patch_nav"` value; force one per plugin in `vst_default_maps.json` with `"patch_nav": "fl"|"param"|"keys"|"pc"|"none"`.
