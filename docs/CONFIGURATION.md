# Configuration

Runtime settings live in `config.py`. Changes affect the deployed script after the next script
reload unless the setting is described as project-persisted.

## Display and lights

- `HINT_DISPLAY_ALL_CAPS`: display LCD hints in uppercase.
- `ENABLE_CONTROLS_FL_HINTS`: also send control changes to FL Studio's hint panel.
- `ENABLE_PAD_METRONOME_LIGHTS`: use pad LEDs for metronome indication.
- `ENABLE_TRANSPORTS_METRONOME_LIGHTS`: use transport LEDs for metronome indication.
- `METRONOME_LIGHTS_ONLY_WHEN_METRONOME_ENABLED`: restrict visual metronome lights to audible
  metronome mode.
- `ENABLE_COLORIZE_BANK_LIGHTS`: colorize Essential bank/pad LEDs using channel colors.
- `ENABLE_MK2_COLORIZE_PAD_LIGHTS`: colorize MKII pad LEDs using channel colors.

## Navigation and controls

- `ENABLE_PIANO_ROLL_FOCUS_DURING_RECORD_AND_PLAYBACK`: focus the piano roll during the relevant
  transport actions.
- `ENABLE_PATTERN_NAV_WHEEL_CREATE_NEW_PATTERN`: allow the navigation wheel to create a pattern
  after the last existing pattern; defaults according to detected keyboard type.
- `ENABLE_CHANNEL_RACK_CONTEXT_KNOBS`: when the Channel Rack is focused, map the first three top
  encoders to channel volume, panning, and target mixer track.
- `SLIDERS_FIRST_CONTROL_PLUGINS`: start sliders in plugin mode instead of mixer mode.
- `ENABLE_MIXER_SLIDERS_PICKUP_MODE`: prevent mixer jumps until a slider crosses its current value.
- `LAYER_CHANNEL_RACK_ENABLED` (True): adds the Channel Rack layer to the Prev long-press cycle
  (Plugin > Mixer > Channel Rack): sliders 1-8 channel volume, knobs 1-8 channel pan, slider 9 master.
- `LAYER_PICKUP_ALL` (True) / `LAYER_PICKUP_TOLERANCE` (2, in 0-127 counts): soft-takeover for channel and
  plugin sliders; a slider does nothing (LCD shows LOCK) until it reaches or crosses the current value.
- `LAYER_FOCUS_HINT` (True): window focus only flashes `<Layer> focused / Press Prev` on the LCD (ADR 0004).
- `LAYER_FOCUS_FLASH` (True) / `LAYER_FOCUS_FLASH_MS` (0) / `LAYER_FLASH_PERIOD_MS` (300): lost focus stays lost: the Prev LED blinks
  until Prev (switch to the suggested layer) or Next (dismiss) is pressed, or focus returns to the current layer's window
  (keyboard or mouse). `LAYER_FOCUS_FLASH_MS` > 0 also stops it after that long. Outside this state Prev and Next are unchanged.
- `JOG_NAME_DELAY_MS` (150): the patch name is read this long after a jog step (then once more 500 ms later), because FLEX and
  other slow plugins update it after the call returns; 0 restores the immediate read.
- `JOG_NAME_SOURCE` ('auto') / `JOG_NAME_SETTLE_MS` (1200): the patch name is taken from the window caption, then the preset name, then the
  channel name (or force one) and re-read until unchanged for the settle time. `JOG_PATCH_PREFIX` ('Patch > '): line 2 scrolls the full
  name after it; line 1 shows the pack tag, e.g. `VST1: FLEX> STR`. `[Name]` console lines list all three candidates.
- `METRO_TEMPO_MODIFIER` (True): hold Metro and turn the jog (`METRO_TEMPO_JOG_STEP`, 1 BPM) or press << >>
  (`METRO_TEMPO_SKIP_STEP`, 10 BPM) to change the tempo. A Metro tap still toggles the metronome, on release.
- `JOG_SKIP_BLANK_ROWS` (2): in FLEX, repeat a jog step that changed nothing, to cross from one pack to the next.
- `MOD_WHEEL_TO_FLEX_MOD` (True): the mod wheel drives FLEX's knob named `Mod`.
- `PITCH_BEND_TO_CHANNEL` (True): the pitch wheel bends the selected channel for FL instruments and samplers.
- `RECORD_COUNTIN_FLASH` (True) / `RECORD_LEADIN_BARS` (1) / `RECORD_BEATS_PER_BAR` (4): after Record is armed and Play pressed with the
  precount on, the Record button blinks once per beat for bars x beats at the current tempo (a visual metronome and lead-in cue), then
  stays lit while recording. Set the bars/beats to match FL's count-in; FL does not expose them. `[Rec]` console lines trace each state.
