# CHANGELOG
# 2026-12-26  (v1.1.3-31) JOG_SKIP_BLANK_ROWS.
# 2026-12-25  (v1.1.3-30) MOD_WHEEL_TO_FLEX_MOD.
# 2026-12-25  (v1.1.3-29) PITCH_BEND_TO_CHANNEL.
# 2026-12-24  (v1.1.3-26) METRO_TEMPO_MODIFIER, METRO_TEMPO_JOG_STEP, METRO_TEMPO_SKIP_STEP.
# 2026-12-23  (v1.1.3-23) JOG_NAME_SOURCE, JOG_NAME_SETTLE_MS, JOG_PATCH_PREFIX.
# 2026-12-23  (v1.1.3-22) RECORD_COUNTIN_FLASH, RECORD_LEADIN_BARS, RECORD_BEATS_PER_BAR.
# 2026-12-23  (v1.1.3-21) LAYER_FOCUS_FLASH, LAYER_FOCUS_FLASH_MS, LAYER_FLASH_PERIOD_MS.
# 2026-12-23  (v1.1.3-20) JOG_NAME_DELAY_MS.
# 2026-12-22  (v1.1.3-19) LAYER_FOCUS_HINT_DELAY_MS.
# 2026-12-21  (v1.1.3-17) New LAYER_* switches: channel-rack layer, slider soft-takeover, focus hint (ADR 0004).
# User-settable settings to alter behavior of keyboard
import device

TRUE_IF_ESSENTIAL_KEYBOARD = 'mkII' not in device.getName()

# Set to True to allow drum pads to light up as a metronome indicator.
ENABLE_PAD_METRONOME_LIGHTS = True

# Set to True to allow transport lights to light up as a metronome indicator.
ENABLE_TRANSPORTS_METRONOME_LIGHTS = True

# Set to True to only allow visual metronome lights when audible metronome in FL Studio is enabled.
# Set to False to always enable visual metronome lights when playing/recording.
METRONOME_LIGHTS_ONLY_WHEN_METRONOME_ENABLED = False

# Set to True to enable piano roll to be focused on during playback/record. This is needed for punch buttons to work.
ENABLE_PIANO_ROLL_FOCUS_DURING_RECORD_AND_PLAYBACK = True

# Configure the port number that midi notes are forwarded to for plugins.
PLUGIN_FORWARDING_MIDI_IN_PORT = 10

# Set to True to put display text hints in all caps.
HINT_DISPLAY_ALL_CAPS = False

# Set to True to enable color bank lights. On Essential keyboards, the pad colors are set to the active channel color.
ENABLE_COLORIZE_BANK_LIGHTS = True

# Set True to also colorize the pad lights according to the active color channel (only on MKII. For Essential keyboard,
# the ENABLE_COLORIZE_BANK_LIGHTS sets this option).
ENABLE_MK2_COLORIZE_PAD_LIGHTS = True

# If True, then sliders initially control plugin. If False, sliders initially control mixer tracks.
SLIDERS_FIRST_CONTROL_PLUGINS = False

# If True, the sliders are initially ignored until they cross the initial value in the mixer. For example, if mixer
# for track 1 is set to 100% and mixer is at 50%, then mixer sliders won't do anything until they cross or match the
# value of the mixer.
ENABLE_MIXER_SLIDERS_PICKUP_MODE = True

