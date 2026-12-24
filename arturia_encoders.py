# CHANGELOG
# 2026-12-24  (v1.1.3-27) Built-in maps are kept out of the auto-mapper by original plugin name; [Map] console line.
# 2026-12-23  (v1.1.3-21) Lost focus stays lost: when the focused window suggests another layer the hint shows and Prev blinks
#             until Prev (switch) or Next (dismiss) is pressed, or focus returns to the current layer's window; a short Prev
#             press in that state switches to the suggested layer (TryLayerCapture). Outside it Prev/Next are untouched.
# 2026-12-22  (v1.1.3-19) Layer switch now shows 'Layer / Plugin|Mixer|ChanRack' (the old text was cut to 'CHANNEL' for both
#             Plugin and Channel Rack); the focus hint is shown after LAYER_FOCUS_HINT_DELAY_MS (TickLayerHint from OnIdle)
#             so auto-mapper hints no longer overwrite it; [Layer] / [Focus] console lines.
# 2026-12-21  (v1.1.3-17) Channel Rack control layer (sliders = channel volume, knobs = pan, pages of 8); Prev long-press
#             cycles Plugin > Mixer > Channel Rack; soft-takeover on channel and plugin sliders; NotifyFocusChange()
#             flashes a layer suggestion on the LCD and never switches by itself.

from typing import Any, Dict, List, Optional, Tuple

import channels
import device
import general
import midi
import mixer
import patterns
import transport
import ui

import arturia_leds
import arturia_midi
import arturia_native_plugins
import arturia_auto_mapper
from arturia_status import get_instance as get_status
import config
from arturia_display import ArturiaDisplay
from arturia_leds import ArturiaLights
from debug import log, status as debug_status

SCRIPT_VERSION = general.getVersion()

# FL Studio's internal window ID for the plugin editor window. Used with
# ui.getFocused() to check whether a native plugin's editor is currently
# the focused window (mirrors Image-Line's own KeyLab Essential script).
WID_PLUGIN = 5

if SCRIPT_VERSION >= 8:
    import plugins


def _auto_generate_knobs_mapping(plugin_idx):
    if SCRIPT_VERSION < 8:
        return False
    params = _get_param_names(plugin_idx)
    map_idx = [
        _find_parameter_index(params, 'cutoff', 'filter', '1'),
        _find_parameter_index(params, 'resonance', 'filter', '1'),
        _find_parameter_index(params, 'lfo', 'delay', '1'),
        _find_parameter_index(params, 'lfo', 'rate', '1'),
        _find_parameter_index(params, 'macro', '1'),
        _find_parameter_index(params, 'macro', '2'),
        _find_parameter_index(params, 'macro', '3'),
        _find_parameter_index(params, 'macro', '4'),
        _find_parameter_index(params, 'chorus'),
    ]
    for idx in map_idx:
        if idx >= 0:
            return map_idx
    return []


def _get_param_names(plugin_idx):
    return [plugins.getParamName(i, plugin_idx).lower() for i in range(plugins.getParamCount(plugin_idx))]


def _find_parameter_index(parameter_names, *keywords):
    candidates = list(enumerate(parameter_names))
    for keyword in keywords:
        keyword = keyword.lower()
        if len(candidates) <= 1:
            break
        next_candidates = []
        for val in candidates:
            if keyword in val[1]:
                next_candidates.append(val)
        candidates = next_candidates
    return candidates[0][0] if candidates else -1