- `LAYER_FOCUS_HINT_DELAY_MS` (400): the hint appears this long after the focus change, so auto-mapper hints do not overwrite it.
- `MAX_MIXER_VOLUME`: mixer volume ceiling as a percentage. Values above 100 can overdrive levels.
- `PLUGIN_FORWARDING_MIDI_IN_PORT`: MIDI input port used for generic plugin CC forwarding.
- `ENABLE_MPC_STYLE_PADS`: assign pads in a 4x4 MPC-style channel layout.
- `ENABLE_LONG_PRESS_SUSTAIN_ON_PADS`: sustain pad notes after a long press.
- `INVERT_LED_LAYOUT`: invert the pad LED layout.

## Long press, menu, jog and LCD

- `LONG_PRESS_MS` (350): hold time for every long-press button (CATEGORY, PRESET, Part/Next, Part/Prev,
  jog, ...). Lower is snappier; below about 250 risks accidental triggers.
- `MENU_JOG_DETENT` (1) and `MENU_JOG_GUARD_MS` (120): clicks per menu step; turns ignored right after a press.
- `JOG_PARAM_TIMEOUT_S` (8) and `JOG_PARAM_STEP` (0.01): jog parameter-editing mode (arrows enter it).
- `PATCH_NAV_KEYS_PLUGINS`: plugins whose patch list is driven by real Up/Down keys (FLEX).
- `FLEX_COLUMN_PLUGINS` / `FLEX_COLUMN_KEYS`: plugins whose Left/Right arrows send keys to switch
  browse column (FLEX 2026.2 double browser); set to `()` to keep the parameter cursor.
- `PASSTHROUGH_PLUGINS`: plugins the script must not touch (Analog Lab).
- `STATUS_FLASH_MS`, `STATUS_SHOW_NOTES`: how long hints/notes flash before the status line returns.
- `STATUS_CODES`, `STATUS_ABBR`, `STATUS_FULL_MS`, `STATUS_SCROLL_MS`: LCD shortcodes (`ChanRack[2]`),
  their condensed form (`ChR2:`), how long the full form shows, and the name marquee speed.

## Latency and diagnostics

- `STRICT_LATENCY_WHILE_PLAYING`: apply the recording latency gate during playback as well.
- `DEBUG_DUMP_UNMAPPED_PLUGIN_PARAMS`: dump unmapped plugin parameters when debugging.
- `AUTO_MAP_DEBUG`: log auto-mapper filtering, ranking, and committed assignments.
- `AUTO_MAP_EXPORT_SCANS`: write completed raw scans to `vst_param_scans`.

The latency gate suppresses new auto-mapper discovery and disk export during recording. It does not
disable ordinary note, transport, or control handling.

## Auto-mapping

- `AUTO_MAP_MODE`: starting mode for new projects. Supported values are:
  - `FIXED_SLOTS`: preserve Cutoff, Resonance, LFO, and ADSR hardware identities where possible;
  - `DYNAMIC_RANKED`: fill controls from the ranked candidate list;
  - `SAVED_ONLY`: use only entries resolved from your saved maps (`vst_default_maps.json` and per-project overrides).
- `AUTO_MAP_SETTLE_TIME` (0.8): seconds a channel/plugin must remain stable before scanning.
- `AUTO_MAP_SCAN_BUDGET` (0.012): seconds of scanning allowed per idle tick.
- `AUTO_MAP_ADD_NEW_VSTS`, `AUTO_MAP_HEAL_STALE_ENTRIES`: add entries for new plugins to the JSON and
  repair entries whose parameter names changed.
- `AUTO_MAP_EXCLUDED_PLUGINS`: plugin names excluded from heuristic scanning because they have
  curated maps or do not benefit from generic mapping.

A long CATEGORY press opens the menu (Windows / Map Mode / VST Map); long-pressing Part/Next in
plugin mode cycles the mode directly. The selected mode is persisted per project using the shared
SaveData mechanism; changing the default does not override an already-persisted project choice.

## Safe editing

Use valid Python syntax and preserve the setting types. Boolean values must be `True` or `False`;
plugin exclusions should remain a `frozenset`; and timing values should be numeric. Back up a
project before changing settings that affect mixer levels or persistent mapping state.