# v1.1.3-17 layer select. Prev long-press cycles the control layer Plugin -> Mixer -> Channel Rack.
# Channel Rack layer: sliders 1-8 = channel volume, knobs 1-8 = channel pan (slider 9 stays master).
LAYER_CHANNEL_RACK_ENABLED = True
# Soft-takeover for channel and plugin sliders: a slider does nothing until it reaches (or crosses)
# the current value, so switching layer/page/plugin never makes a value jump.
LAYER_PICKUP_ALL = True
LAYER_PICKUP_TOLERANCE = 2      # 0-127 counts; 'close enough' counts as picked up
# Window focus only SUGGESTS a layer (LCD flash); it never switches anything by itself.
LAYER_FOCUS_HINT = True
# Patch name on the LCD is read this long after a jog step (plugins update it late; 0 = read at once, old behaviour).
JOG_NAME_DELAY_MS = 150
# Where the patch name comes from: 'auto' (window caption, then preset name, then channel name), or force 'caption' / 'preset' / 'channel'.
# The name is polled until it has been unchanged for JOG_NAME_SETTLE_MS (slow plugins such as FLEX keep loading after the step).
JOG_NAME_SOURCE = 'auto'
JOG_NAME_SETTLE_MS = 1200
# Line 2 of the LCD while a patch name is on show: prefix + the full name, scrolling. Line 1 gets '> PACK' (STR in 'STR Violas').
JOG_PATCH_PREFIX = 'Patch > '
# Lost focus stays lost: Prev blinks until Prev (switch to the suggested layer) or Next (dismiss) is pressed, or focus returns
# to the current layer's window. Outside that state Prev and Next keep their normal function.
LAYER_FOCUS_FLASH = True
LAYER_FOCUS_FLASH_MS = 0         # 0 = blink until resolved; > 0 = also stop after this many ms
LAYER_FLASH_PERIOD_MS = 300
LAYER_FOCUS_HINT_DELAY_MS = 400   # shown this long after the focus change, so other hints cannot overwrite it

# Record button as a count-in cue: blinks once per beat during the count-in (RECORD_LEADIN_BARS x RECORD_BEATS_PER_BAR beats at
# the current tempo), then stays lit while recording. FL does not expose the count-in length or the time signature.
RECORD_COUNTIN_FLASH = True
RECORD_LEADIN_BARS = 1
RECORD_BEATS_PER_BAR = 4

# Hold Metro and turn the jog, or press << >>, to change the tempo (steps in BPM). A Metro tap still toggles the metronome.
METRO_TEMPO_MODIFIER = True
METRO_TEMPO_JOG_STEP = 1.0
METRO_TEMPO_SKIP_STEP = 10.0

# The pitch wheel bends the selected channel (FL's own instruments and samplers). VSTs still get the MIDI message.
PITCH_BEND_TO_CHANNEL = True

# The mod wheel drives FLEX's bottom-row knob named 'Mod', whatever its position in the patch.
MOD_WHEEL_TO_FLEX_MOD = True

# FLEX's list has a blank row and a heading between packs. A jog click that changes nothing is repeated this many times
# at most (0 = off).
JOG_SKIP_BLANK_ROWS = 2

# If True, changes to the controls also update the FL hint panel when appropriate Useful if you can't visually see the
# display on keyboard and need feedback from FL Studio (i.e. plugin active but UI hidden).
ENABLE_CONTROLS_FL_HINTS = True

# If True, then enable turning nav wheel past last pattern to create a new pattern. (Default True for Essential
# keyboards)
ENABLE_PATTERN_NAV_WHEEL_CREATE_NEW_PATTERN = TRUE_IF_ESSENTIAL_KEYBOARD

# Maximum mixer volume. Set to 120 if you like to overdrive the volume.
# WARNING: You can overdrive this to a larger value, but you may blow out your speaker/headphones if you do not have
# a volume limiter (like some studio monitors). So, do be careful.  I do not recommend values over 120, though it is
# certainly possible.
MAX_MIXER_VOLUME = 100

# Visibility toggle functionality has been removed from the script.

# If True, the pads will assign to the channel rack tracks as follows:
#
#  1   2   3   4
#  5   6   7   8
#  9  10  11  12
# 13  14  15  16
#
# This is useful if you prefer an MPC style assignment where the channel rack tracks contain sample chops.
ENABLE_MPC_STYLE_PADS = False

# If enabled, this will switch the behavior of long pressing on the pads to sustaining the note being played. This
# is particularly useful for MPC style pads that play loops.
# Re-mapping a pad note will still work by holding the record button and pressing the pad button.
ENABLE_LONG_PRESS_SUSTAIN_ON_PADS = False

# If True, this will treat the pad LED layout the same as 88-key which is inverted.
INVERT_LED_LAYOUT = False

DEBUG_DUMP_UNMAPPED_PLUGIN_PARAMS = False