class ArturiaInputControls:
    """ Manges what the sliders/knobs control on an Arturia Keyboard.

     On the Arturia KeyLab 61 Keyboard, there is a row of 9 encoders and 9 sliders. Plugins may have
     more than 9 encoders/sliders. As such, we will allow mapping the Next/Previous buttons to
     different "pages".
     """
    INPUT_MODE_CHANNEL_PLUGINS = 0
    INPUT_MODE_MIXER_OVERVIEW = 1
    INPUT_MODE_CHANNEL_RACK = 2     # v1.1.3-17
    MODE_NAMES = {
        INPUT_MODE_CHANNEL_PLUGINS: 'Channel Plugin',
        INPUT_MODE_MIXER_OVERVIEW: 'Mixer Panel',
        INPUT_MODE_CHANNEL_RACK: 'Channel Rack',
    }
    LAYER_SHORT = {
        INPUT_MODE_CHANNEL_PLUGINS: 'Plugin',
        INPUT_MODE_MIXER_OVERVIEW: 'Mixer',
        INPUT_MODE_CHANNEL_RACK: 'ChanRack',
    }
    MAX_NUM_PAGES = 16   # Bank 0-F for plugins and 0 - 127 for mixer

    # Auto-discovered parameter fallback caps. 16 total: params 0-7 -> knobs 1-8, params 8-15 ->
    # sliders 1-8. MAX_PARAM_SCAN is a safety ceiling so a plugin with hundreds of parameters
    # doesn't turn a single OnIdle tick into a slow scan.
    @staticmethod
    def _to_rec_value(value, limit=midi.FromMIDI_Max):
        return int((value / 127.0) * limit)

    def _set_mixer_param(self, param_id, value, incremental=False, track_index=0, plugin_index=0):
        event_id = mixer.getTrackPluginId(track_index, plugin_index) + param_id
        if incremental:
            value = channels.incEventValue(event_id, value, 0.01)
        else:
            max_val = int(12800 * config.MAX_MIXER_VOLUME / 100.0)
            value = ArturiaInputControls._to_rec_value(value, limit=max_val)

        general.processRECEvent(
            event_id, value, midi.REC_UpdateValue | midi.REC_UpdatePlugLabel | midi.REC_ShowHint
                             | midi.REC_UpdateControl | midi.REC_SetChanged)
        if incremental:
            self._check_and_show_hint()

    def _update_knob_value(self, status, control_num, delta):
        value = 64
        key = (channels.selectedChannel(), status, control_num)
        if key in self._plugin_knob_map:
            value = self._plugin_knob_map[key]
        value = min(127, max(0, value + delta))
        self._plugin_knob_map[key] = value
        return value

    def _get_current_toggle_values(self):
        key = (channels.selectedChannel(), self._current_index_plugin)
        if key in self._plugin_toggle_map:
            return self._plugin_toggle_map[key]
        return [False] * 9

    def _update_toggle_value(self, plugin_index, button_index):
        bank_values = [False] * 9
        key = (channels.selectedChannel(), plugin_index)
        if key in self._plugin_toggle_map:
            bank_values = self._plugin_toggle_map[key]
        bank_values[button_index] = not bank_values[button_index]
        self._plugin_toggle_map[key] = bank_values
        return 127 if bank_values[button_index] else 0

    def __init__(self, paged_display, lights):
        self._paged_display = paged_display
        self._lights = lights
        self._mixer_knobs_panning = True
        self._current_mode = ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW

        if config.SLIDERS_FIRST_CONTROL_PLUGINS:
            # Set the initial mode to plugins if requested.
            self._current_mode = ArturiaInputControls.INPUT_MODE_CHANNEL_PLUGINS

        self._plugin_knob_map = {}
        self._plugin_toggle_map = {}
        # Arturia keyboards only have 9 sliders
        self._mixer_slider_initial_values = [-1]*9
        # v1.1.3-17: channel layer page, and soft-takeover state for channel/plugin sliders
        self._current_index_channel = 0
        self._pickup_state: Dict[Tuple[Any, ...], int] = {}
        self._pickup_ctx: Tuple[Any, ...] = ()
        self._focus_hint_due: Optional[Tuple[int, int]] = None   # (due ms, suggested layer)
        self._layer_capture: Optional[Tuple[int, int]] = None   # (deadline ms or 0 = none, layer) while Prev blinks
        self._flash_on = False
        self._flash_next_ms = 0

        self._last_hint_time_ms = 0
        self._last_dumped_plugin_name = None

        self._current_index_mixer = 0
        self._current_index_plugin = 0

        # So _commit can announce "Saved Map" / "No Saved Map" on the LCD when a plugin loads.
        arturia_auto_mapper.get_instance().set_display_hint_fn(self._display_hint)

    def ToggleCurrentMode(self):
        self._set_layer(self._next_layer())   # v1.1.3-17: Plugin -> Mixer -> Channel Rack

    def _set_layer(self, layer: int) -> None:
        self._current_mode = layer
        self._focus_hint_due = None
        self._end_layer_capture(restore_led=False)   # _update_lights() below sets the real LED state
        layer_name = ArturiaInputControls.LAYER_SHORT[layer]
        log('Layer', 'switched to %s (mode=%d)' % (layer_name, layer))
        self._display_hint('Layer', layer_name, fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        self._update_lights()
        self._reset_sliders_pickup_status()

    def ToggleKnobMode(self):
        if self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW:
            self._mixer_knobs_panning = not self._mixer_knobs_panning
            mode = 'Panning' if self._mixer_knobs_panning else 'Stereo Sep.'
            self._display_hint('Knobs Control', mode, fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
            self._update_lights()
        else:
            # TODO: Toggle knob mode for Plugin mode.
            # Maybe increment channel ?
            self._display_hint('Not implemented', 'TODO')

    def NextControlsPage(self):
        if self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_RACK:
            self._page_channels(1)   # v1.1.3-17
            return
        if self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW:
            self._current_index_mixer = (self._current_index_mixer + 1) % ArturiaInputControls.MAX_NUM_PAGES
            self._display_mixer_update_hint()
        else:
            self._current_index_plugin = (self._current_index_plugin + 1) % ArturiaInputControls.MAX_NUM_PAGES
            self._display_plugin_update_hint()
        self._update_lights()
        self._reset_sliders_pickup_status()

    def IsPluginMode(self):
        """Return whether the hardware controls are currently assigned to VST parameters."""
        return self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_PLUGINS

    def PrevControlsPage(self):
        if self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_RACK:
            self._page_channels(-1)   # v1.1.3-17
            return
        if self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW:
            self._current_index_mixer = (self._current_index_mixer - 1) % ArturiaInputControls.MAX_NUM_PAGES
            self._display_mixer_update_hint()
        else:
            self._current_index_plugin = (self._current_index_plugin - 1) % ArturiaInputControls.MAX_NUM_PAGES
            self._display_plugin_update_hint()
        self._update_lights()
        self._reset_sliders_pickup_status()

    def _display_mixer_update_hint(self):
        begin_track = self._current_index_mixer * 8 + 1
        end_track = (self._current_index_mixer + 1) * 8
        self._display_hint('Controlling',
                           'Tracks %d - %d' % (begin_track, end_track),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)

    def _display_plugin_update_hint(self):
        self._display_hint('Parameter Bank', '%2d / %2d' % (self._current_index_plugin + 1,
                                                             ArturiaInputControls.MAX_NUM_PAGES),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)

    def ProcessKnobInput(self, event, knob_index, delta):
        # Context-sensitive Channel Rack strip controls (vol / pan / target mix)
        # when the Channel Rack window is focused. Lives alongside the menu path
        # (Channel > Volume / Panning / Target Mix) so both deliberate and live
        # control are available.
        if (getattr(config, 'ENABLE_CHANNEL_RACK_CONTEXT_KNOBS', True)
                and knob_index in (0, 1, 2)
                and self._channel_rack_is_focused()):
            self._process_channel_rack_context_knob(knob_index, delta)
            return self

        if (self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_PLUGINS
            and knob_index == 7
            and arturia_auto_mapper.get_instance().IsEncoder8VolumeOverrideEnabled()):
            self._process_plugin_volume_event(event, delta)
            return self
        if self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_RACK:
            self._process_knobs_channel_pan(knob_index, delta)   # v1.1.3-17
            return self
        if self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW:
            self._process_knobs_mixer_track(knob_index, delta)
        else:
            self._process_plugin_knob_event(event, knob_index, delta)
        return self

    def _channel_rack_is_focused(self):
        try:
            return bool(ui.getFocused(midi.widChannelRack))
        except Exception:
            return False

    def _process_channel_rack_context_knob(self, knob_index, delta):
        """Knob 0 = channel volume, 1 = pan, 2 = target mixer track."""
        try:
            ch = channels.selectedChannel()
            if ch < 0:
                return
            if knob_index == 0:
                vol = max(0.0, min(1.0, channels.getChannelVolume(ch) + (delta / 100.0)))
                channels.setChannelVolume(ch, vol)
                self._display_hint(channels.getChannelName(ch)[:16],
                                   'Vol %d%%' % int(vol * 100))
            elif knob_index == 1:
                pan = max(-1.0, min(1.0, channels.getChannelPan(ch) + (delta / 100.0)))
                channels.setChannelPan(ch, pan)
                self._display_hint(channels.getChannelName(ch)[:16],
                                   'Pan %+d%%' % int(pan * 100))
            elif knob_index == 2:
                max_track = mixer.trackCount() - 2
                prev = channels.getTargetFxTrack(ch)
                target = prev + delta
                if target < 0:
                    target = max_track
                elif target > max_track:
                    target = 0
                channels.setTargetFxTrack(ch, target)
                label = 'MASTER' if target == 0 else ('Mix %d' % target)
                self._display_hint(channels.getChannelName(ch)[:16], label)
        except Exception as exc:
            log('ChannelRackCtx', 'knob %d failed: %s' % (knob_index, repr(exc)))


    def _is_slider_picked_up(self, track_index, value):
        if not config.ENABLE_MIXER_SLIDERS_PICKUP_MODE:
            return True
        slider_index = 8
        if track_index > 0:
            slider_index = (track_index - 1) % 8
        initial_value = self._mixer_slider_initial_values[slider_index]
        if initial_value < 0:
            self._mixer_slider_initial_values[slider_index] = value
            return value == int(127.0 * mixer.getTrackVolume(track_index))

        daw_value = int(127.0 * mixer.getTrackVolume(track_index))
        if (initial_value <= daw_value <= value) or (value <= daw_value <= initial_value):
            self._mixer_slider_initial_values[slider_index] = 256
        return self._mixer_slider_initial_values[slider_index] > 255

    def _reset_sliders_pickup_status(self):
        self._mixer_slider_initial_values = [-1]*9
        self._pickup_state = {}   # v1.1.3-17

    # ---- v1.1.3-17: layer select, soft-takeover, focus hint -----------------------------------
    def _layer_order(self) -> List[int]:
        order = [ArturiaInputControls.INPUT_MODE_CHANNEL_PLUGINS,
                 ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW]
        if getattr(config, 'LAYER_CHANNEL_RACK_ENABLED', True):
            order.append(ArturiaInputControls.INPUT_MODE_CHANNEL_RACK)
        return order

    def _next_layer(self) -> int:
        order = self._layer_order()
        try:
            pos = order.index(self._current_mode)
        except ValueError:
            pos = -1
        return order[(pos + 1) % len(order)]

    def _channel_bank_page(self) -> int:
        """Page (groups of 8) used for the bank buttons / bank lights."""
        if self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_RACK:
            return self._current_index_channel
        return self._current_index_mixer

    def _page_channels(self, step: int) -> None:
        count = channels.channelCount()
        pages = max(1, (count + 7) // 8)
        self._current_index_channel = (self._current_index_channel + step) % pages
        first = self._current_index_channel * 8 + 1
        last = max(first, min(count, first + 7))
        self._display_hint('Controlling', 'Channels %d - %d' % (first, last),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        self._update_lights()
        self._reset_sliders_pickup_status()

    def _slider_gate(self, key: Tuple[Any, ...], hw: int, target: float) -> bool:
        """Soft-takeover. True once the slider is close to, or has crossed, the target (0-1).
        State is kept per key and cleared on layer/page/plugin change."""
        if not getattr(config, 'LAYER_PICKUP_ALL', True):
            return True
        picked = -1
        tgt = int(round(max(0.0, min(1.0, target)) * 127))
        tol = int(getattr(config, 'LAYER_PICKUP_TOLERANCE', 2))
        last = self._pickup_state.get(key)
        if last == picked:
            return True
        if abs(hw - tgt) <= tol or (last is not None and (last - tgt) * (hw - tgt) <= 0):
            self._pickup_state[key] = picked
            return True
        self._pickup_state[key] = hw
        return False

    def _pickup_context(self, ctx: Tuple[Any, ...]) -> None:
        """Forget pickup state when the target context (channel / plugin / bank) changed."""
        if ctx != self._pickup_ctx:
            self._pickup_ctx = ctx
            self._pickup_state = {}

    def _process_sliders_channel_volume(self, slider_index: int, value: int) -> None:
        ch = self._current_index_channel * 8 + slider_index
        if ch < 0 or ch >= channels.channelCount():
            self._display_hint('No channel', '%d' % (ch + 1))
            return
        name = channels.getChannelName(ch)[:16]
        if not self._slider_gate(('ch', ch), value, channels.getChannelVolume(ch)):
            self._display_hint(name, 'Vol %d%% LOCK' % int(channels.getChannelVolume(ch) * 100),
                               fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
            return
        vol = max(0.0, min(1.0, value / 127.0))
        channels.setChannelVolume(ch, vol)
        self._display_hint(name, 'Vol %d%%' % int(vol * 100), fl_hint=config.ENABLE_CONTROLS_FL_HINTS)

    def _process_knobs_channel_pan(self, knob_index: int, delta: int) -> None:
        if knob_index < 8:
            ch = self._current_index_channel * 8 + knob_index
        else:
            ch = channels.selectedChannel()   # knob 9 = the selected channel
        if ch < 0 or ch >= channels.channelCount():
            self._display_hint('No channel', '%d' % (ch + 1))
            return
        pan = max(-1.0, min(1.0, channels.getChannelPan(ch) + delta / 100.0))
        channels.setChannelPan(ch, pan)
        self._display_hint(channels.getChannelName(ch)[:16], 'Pan %+d%%' % int(pan * 100),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)

    def NotifyFocusChange(self, window: Any) -> None:
        """Focus only suggests a layer: a short LCD flash, nothing is switched or moved.
        The flash is queued and shown by TickLayerHint after a short delay, so hints the auto-mapper
        shows when a plugin gains focus cannot overwrite it."""
        if not getattr(config, 'LAYER_FOCUS_HINT', True):
            return
        wanted = None if window is None else {
            WID_PLUGIN: ArturiaInputControls.INPUT_MODE_CHANNEL_PLUGINS,
            getattr(midi, 'widMixer', 0): ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW,
            getattr(midi, 'widChannelRack', 1): ArturiaInputControls.INPUT_MODE_CHANNEL_RACK,
        }.get(window)
        log('Focus', 'window=%s suggests layer=%s, current layer=%s' % (window, wanted, self._current_mode))
        if wanted == self._current_mode:      # focus is back on the current layer's window: no longer lost
            self._focus_hint_due = None
            self._end_layer_capture()
            return
        if wanted is None or wanted not in self._layer_order():
            return                            # a window with no layer: a lost focus stays lost
        delay = int(getattr(config, 'LAYER_FOCUS_HINT_DELAY_MS', 400))
        self._focus_hint_due = (int(ArturiaDisplay.time_ms()) + delay, wanted)

    def _end_layer_capture(self, restore_led: bool = True) -> None:
        """Ends the temporary Prev capture; Prev's LED goes back to its normal meaning (Mixer layer = lit)."""
        if self._layer_capture is None:
            return
        self._layer_capture = None
        self._flash_on = False
        if restore_led:
            self._lights.SetLights({ArturiaLights.ID_BANK_PREVIOUS: ArturiaLights.AsOnOffByte(
                self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW)})

    def _capture_expired(self, now: int) -> bool:
        cap = self._layer_capture
        if cap is None:
            return True
        return cap[1] == self._current_mode or (cap[0] > 0 and now >= cap[0])

    def TryLayerCapture(self) -> bool:
        """A short Prev press while focus is lost switches to the suggested layer. Returns True when it did, so
        the caller skips Prev's normal action. With no lost focus this is a no-op (Prev is never hijacked)."""
        cap = self._layer_capture
        if cap is None:
            return False
        if self._capture_expired(int(ArturiaDisplay.time_ms())):
            self._end_layer_capture()
            return False
        log('Layer', 'Prev press captured -> %s' % ArturiaInputControls.LAYER_SHORT[cap[1]])
        self._set_layer(cap[1])
        return True

    def TryLayerDismiss(self) -> bool:
        """A Next press while focus is lost dismisses the blink and keeps the current layer (Next's normal action
        is skipped once). With no lost focus this is a no-op."""
        if self._layer_capture is None:
            return False
        log('Layer', 'Next press dismissed the focus hint')
        self._end_layer_capture()
        return True

    def TickLayerHint(self) -> None:
        """Called from OnIdle: blinks Prev while focus is lost, shows a queued focus hint when due."""
        now = int(ArturiaDisplay.time_ms())
        if self._layer_capture is not None:
            if self._capture_expired(now):
                self._end_layer_capture()
            elif now >= self._flash_next_ms:
                self._flash_on = not self._flash_on
                self._flash_next_ms = now + int(getattr(config, 'LAYER_FLASH_PERIOD_MS', 300))
                self._lights.SetLights({ArturiaLights.ID_BANK_PREVIOUS: ArturiaLights.AsOnOffByte(self._flash_on)})
        due = self._focus_hint_due
        if due is None or now < due[0]:
            return
        self._focus_hint_due = None
        wanted = due[1]
        if wanted == self._current_mode:
            return
        log('Focus', 'hint shown: %s focused' % ArturiaInputControls.LAYER_SHORT[wanted])
        self._display_hint(ArturiaInputControls.LAYER_SHORT[wanted] + ' focused', 'Press Prev',
                           transient=True)
        if getattr(config, 'LAYER_FOCUS_FLASH', True):
            flash_ms = int(getattr(config, 'LAYER_FOCUS_FLASH_MS', 0))
            self._layer_capture = (now + flash_ms if flash_ms > 0 else 0, wanted)
            self._flash_on = False
            self._flash_next_ms = 0

    def _process_sliders_track_volume(self, slider_index, value):
        track_index = (self._current_index_mixer * 8 + slider_index) + 1
        track_name = 'Track  %d' % track_index
        if slider_index == 8:
            track_index = 0
            track_name = 'Master Track'

        if self._is_slider_picked_up(track_index, value):
            self._set_mixer_param(getattr(midi, 'REC_Mixer_Vol'), value, track_index=track_index)
            volume = int((value / 127.0) * config.MAX_MIXER_VOLUME)
            self._display_hint(track_name, 'Volume: %d%%' % volume)
        else:
            volume = int(mixer.getTrackVolume(track_index) * config.MAX_MIXER_VOLUME)
            self._display_hint(track_name, 'Volume: %d%% LOCK' % volume)

    def _process_plugin_slider_event(self, event, index, value):
        status = 176 + self._current_index_plugin
        data1 = 35 + index

        if self._try_native_plugin_slider(event, index, value):
            return

        data2 = value
        message = status + (data1 << 8) + (data2 << 16) + (arturia_midi.PLUGIN_PORT_NUM << 24)
        device.forwardMIDICC(message, 2)
        pretty_value = int((value / 127) * 100)
        self._display_hint('Slider %d Ch: %2d' % (index + 1, self._current_index_plugin + 1),
                           '%3d%%  [%02X %02X %02X]' % (pretty_value, status, data1, data2),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        # Modify event so that it lines up with the sent message
        event.data1 = data1
        event.data2 = data2
        event.status = status
        event.handled = False

    def _trace_map(self, plugin_name):
        """One console line whenever the plugin or bank behind the knobs changes: which map is in use."""
        name = arturia_native_plugins.resolve_name(plugin_name)
        bank = self._current_index_plugin
        key = (plugin_name, name, bank)
        if key == getattr(self, '_map_trace_key', None):
            return
        self._map_trace_key = key
        builtin = bank == 0 and arturia_native_plugins.is_native_plugin(name)
        debug_status('Map', 'focused=%r lookup=%r bank=%d -> %s' % (
            plugin_name, name, bank + 1, 'built-in' if builtin else 'auto'))

    def _maybe_dump_unmapped_plugin(self, plugin_name):
        """If config.DEBUG_DUMP_UNMAPPED_PLUGIN_PARAMS is enabled, print the
        full parameter list of a not-yet-mapped focused plugin to FL's script
        output console, once per focus change (not on every knob tick)."""
        if not getattr(config, 'DEBUG_DUMP_UNMAPPED_PLUGIN_PARAMS', False):
            return
        if plugin_name == self._last_dumped_plugin_name:
            return
        self._last_dumped_plugin_name = plugin_name
        arturia_native_plugins.dump_current_plugin_params()

    def MaybeInterrogatePlugin(self, now_ms):
        """Called from OnIdle. Forwards to arturia_auto_mapper, the single owner of the settle
        timer, the gate/rank pipeline, and the committed active map - this class no longer keeps
        its own parallel copy of any of that, it only reads the result via GetKnobParam/
        GetSliderParam in _try_native_plugin_knob/_try_native_plugin_slider below."""
        if SCRIPT_VERSION < 8:
            return
        if not ui.getFocused(WID_PLUGIN):
            # Never stall a scan already running just because focus moved (the old behaviour made
            # the map look "stuck" until you clicked back into the plugin window).
            mapper = arturia_auto_mapper.get_instance()
            if mapper.IsScanning():
                mapper.Idle(now_ms)
            return
        channel_number = channels.channelNumber()
        try:
            # Same lookup _try_native_plugin_knob/_try_native_plugin_slider already use and have
            # proven reliable, rather than the plugins.getPluginName(useGlobalIndex=True) variant
            # this used before, which was untested here and is the leading suspect for silent
            # failures (nothing gets logged if it throws or returns something unexpected).
            plugin_name = ui.getFocusedPluginName()
        except Exception as e:
            log('AutoMapper', 'getFocusedPluginName() raised %s' % repr(e))
            return
        if not plugin_name:
            log('AutoMapper', 'No focused plugin name (channel %d)' % channel_number)
            return
        if arturia_native_plugins.resolve_name(plugin_name) in config.AUTO_MAP_EXCLUDED_PLUGINS:
            log('AutoMapper', '%s is in AUTO_MAP_EXCLUDED_PLUGINS - skipped' % plugin_name)
            return
        mapper = arturia_auto_mapper.get_instance()
        mapper.NotifyChannelPlugin(channel_number, plugin_name, now_ms)
        mapper.Idle(now_ms)

    def _try_native_plugin_slider(self, event, index, value):
        """Attempt to drive a recognized native FL plugin's parameter directly
        from a fader/slider (index 0-8), bypassing MIDI CC forwarding.
        Returns True if handled."""
        if SCRIPT_VERSION < 8:
            return False
        if not ui.getFocused(WID_PLUGIN):
            return False

        if arturia_auto_mapper.is_passthrough(ui.getFocusedPluginName()):
            return False
        if arturia_auto_mapper.get_instance().LearnOnControl('slider', index):
            event.handled = True
            return True
        plugin_name = ui.getFocusedPluginName()
        control_key = str(224 + index)
        # Hand-curated maps describe the first bank only. Later banks are supplied by the
        # auto-mapper and must still be applied directly to the VST rather than forwarded as a
        # raw CC, otherwise Part/Bank paging appears to work but controls the wrong thing.
        param_index = None
        if self._current_index_plugin == 0:
            param_index = arturia_native_plugins.get_param_index(plugin_name, control_key)
        if param_index is None:
            self._maybe_dump_unmapped_plugin(plugin_name)
            param_index = arturia_auto_mapper.get_instance().GetSliderParam(
                channels.channelNumber(), index, self._current_index_plugin)
        self._trace_map(plugin_name)
        log('NativeSlider', 'bank=%d idx=%d plugin=%s -> param=%s' % (
            self._current_index_plugin, index, plugin_name, param_index))
        if param_index is None or param_index < 0:
            return False

        plugin_idx = channels.channelNumber()
        # v1.1.3-17: soft-takeover so a new plugin/bank/layer never makes the value jump
        self._pickup_context((plugin_idx, plugin_name, self._current_index_plugin))
        if not self._slider_gate(('pl', param_index), value, plugins.getParamValue(param_index, plugin_idx)):
            self._display_hint(plugins.getParamName(param_index, plugin_idx),
                               '%d%% LOCK' % round(100 * plugins.getParamValue(param_index, plugin_idx)),
                               fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
            event.handled = True
            return True
        plugins.setParamValue(value / 127.0, param_index, plugin_idx)
        param_name = plugins.getParamName(param_index, plugin_idx)
        param_value = round(100 * plugins.getParamValue(param_index, plugin_idx))
        self._display_hint(param_name, '%s%%' % param_value,
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        event.handled = True
        return True

    def _process_plugin_knob_event(self, event, index, delta):
        if index == 8:
            # Encoder 9 is silent in DAW Mode on the original KeyLab Essential 61.
            # The attempted User-mode/CC85 workaround is not reliable and remains disabled.
            event.handled = True
            return

        status = 176 + self._current_index_plugin
        data1 = 16 + index
        data2 = self._update_knob_value(status, data1, delta)

        # Try driving a recognized native FL plugin (FLEX, Sytrus, Harmor, etc.)
        # directly by parameter index before falling back to generic CC
        # forwarding on the plugin port.
        if self._try_native_plugin_knob(event, index, data2):
            return

        message = status + (data1 << 8) + (data2 << 16) + (arturia_midi.PLUGIN_PORT_NUM << 24)
        device.forwardMIDICC(message, 2)
        pretty_value = int((data2 / 127) * 100)
        self._display_hint('Enc. %d  Ch: %2d' % (index + 1, self._current_index_plugin + 1),
                           '%3d%%  [%02X %02X %02X]' % (pretty_value, status, data1, data2),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        # Modify event so that it lines up with the sent message
        event.data1 = data1
        event.data2 = data2
        event.status = status
        event.handled = False

    def _process_plugin_volume_event(self, event, delta):
        channel = channels.channelNumber()
        param_index = arturia_auto_mapper.get_instance().GetVolumeParam(channel)
        if param_index is None or SCRIPT_VERSION < 8 or not ui.getFocused(WID_PLUGIN):
            self._display_hint('VST Volume', 'Not found')
            event.handled = True
            return
        status = 176 + self._current_index_plugin
        key = (channel, status, 23)
        if key not in self._plugin_knob_map:
            self._plugin_knob_map[key] = round(127 * plugins.getParamValue(param_index, channel))
        value = self._update_knob_value(status, 23, delta)
        plugins.setParamValue(value / 127.0, param_index, channel)
        param_name = plugins.getParamName(param_index, channel)
        self._display_hint('VST Volume', '%s %d%%' % (param_name, round(value / 127.0 * 100)),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        event.handled = True

    def _try_native_plugin_knob(self, event, index, value):
        """Attempt to drive a recognized native FL plugin's parameter directly
        from an encoder knob, bypassing MIDI CC forwarding entirely.

        `index` is the knob's 0-based position (0-8), matching controlNum -
        16. Only knobs 0-7 (CC16-23) have entries in the native param maps,
        matching Image-Line's own KeyLab Essential table (the 9th/nav knob
        isn't covered there either). Returns True if handled.
        """
        if SCRIPT_VERSION < 8 or index > 7:
            return False
        if not ui.getFocused(WID_PLUGIN):
            return False

        if arturia_auto_mapper.is_passthrough(ui.getFocusedPluginName()):
            return False   # e.g. Analog Lab: let the control be forwarded as a plain MIDI CC
        if arturia_auto_mapper.get_instance().LearnOnControl('knob', index):
            event.handled = True   # "Learn" is armed: this touch only selects the slot
            return True
        plugin_name = ui.getFocusedPluginName()
        control_key = str(16 + index)
        # Curated native maps are the first bank. Banks selected with Part/Next/Prev come from
        # the auto-mapper and should be driven by parameter index as well.
        param_index = None
        if self._current_index_plugin == 0:
            param_index = arturia_native_plugins.get_param_index(plugin_name, control_key)
        if param_index is None:
            self._maybe_dump_unmapped_plugin(plugin_name)
            param_index = arturia_auto_mapper.get_instance().GetKnobParam(
                channels.channelNumber(), index, self._current_index_plugin)
        self._trace_map(plugin_name)
        log('NativeKnob', 'bank=%d idx=%d plugin=%s -> param=%s' % (
            self._current_index_plugin, index, plugin_name, param_index))
        if param_index is None or param_index < 0:
            return False

        plugin_idx = channels.channelNumber()
        plugins.setParamValue(value / 127.0, param_index, plugin_idx)
        param_name = plugins.getParamName(param_index, plugin_idx)
        param_value = round(100 * plugins.getParamValue(param_index, plugin_idx))
        self._display_hint(param_name, '%s%%' % param_value,
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        event.handled = True
        return True

    def _process_knobs_mixer_track(self, knob_index, delta):
        track_index = (self._current_index_mixer * 8 + knob_index) + 1
        if knob_index == 8:
            track_index = 0
        param_id = (getattr(midi, 'REC_Mixer_Pan') if self._mixer_knobs_panning
                else getattr(midi, 'REC_Mixer_SS'))
        self._set_mixer_param(param_id, delta, track_index=track_index, incremental=True)

    def _process_plugin_button_event(self, event, index):
        status = 176 + self._current_index_plugin
        data1 = 22 + index
        data2 = self._update_toggle_value(self._current_index_plugin, index)
        message = status + (data1 << 8) + (data2 << 16) + (arturia_midi.PLUGIN_PORT_NUM << 24)
        device.forwardMIDICC(message, 2)
        self._display_hint('Plugin button',
                           '%02X %02X %02X' % (status, data1, data2),
                           fl_hint=config.ENABLE_CONTROLS_FL_HINTS)
        self._update_lights()
        # Modify event so that it lines up with the sent message
        event.data1 = data1
        event.data2 = data2
        event.status = status
        event.handled = False

    def ProcessSliderInput(self, event, slider_index, value):
        if slider_index == 8:
            # Fader 9 is a dedicated master-volume fader in every mode, mixer or plugin - it never
            # gets forwarded to a plugin as a generic CC.
            self._process_sliders_track_volume(slider_index, value)
            return self
        if self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW:
            self._process_sliders_track_volume(slider_index, value)
        elif self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_RACK:
            self._process_sliders_channel_volume(slider_index, value)   # v1.1.3-17
        else:
            self._process_plugin_slider_event(event, slider_index, value)
        return self

    def ProcessBankSelection(self, event, button_index):
        if self._current_mode != ArturiaInputControls.INPUT_MODE_CHANNEL_PLUGINS:
            self._select_one_channel(self.GetBankChannelIndex(button_index))
        else:
            self._process_plugin_button_event(event, button_index)

    def GetBankChannelIndex(self, button_index):
        return button_index + (8 * self._channel_bank_page())   # v1.1.3-17

    def StartOrEndSliderInput(self):
        pass

    def Refresh(self):
        self._update_lights()

    def ResolveControlParam(self, kind, index):
        """Parameter index behind knob/slider `index` for the focused plugin in the CURRENT bank
        (same lookup the knobs and faders use), or None."""
        plugin_name = ui.getFocusedPluginName()
        if self._current_index_plugin == 0:
            control_key = str((16 if kind == 'knob' else 224) + index)
            idx = arturia_native_plugins.get_param_index(plugin_name, control_key)
            if idx is not None:
                return idx
        mapper = arturia_auto_mapper.get_instance()
        getter = mapper.GetKnobParam if kind == 'knob' else mapper.GetSliderParam
        idx = getter(channels.channelNumber(), index, self._current_index_plugin)
        return idx if idx is not None and idx >= 0 else None

    def _display_hint(self, hint_title, hint_value, fl_hint=False, transient=False):
        if config.HINT_DISPLAY_ALL_CAPS:
            hint_title = hint_title.upper()
            hint_value = hint_value.upper()

        hint_title = ArturiaDisplay.abbreviate(hint_title)
        if not transient:
            get_status().activity(hint_title, hint_value)   # stays on the LCD after the flash

        self._paged_display.SetPageLines('hint', line1=hint_title, line2=hint_value)
        current_time_ms = ArturiaDisplay.time_ms()

        if fl_hint:
            ui.setHintMsg('%s %s' % (hint_title, hint_value))

        if current_time_ms > self._last_hint_time_ms + 100:
            self._paged_display.SetActivePage('hint', expires=getattr(config, 'STATUS_FLASH_MS', 2500))
            self._last_hint_time_ms = current_time_ms

    def _display_unset(self):
        self._display_hint(' (UNSET) ', ' ')

    def _check_and_show_hint(self):
        hint = ui.getHintMsg()
        if not hint:
            return False

        lines = hint.split(':', 1)
        if len(lines) == 1:
            lines.append(' ')
        self._display_hint(lines[0], lines[1][:16])
        return True

    def _update_lights(self):
        is_knobs_panning = (self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW and
                            self._mixer_knobs_panning)
        is_mixer_mode = self._current_mode == ArturiaInputControls.INPUT_MODE_MIXER_OVERVIEW
        is_plugin_mode = self._current_mode == ArturiaInputControls.INPUT_MODE_CHANNEL_PLUGINS

        self._lights.SetLights({
            ArturiaLights.ID_BANK_NEXT: ArturiaLights.AsOnOffByte(is_knobs_panning),
            ArturiaLights.ID_BANK_PREVIOUS: ArturiaLights.AsOnOffByte(is_mixer_mode),
            # LIVE/BANK is a momentary trigger in DAW mode, not a latched mode indicator.
            ArturiaLights.ID_BANK_TOGGLE: ArturiaLights.LED_OFF,
        })

        channel_idx = channels.selectedChannel()
        selected_idx = channel_idx - (self._channel_bank_page() * 8)   # v1.1.3-17

        if is_plugin_mode:
            values = [ArturiaLights.rgb2int(0x7F, 0, 0) if v else 0 for v in self._get_current_toggle_values()]
            self._lights.SetBankLights(values, rgb=True)
        else:
            values = [0]*9
            if config.ENABLE_COLORIZE_BANK_LIGHTS:
                for i in range(8):
                    idx = (self._channel_bank_page() * 8) + i   # v1.1.3-17
                    if idx < channels.channelCount():
                        values[i] = ArturiaLights.fadedColor(channels.getChannelColor(idx))

            # Bank lights
            if not arturia_leds.ESSENTIAL_KEYBOARD:
                if config.ENABLE_COLORIZE_BANK_LIGHTS:
                    if 0 <= selected_idx < 8:
                        values[selected_idx] = ArturiaLights.fullColor(channels.getChannelColor(channel_idx))
                    self._lights.SetBankLights(values, rgb=True)
                else:
                    if 0 <= selected_idx < 8:
                        values[selected_idx] = ArturiaLights.LED_ON
                    self._lights.SetBankLights(values, rgb=False)

        # Pad lights
        should_color_pads = ((arturia_leds.ESSENTIAL_KEYBOARD and config.ENABLE_COLORIZE_BANK_LIGHTS) or
                             (not arturia_leds.ESSENTIAL_KEYBOARD and config.ENABLE_MK2_COLORIZE_PAD_LIGHTS))

        if should_color_pads:
            selected_color = ArturiaLights.fadedColor(channels.getChannelColor(channel_idx))
            pad_values = ArturiaLights.ZeroMatrix(zero=selected_color)
            self._lights.SetPadLights(pad_values, rgb=True)

    def _select_one_channel(self, index):
        if index >= channels.channelCount() or index < 0:
            return
        if SCRIPT_VERSION >= 8:
            channels.selectOneChannel(index)
        else:
            channels.deselectAll()
            channels.selectChannel(index, 1)

        if config.ENABLE_CONTROLS_FL_HINTS:
            ui.setHintMsg('[%d:%d] %s' % (channels.selectedChannel() + 1, patterns.patternNumber(),
                                          channels.getChannelName(channels.selectedChannel())))