# When True and the Channel Rack window is focused, the first three top-row
# encoders control the selected channel's Volume, Panning and Target Mixer
# track (the "subtle" Channel Rack strip controls). Remaining knobs keep
# their normal plugin / mixer behaviour. This works alongside the menu
# (Channel > Volume / Panning / Target Mix) so both deliberate and live
# control are available.
ENABLE_CHANNEL_RACK_CONTEXT_KNOBS = True

# When True, treat any playback as critical for the latency gate (in addition
# to recording). Default False so normal play stays fully featured.
STRICT_LATENCY_WHILE_PLAYING = False

# --------------------[ Automatic VST parameter mapper ]---------------------------------------
# Controls how the 4 generic "Param" knobs (and, in DYNAMIC_RANKED mode, every auto-mapped knob/
# slider) get filled in for a plugin with no hand-curated entry in arturia_native_plugins.py.
#
# 'FIXED_SLOTS' (default): knobs 1-4 and both slider ADSR quads keep their fixed hardware-label
#   identity (Cutoff/Resonance/LFO Rate/LFO Amt, Attack/Decay/Sustain/Release x2) exactly as
#   printed on the keyboard. Only the 4 generic Param knobs are filled from the gated/ranked
#   candidate pool.
# 'DYNAMIC_RANKED': fixed identity is dropped entirely. All auto-mapped knobs/sliders are filled
#   in ranked order from the same gated/ranked candidate pool - a knob printed "Resonance" may
#   show something else if nothing resonance-like is highly ranked for this patch.
#
# This is only the STARTING default for a new project - the mode can be toggled live with a long
# press of the CATEGORY button, and whatever you toggle it to is persisted per-project (see
# arturia_auto_mapper.py / arturia_savedata.py), so different projects can settle on different
# modes as you curate sounds per VST over time.
AUTO_MAP_MODE = 'FIXED_SLOTS'

# How long (seconds) a newly selected channel/plugin must stay unchanged before the auto-mapper
# analyzes it and commits a new mapping. Prevents remapping mid-scroll while browsing presets.
AUTO_MAP_SETTLE_TIME = 0.8

# Seconds of scanning per idle tick (higher = faster map on big plugins, but may stutter a slow PC).
AUTO_MAP_SCAN_BUDGET = 0.012

# If True, logs the auto-mapper's candidate filtering and ranking process via debug.log (requires
# debug.DEBUG = True in debug.py to actually print).
AUTO_MAP_DEBUG = True

# If True (default), every completed parameter scan is dumped to vst_param_scans/<plugin>.json -
# a passive way to build up a personal library of what each plugin exposes, useful as raw material
# for curating vst_maps/vst_default_maps.json. Set to False to disable.
AUTO_MAP_EXPORT_SCANS = True

# If True (default), a plugin with no entry in vst_maps/vst_default_maps.json gets one written
# automatically from its heuristic top-16 (marked "auto": true) the first time it is scanned.
AUTO_MAP_ADD_NEW_VSTS = True

# If True (default), an existing entry in vst_default_maps.json whose names no longer match what the
# plugin reports gets just those unresolved slots rewritten from the heuristic (stamped "healed").
# Add "locked": true to an entry to stop it from ever being touched.
AUTO_MAP_HEAL_STALE_ENTRIES = True

# Plugins excluded from auto-mapping entirely - either they already have hand-curated mappings in
# arturia_native_plugins.py, or they're simple/stock enough that generic auto-mapping doesn't add
# value. Add more names here as needed.
AUTO_MAP_EXCLUDED_PLUGINS = frozenset({
    'FLEX', 'FPC', 'FL Keys', 'Sytrus', 'GMS', 'Harmless', 'Harmor',
    'Morphine', '3x Osc', 'Fruity DX10', 'BASSDRUM', 'Fruit kick',
    'MiniSynth', 'PoiZone', 'Sakura',
})


# ---------------------------------------------------------------------------------------------
# LCD status line: the last real activity stays on screen under a shortcode showing where you are.
# Unmapped buttons / notes flash briefly and the previous activity returns.
STATUS_FLASH_MS = 2500          # how long a new hint shows full-width before the status page returns
STATUS_SHOW_NOTES = True        # flash notes / pad hits briefly (does not replace the last activity)
STATUS_CODES = {                # LCD shortcodes; the number in [ ] is the channel / track / pattern
    'browser': 'Browser', 'plugin': 'VST', 'channel_rack': 'ChanRack', 'piano_roll': 'PianoRoll',
    'playlist': 'Playlist', 'mixer': 'Mixer', 'other': 'FL',
}

# Jog in a plugin window: default = step patches. Arrow Left/Right move a cursor over the 16 mapped
# knobs/sliders (jog then edits that parameter); stepping past either end returns to patch mode.
JOG_PARAM_TIMEOUT_S = 8         # idle seconds in parameter mode before the jog returns to patch stepping (0 = never)
JOG_PARAM_STEP = 0.01           # value change per jog click while editing a parameter (0-1 scale)
# Plugins whose patch list is driven by real Up/Down keystrokes instead of FL's preset calls.
PATCH_NAV_KEYS_PLUGINS = ('FLEX',)
# FLEX 2026.2+ double browser: Left/Right arrows send real Left/Right keys (jog = Up/Down) to switch column.
# Set to () to keep the arrows as the parameter cursor in FLEX.
# FLEX_COLUMN_PLUGINS = ('FLEX',)
FLEX_COLUMN_PLUGINS = ()

FLEX_COLUMN_KEYS = ('left', 'right')
# Focus the plugin editor before sending FLEX's Left/Right (needed when keystroke injection is unavailable).
FLEX_FOCUS_EDITOR = False
# FLEX columns use FL's own ui calls. FLEX_PROBE=True: each '>' press tries the next pair below (watch which
# one switches FLEX's column, see the console/LCD 'probe N/M'), then fix FLEX_NATIVE_* and set FLEX_PROBE=False.
FLEX_PROBE = False
FLEX_PROBE_CALLS = (('ui.left', 'ui.right'), ('ui.jog:-1', 'ui.jog:1'), ('ui.selectWindow:1', 'ui.selectWindow:0'),
                    ('ui.up', 'ui.down'), ('ui.previous', 'ui.next'), ('ui.jog2:-1', 'ui.jog2:1'),
                    ('ui.moveJog:-1', 'ui.moveJog:1'), ('ui.strip:-1', 'ui.strip:1'))
FLEX_NATIVE_LEFT = 'wsh:{LEFT}'
FLEX_NATIVE_RIGHT = 'wsh:{RIGHT}'
# True: the jog press in FLEX sends Enter through Windows Script Host (wscript SendKeys).
FLEX_WSH = False
# 'file' (default): write flex_keys.cmd for Patch\flex_keys_helper.ps1 to press; 'powershell' / 'vbs' need FL to be
# allowed to start processes (it usually is not).
FLEX_WSH_ENGINE = 'file'
# Hold time for every long-press button (CATEGORY, PRESET, Part/Next, jog ...). Lower = snappier.
LONG_PRESS_MS = 350

# Plugins that do their own thing with the KeyLab (e.g. Analog Lab mode): this script stays out of the
# way completely - no auto-mapping, no jog/arrow capture, knobs/faders/buttons are forwarded as plain
# MIDI CCs exactly like the original script. Case-insensitive substring match on the plugin name.
PASSTHROUGH_PLUGINS = ('analog lab',)

# Menu jog: clicks per menu step (1 = every click; 2 = less twitchy). Turns within 250 ms of a press are ignored.
MENU_JOG_DETENT = 1
MENU_JOG_GUARD_MS = 120         # ignore jog turns this long right after a press (click wobble)

# LCD line 1: full name (e.g. 'ChanRack[2] Samp') for STATUS_FULL_MS, then it condenses to 'ChR2: Sampler'
# and a long name scrolls left/right while idle.
STATUS_FULL_MS = 1500
STATUS_SCROLL_MS = 350
STATUS_ABBR = {'Browser': 'Brw', 'VST': 'VST', 'ChanRack': 'ChR', 'PianoRoll': 'PnR',
               'Playlist': 'PL', 'Mixer': 'Mix', 'FL': 'FL'}
