# CHANGELOG
# 2026-12-24  (v1.1.3-26) Hold Metro + jog / << >> changes the tempo; a Metro tap (released unused) still toggles the
#             metronome, now on release.
# 2026-12-23  (v1.1.3-22) OnIdle drives RecordCountIn (record-button count-in cue).
# 2026-12-23  (v1.1.3-21) While focus is lost (hint + blinking Prev): short Prev switches to the suggested layer, Next dismisses.
# 2026-12-22  (v1.1.3-19) OnIdle calls encoders().TickLayerHint() so the queued focus hint is shown after its delay.
# 2026-12-21  (v1.1.3-17) _poll_focused_window tells the encoders about a focus change (LCD layer hint only).

import _random
import time
import traceback

import arrangement
import channels

import arturia_leds
import arturia_macros
import arturia_midi
import arturia_playlist
import config
import debug
import general
import midi
import mixer
import patterns
import playlist
import transport
import ui
import utils

from arturia_display import ArturiaDisplay
from arturia_midi import MidiEventDispatcher
from arturia_navigation import NavigationMode
from arturia_leds import ArturiaLights
from macro_actions import Actions
import arturia_auto_mapper
import arturia_status
from arturia_jog import PluginJog

SCRIPT_VERSION = general.getVersion()

# Long-press the main navigation encoder to enter window selection.
_WID_PLUGIN = getattr(midi, 'widPlugin', -1)   # not in the editor stubs; real in FL
WINDOW_SELECT_LONG_PRESS_MS = int(getattr(config, 'LONG_PRESS_MS', 350))

# --------------------[ GUI-coherence watchdog settings ]------------------------------------------
# FL Studio's scripting engine is single-threaded/cooperative: OnIdle only fires when FL's main
# thread isn't blocked (e.g. by a VST caching samples, or a heavy GUI repaint). There is no direct
# "is FL frozen" query, so we infer it from how late OnIdle calls arrive relative to each other.
#
# If the gap between two OnIdle calls is far larger than normal, FL was almost certainly stalled in
# between, and any state we cached before the gap (focused window, in-flight window-select/nav mode,
# pending long-press timers) must be treated as stale rather than trusted, since backlogged MIDI
# events and scheduled tasks can all surface at once the moment the stall clears.
STALL_THRESHOLD_MS = 250
# Safety timeout: if the window-select/window-nav modal is left open this long with no completing
# action (e.g. a release event was lost during a stall), auto-return to a normal state.
WINDOW_MODE_TIMEOUT_MS = 15000
MENU_JOG_GUARD_MS = int(getattr(config, 'MENU_JOG_GUARD_MS', 120))
# How often (at most) to refresh the cached "what window is focused" state via ui.getFocused().
# Polling this on an idle interval instead of on every single button/knob event both cuts down on
# work done in the hot path and gives one canonical place where our view of focus gets refreshed.
FOCUS_POLL_INTERVAL_MS = 150

# Keystroke sent to a focused plugin's own internal browser (e.g. FLEX's tag/category filter) when
# the CATEGORY button is pressed. FL exposes no scripting call for this - it only exists inside the
# plugin's own custom-drawn GUI - so this is emulated as a real keystroke via pykeys, same as the
# pack/preset navigation. FLEX's Tags panel is reached by pressing Right from the sample/preset list,
# so CATEGORY maps to Right arrow to match that UX.
PLUGIN_CATEGORY_KEY = 'right'

# Keystroke sent to FL's Browser panel to collapse/step up one level in the tree, for CATEGORY
# in Browser context. FL's scripting API has no dedicated "go up a level" browser call - only
# item-to-item movement (ui.navigateBrowser) and tab switching (ui.navigateBrowserTabs) - so
# this emulates the real keyboard shortcut, same technique as PLUGIN_CATEGORY_KEY above.
# NOTE: unverified against real hardware/FL - confirm this is actually FL's Browser "back/up a
# level" shortcut on your system before relying on it; adjust the key name if it isn't.
BROWSER_UP_LEVEL_KEY = 'backspace'

# Deliberately longer than the usual 450ms long-press threshold - toggling the auto-mapper mode
# changes a setting, not a navigation action, so it shouldn't be easy to trigger by accident.
AUTO_MAPPER_MODE_TOGGLE_LONG_PRESS_MS = int(getattr(config, 'LONG_PRESS_MS', 350))

if SCRIPT_VERSION >= 8:
    import plugins

# Event code indicating stop event
SS_STOP = 0
# Event code indicating start start event
SS_START = 2


class ArturiaMidiProcessor:
    @staticmethod
    def _is_pressed(event):
        return event.controlVal != 0

    def __init__(self, controller):
        def by_midi_id(event): return event.midiId
        def by_control_num(event): return event.controlNum
        def ignore_release(event): return self._is_pressed(event)

        self._controller = controller
        self._button_hold_action_committed = False
        self._button_mode = 0
        # Contextual window navigation state.  This is deliberately separate from
        # the existing macro/navigation modes so normal live-play behaviour is unchanged.
        self._window_select_mode = False
        self._window_nav_mode = False
        self._window_select_index = 0
        self._window_nav_target = None
        # Wall-clock (monotonic) timestamp of when we entered window-select/window-nav mode, used
        # to detect a stuck modal (e.g. a release event lost during a GUI stall) and auto-recover.
        self._window_mode_entered_ms = 0
        self._menu_sticky = False
        self._flex_probe_idx = -1
        self._menu_level = None
        self._menu_stamp_ms = 0
        self._menu_accum = 0
        self._locked_mode = 0
        self._metro_held = False          # Metro is down: jog and << >> change the tempo
        self._metro_used = False          # tempo changed during this hold: do not toggle the metronome
        self._metro_eaten: set[int] = set()   # << >> presses taken for tempo; their releases are swallowed too
        self._random = _random.Random()
        self._mixer_plugins_visible = False
        self._mixer_plugins_last_track = 0

        # --------------------[ GUI-coherence watchdog state ]--------------------------------------
        # Cached focused-window value. Refreshed on an OnIdle interval (see _poll_focused_window)
        # rather than re-queried live on every button/knob event.
        self._focused_window = None
        self._last_focus_poll_ms = 0
        self._last_note_flash_ms = 0
        self._status = arturia_status.get_instance()
        self._status.set_context_fn(arturia_status.make_context_fn(
            lambda: self._focused_window, arturia_playlist.current_playlist_track))
        self._jog = PluginJog(controller.encoders().ResolveControlParam, self._display_hint,
                              self._legacy_plugin_keys)
        # Timestamp of the previous OnIdle call, used to detect abnormally large gaps (a proxy for
        # "FL Studio's main thread was just blocked").
        self._last_idle_ms = time.monotonic() * 1000

        self._midi_id_dispatcher = (
            MidiEventDispatcher(by_midi_id)
            .SetHandler(144, self.OnCommandEvent)
            .SetHandler(176, self.OnKnobEvent)
            .SetHandler(224, self.OnSliderEvent))   # Sliders 1-9

        self._midi_command_dispatcher = (
            MidiEventDispatcher(by_control_num)
            .SetHandler(91, self.OnTransportsBack)
            .SetHandler(92, self.OnTransportsForward)
            .SetHandler(93, self.OnTransportsStop)
            .SetHandler(94, self.OnTransportsPausePlay)
            .SetHandler(95, self.OnTransportsRecord)
            .SetHandler(86, self.OnTransportsLoop)

            .SetHandler(80, self.OnGlobalSave)
            .SetHandler(87, self.OnGlobalIn, ignore_release)
            .SetHandler(88, self.OnGlobalOut, ignore_release)
            .SetHandler(89, self.OnGlobalMetro)
            .SetHandler(81, self.OnGlobalUndo)

            .SetHandlerForKeys(range(8, 16), self.OnTrackSolo, ignore_release)
            .SetHandlerForKeys(range(16, 24), self.OnTrackMute, ignore_release)
            .SetHandlerForKeys(range(0, 8), self.OnTrackRecord)

            .SetHandler(74, self.OnTrackRead, ignore_release)
            .SetHandler(75, self.OnTrackWrite, ignore_release)

            .SetHandler(98, self.OnNavigationLeft)
            .SetHandler(99, self.OnNavigationRight)
            .SetHandler(101, self.OnCategory)
            .SetHandler(100, self.OnPreset)
            .SetHandler(84, self.OnNavigationKnobLongPressOrShort)

            .SetHandler(49, self.OnBankNext)
            .SetHandler(48, self.OnBankPrev)
            .SetHandler(47, self.OnLivePart1)

            .SetHandlerForKeys(range(24, 32), self.OnBankSelect, ignore_release)
            .SetHandlerForKeys(range(104, 112), self.OnStartOrEndSliderEvent)
        )
        # The MKII has separate Live Part 1/2 controls. The original Essential has one
        # combined LIVE/BANK button, represented by control 47; control 46 must not create a
        # second bank trigger on that hardware.
        if not arturia_leds.ESSENTIAL_KEYBOARD:
            self._midi_command_dispatcher.SetHandler(46, self.OnLivePart2)
        # Targets for the long-press window selector.  FL Studio's window IDs let us
        # focus the actual FL window rather than emulating mouse/keyboard shortcuts.
        self._window_targets = (
            ('Browser', midi.widBrowser),
            ('Plugin', _WID_PLUGIN),
            ('Mixer', midi.widMixer),
            ('Channel Rack', midi.widChannelRack),
            ('Playlist', midi.widPlaylist),
            ('Piano Roll', midi.widPianoRoll),
        )

        self._knob_dispatcher = (
            MidiEventDispatcher(by_control_num)
            .SetHandlerForKeys(range(16, 25), self.OnPanKnobTurned)
            .SetHandler(60, self.OnNavigationKnobTurned)
        )

        def get_volume_line(): return '    [%d%%]' % int(channels.getChannelVolume(channels.selectedChannel()) * 100)
        def get_panning_line(): return '    [%d%%]' % int(channels.getChannelPan(channels.selectedChannel()) * 100)
        def get_pitch_line(): return '    [%d%%]' % int (channels.getChannelPitch(channels.selectedChannel()) * 100)
        def get_pattern_line(): return arturia_playlist.get_playlist_track_name(patterns.patternNumber())
        def get_channel_line(): return '[%s]' % (channels.getChannelName(channels.selectedChannel()))
        def get_plugin_line(): return '[%s]' % channels.getChannelName(channels.selectedChannel())

        def get_playlist_track():
            current_track = arturia_playlist.current_playlist_track()
            name = arturia_playlist.get_playlist_track_name(current_track)
            return '%d: [%s]' % (current_track, name)

        def get_target_mixer_track():
            track = channels.getTargetFxTrack(channels.selectedChannel())
            return '%d' % track if track > 0 else 'MASTER'

        self._navigation = (
            NavigationMode(self._controller.paged_display())
            .AddMode('Channel', self.OnUpdateChannel, self.OnChannelKnobPress, get_channel_line)
            .AddMode('Volume', self.OnUpdateVolume, self.OnVolumeKnobPress, get_volume_line)
            .AddMode('Panning', self.OnUpdatePanning, self.OnPanningKnobPress,  get_panning_line)
        )

        if SCRIPT_VERSION >= 8:
            self._navigation.AddMode('Pitch', self.OnUpdatePitch, self.OnPitchKnobPress, get_pitch_line)

        (self._navigation
            .AddMode('Auto Color', self.OnUpdateChannel, self.OnColorKnobPress, get_channel_line)
            .AddMode('Plugin Preset', self.OnUpdatePlugin, self.OnChannelKnobPress, get_plugin_line)
            .AddMode('Pattern', self.OnUpdatePattern, self.OnPatternKnobPress, get_pattern_line)
            .AddMode('Playlist Track', self.OnUpdatePlaylistTrack, self.OnTrackPlaylistKnobPress, get_playlist_track)
            .AddMode('Target Mix Track', self.OnUpdateTargetMixerTrack, self.OnMixerTrackKnobPress,
                     get_target_mixer_track)
         )
        self._update_focus_time_ms = 0
        self._debug_value = 0
        # Mapping of string -> entry corresponding to scheduled long press task
        self._long_press_tasks = {}
        # Indicates if punch button is pressed (needed for essential keyboards)
        self._punched = False
        # Indicates pad is recording
        self._is_pad_recording = False
        self._macros = arturia_macros.ArturiaMacroBank(display_fn=self._display_hint)

    def circular(self, low, high, x):
        if x > high:
            x = low + (x - high - 1)
        elif x < low:
            x = high - (low - x - 1)
        return x

    def clip(self, low, high, x):
        return max(low, min(high, x))

    def NotifyPadRecordingState(self, is_recording):
        self._is_pad_recording = is_recording

    def OnUpdateVolume(self, delta):
        channel = channels.selectedChannel()
        volume = self.clip(0., 1., channels.getChannelVolume(channels.selectedChannel()) + (delta / 100.0))
        channels.setChannelVolume(channel, volume)

    def OnUpdatePanning(self, delta):
        channel = channels.selectedChannel()
        pan = self.clip(-1., 1., channels.getChannelPan(channel) + (delta / 100.0))
        channels.setChannelPan(channel, pan)

    def OnUpdatePitch(self, delta):
        if SCRIPT_VERSION < 8:
            # This isn't supported in older versions
            return
        channel = channels.selectedChannel()
        pan = self.clip(-1., 1., channels.getChannelPitch(channel) + (delta / 100.0))
        channels.setChannelPitch(channel, pan)

    def OnUpdateTimeMarker(self, delta, power=0):
        num_beats = patterns.getPatternLength(patterns.patternNumber())
        step_size = 1.0 / float(num_beats)
        pos = transport.getSongPos()
        delta *= (2**power)
        transport.setSongPos(self.clip(0.0, 1.0, pos + step_size * delta))

    def OnUpdatePattern(self, delta):
        index = self.clip(1, patterns.patternCount(), patterns.patternNumber() + delta)
        if (config.ENABLE_PATTERN_NAV_WHEEL_CREATE_NEW_PATTERN and
                patterns.patternNumber() + delta > patterns.patternCount()):
            self._new_empty_pattern(linked=False)
        else:
            arturia_playlist.select_playlist_track_from_pattern(index)

    def OnUpdateChannel(self, delta):
        index = self.clip(0, channels.channelCount() - 1, channels.selectedChannel() + delta)
        self._select_one_channel(index)

    def OnVolumeKnobPress(self):
        selected = channels.selectedChannel()
        if selected < 0:
            return
        channels.setChannelVolume(selected, 0.78125)

    def OnPanningKnobPress(self):
        selected = channels.selectedChannel()
        if selected < 0:
            return
        channels.setChannelPan(selected, 0.0)

    def OnPitchKnobPress(self):
        selected = channels.selectedChannel()
        if selected < 0:
            return
        if SCRIPT_VERSION >= 8:
            channels.setChannelPitch(selected, 0)

    def OnColorKnobPress(self):
        selected = channels.selectedChannel()
        if selected < 0:
            return
        rgb = int(self._random.random() * 16777215.0)
        channels.setChannelColor(selected, rgb)
        self._controller.encoders().Refresh()

    def OnChannelKnobPress(self):
        selected = channels.selectedChannel()
        if selected < 0:
            return

        if SCRIPT_VERSION > 9:
            channels.showCSForm(selected, -1)
        elif SCRIPT_VERSION >= 8:
            if plugins.isValid(selected):
                # If valid plugin, then toggle
                channels.showEditor(selected)
            else:
                # For audio, no ability to close window settings
                channels.showCSForm(selected)
        else:
            # Older versions, don't bother with toggle since no support for determining whether plugin or audio
            channels.showCSForm(selected)

    def OnPatternKnobPress(self):
        self._show_and_focus(midi.widPianoRoll)

    def OnTrackPlaylistKnobPress(self):
        track_name = playlist.getTrackName(arturia_playlist.current_playlist_track())
        channel_name = channels.getChannelName(channels.selectedChannel())
        track_mode = track_name == channel_name and track_name.startswith('* ')
        if track_mode:
            self.OnChannelKnobPress()
        else:
            self._show_and_focus(midi.widPlaylist)

    def OnMixerTrackKnobPress(self):
        if not channels.getTargetFxTrack(channels.selectedChannel()):
            track = self._next_free_mixer_track()
            self.OnUpdateTargetMixerTrack(track)
        else:
            pass

    def OnUnassignedKnobPress(self):
        # TODO
        self._display_hint('Unassigned', 'Knob press', transient=True)

    def _request_plugin_window_focus(self):
        current_time_ms = ArturiaDisplay.time_ms()
        # Require explicit window focus if last request to focus was more than a second ago.
        if current_time_ms > self._update_focus_time_ms + 1000:
            # This call is expensive so try to use sparingly.
            channels.focusEditor(channels.selectedChannel())
        self._update_focus_time_ms = current_time_ms

    def OnUpdatePlugin(self, delta):
        # Indicator to notify user that preset is in process of being set.
        self._request_plugin_window_focus()
        if SCRIPT_VERSION >= 10:
            idx = channels.selectedChannel()
            if delta > 0:
                plugins.nextPreset(idx)
            elif delta < 0:
                plugins.prevPreset(idx)
        else:
            if delta > 0:
                ui.next()
            elif delta < 0:
                ui.previous()

    def OnUpdateColorRed(self, delta):
        r, g, b = utils.ColorToRGB(channels.getChannelColor(channels.selectedChannel()))
        r = int(self.clip(0, 255, r + delta))
        channels.setChannelColor(channels.selectedChannel(), utils.RGBToColor(r, g, b))
        self._controller.encoders().Refresh()

    def OnUpdateColorGreen(self, delta):
        r, g, b = utils.ColorToRGB(channels.getChannelColor(channels.selectedChannel()))
        g = int(self.clip(0, 255, g + delta))
        channels.setChannelColor(channels.selectedChannel(), utils.RGBToColor(r, g, b))
        self._controller.encoders().Refresh()

    def OnUpdateColorBlue(self, delta):
        r, g, b = utils.ColorToRGB(channels.getChannelColor(channels.selectedChannel()))
        b = int(self.clip(0, 255, b + delta))
        channels.setChannelColor(channels.selectedChannel(), utils.RGBToColor(r, g, b))
        self._controller.encoders().Refresh()

    def _channel_with_route_to_mixer_track(self, track):
        max_channel = channels.channelCount()
        for i in range(max_channel):
            if channels.getTargetFxTrack(i) == track:
                return i
        return -1

    def OnUpdatePlaylistTrack(self, delta):
        track = max(1, min(playlist.trackCount(), arturia_playlist.current_playlist_track() + delta))
        arturia_playlist.set_playlist_track(track)

    def _recolor_mixer_track(self, index):
        if index != 0:
            for i in range(channels.channelCount()):
                if channels.getTargetFxTrack(i) == index:
                    mixer.setTrackColor(index, channels.getChannelColor(i))
                    return
        mixer.setTrackColor(index, -10261391)

    def OnUpdateTargetMixerTrack(self, delta):
        max_track_idx = mixer.trackCount() - 2   # One of the track is a control track
        prev_track = channels.getTargetFxTrack(channels.selectedChannel())
        target_track = self.circular(0, max_track_idx, prev_track + delta)
        # Remember to unset the name of the previous pointed to track.
        mixer.setTrackNumber(target_track, midi.curfxMinimalLatencyUpdate)
        mixer.linkTrackToChannel(midi.ROUTE_ToThis)
        channel_idx = self._channel_with_route_to_mixer_track(prev_track)
        if channel_idx < 0:
            mixer.setTrackName(prev_track, '')
        elif mixer.getTrackName(prev_track) == mixer.getTrackName(target_track):
            mixer.setTrackName(prev_track, arturia_playlist.strip_pattern_name(channels.getChannelName(channel_idx)))
        if target_track == 0:
            mixer.setTrackName(target_track, '')
        if target_track != 0:
            mixer.setTrackNumber(target_track, channels.getChannelColor(channels.selectedChannel()))
        self._recolor_mixer_track(prev_track)

    def ProcessEvent(self, event):
        return self._midi_id_dispatcher.Dispatch(event)

    def OnCommandEvent(self, event):
        self._midi_command_dispatcher.Dispatch(event)

    def OnKnobEvent(self, event):
        self._knob_dispatcher.Dispatch(event)

    def OnSliderEvent(self, event):
        slider_index = event.status - event.midiId
        slider_value = event.controlVal

        if SCRIPT_VERSION < 8:
            # Arturia keyboards on 20.7.2 seem to experience issues with sliders bouncing values between 126 and 127.
            if slider_value >= 126:
                slider_value = 127

        debug.log('OnSliderEvent', 'Slider %d = %d' % (slider_index, slider_value), event=event)
        self._controller.encoders().ProcessSliderInput(event, slider_index, slider_value)

    @staticmethod
    def _get_knob_delta(event):
        val = event.controlVal
        return val if val < 64 else 64 - val

    def _horizontal_scroll(self, delta, power=0):
        if ui.getFocused(midi.widPianoRoll):
            self.OnUpdateTimeMarker(delta, power=power)
        elif ui.getFocused(midi.widPlaylist):
            self.OnUpdateTimeMarker(delta, power=power)
        else:
            transport.globalTransport(midi.FPT_Jog, delta)

    _MODE_LABELS = (('Fixed Slots', 'FIXED_SLOTS'), ('Dynamic Ranked', 'DYNAMIC_RANKED'),
                    ('Saved Only', 'SAVED_ONLY'))

    def _menu_items(self):
        lvl = self._menu_level
        if lvl is None:
            return [('Windows >', 'sub', 'Windows'), ('Map Mode >', 'sub', 'Map Mode'),
                    ('VST Map >', 'sub', 'VST Map')]
        back = [('< Back', 'back', None)]
        if lvl == 'Windows':
            return back + [(n, 'window', w) for n, w in self._window_targets]
        if lvl == 'Map Mode':
            try:
                cur = arturia_auto_mapper.get_instance()._get_mode()
            except Exception:
                cur = None
            return back + [(('*' if m == cur else '') + label, 'mode', m) for label, m in self._MODE_LABELS]
        return back + [('Learn', 'action', self._menu_learn), ('Save', 'action', self._menu_save),
                       ('Clear', 'action', self._menu_clear)]

    def _set_map_mode(self, mode):
        mapper = arturia_auto_mapper.get_instance()
        for _ in range(3):
            if mapper._get_mode() == mode:
                break
            mapper.ToggleMode()
        self._display_hint('Auto-Map Mode', dict((m, l) for l, m in self._MODE_LABELS).get(mode, mode))

    def _cycle_map_mode(self):
        new_mode = arturia_auto_mapper.get_instance().ToggleMode()
        labels = {
            arturia_auto_mapper.MODE_FIXED_SLOTS: 'Fixed Slots',
            arturia_auto_mapper.MODE_DYNAMIC_RANKED: 'Dynamic Ranked',
            arturia_auto_mapper.MODE_SAVED_ONLY: 'Saved Only',
        }
        self._display_hint('Auto-Map Mode', labels.get(new_mode, new_mode))

    def _menu_learn(self):
        arturia_auto_mapper.get_instance().ArmLearn(channels.channelNumber())

    def _menu_save(self):
        n = arturia_auto_mapper.get_instance().SaveOverrides(channels.channelNumber())
        self._display_hint('VST Map Saved' if n else 'Nothing to save', '%d slots' % n if n else '')

    def _menu_clear(self):
        arturia_auto_mapper.get_instance().ClearOverrides(channels.channelNumber())
        self._display_hint('VST Map', 'Cleared')

    def _menu_stamp(self):
        self._menu_stamp_ms = time.monotonic() * 1000
        self._menu_accum = 0

    def _set_menu_led(self, on):
        try:
            self._controller.lights().SetLights({ArturiaLights.ID_NAVIGATION_CATEGORY:
                                                 ArturiaLights.LED_ON if on else ArturiaLights.LED_OFF})
        except Exception:
            pass

    def _leave_menu(self):
        self._window_select_mode = False
        self._menu_sticky = False
        self._set_menu_led(False)
        try:
            self._controller.paged_display().SetActivePage('status')
        except Exception:
            pass

    def _toggle_menu(self):
        if self._window_select_mode and self._menu_sticky:
            self._leave_menu()
            self._display_hint('Menu', 'Off')
        else:
            self._enter_window_select()

    def _show_window_target(self):
        items = self._menu_items()
        self._window_select_index = min(self._window_select_index, len(items) - 1)
        title = 'MENU' if self._menu_level is None else 'MENU>' + str(self._menu_level)
        pd = self._controller.paged_display()
        pd.SetPageLines('menu', line1=title, line2=items[self._window_select_index][0], update=False)
        pd.SetActivePage('menu')    # sticky: stays until the menu is left (no expiry, no status bleed-through)

    def _enter_window_select(self):
        # Start on the currently focused target when possible.
        focused_index = 0
        for i, (_name, window) in enumerate(self._window_targets):
            try:
                if ui.getFocused(window):
                    focused_index = i
                    break
            except Exception:
                pass
        self._menu_level = None
        self._window_select_index = 0
        self._menu_stamp()
        self._window_select_mode = True
        self._menu_sticky = True
        self._set_menu_led(True)
        self._window_nav_mode = False
        self._window_nav_target = None
        self._window_mode_entered_ms = time.monotonic() * 1000
        self._button_hold_action_committed = True
        self._show_window_target()
        debug.log('WindowSelect', 'Entered window selection')

    def _focus_window_target(self):
        if not self._window_targets:
            return
        name, kind, window = self._menu_items()[self._window_select_index]
        self._menu_stamp()
        if kind in ('sub', 'back'):
            self._menu_level = str(window)
            self._window_select_index = 0
            self._show_window_target()
            self._button_hold_action_committed = True
            return
        if kind == 'mode':
            self._set_map_mode(window)
            self._show_window_target()
            self._button_hold_action_committed = True
            return
        if kind == 'action':
            try:
                if callable(window):
                    window()
            except Exception:
                debug.status('Menu', 'ERROR: ' + traceback.format_exc().strip().splitlines()[-1])
            self._menu_level = None
            self._window_select_index = 0
            self._button_hold_action_committed = True
            return
        if not isinstance(window, int):
            return
        try:
            self._leave_menu()
            ui.showWindow(window)
            ui.setFocused(window)
            if window == _WID_PLUGIN:
                channels.focusEditor(channels.selectedChannel())
            self._window_nav_target = window
            self._window_nav_mode = True
            self._window_mode_entered_ms = time.monotonic() * 1000
            # We just told FL what to focus - update the cache immediately rather than waiting up
            # to FOCUS_POLL_INTERVAL_MS for OnIdle to notice.
            self._focused_window = window
            self._button_hold_action_committed = True
            self._display_hint(name, 'NAVIGATION')
            debug.log('WindowSelect', 'Focused %s' % name)
        except Exception as exc:
            debug.log('WindowSelect', 'Unable to focus %s: %s' % (name, exc))

    def _get_focused_window(self):
        """Returns the cached focused-window value. See _poll_focused_window / OnIdle."""
        return self._focused_window

    def _poll_focused_window(self):
        """Actually queries FL for the focused window and refreshes the cache.

        This does the real ui.getFocused() work that used to run inline on every single
        button/knob event. It's now only called from OnIdle (throttled by FOCUS_POLL_INTERVAL_MS)
        or immediately after an action we know changes focus ourselves (optimistic update).
        """
        found = None
        for name, window in self._window_targets:
            try:
                if ui.getFocused(window):
                    found = window
                    break
            except Exception:
                pass
        previous = self._focused_window
        self._focused_window = found
        if previous != found:
            self._status.invalidate()
            try:   # v1.1.3-17: focus only suggests a layer (LCD flash); it never switches it
                self._controller.encoders().NotifyFocusChange(found)
            except Exception as exc:
                debug.log('Focus', 'layer hint failed: %s' % repr(exc))
            if found != _WID_PLUGIN:
                self._jog.reset()
        if previous is not None and previous != found:
            # Modifier/macro state is meaningful only within the window where it was pressed.
            # Do not let a channel-rack modifier survive into Playlist/Pattern/Plugin focus.
            self._button_mode = 0
            self._locked_mode = 0
            self._button_hold_action_committed = False
            debug.log('Focus', 'Cleared transient controls: %s -> %s' % (str(previous), str(found)))
        return found

    def _exit_window_modes(self, reason):
        """Drops out of window-select/window-nav mode back to a normal state, if active."""
        if not (self._window_select_mode or self._window_nav_mode):
            return
        if self._menu_sticky and self._window_select_mode:
            return      # the menu is a toggle: only CATEGORY-long / jog-long / picking a window leaves it
        debug.status('WindowNav', 'exit: %s (idle %d ms, target %s)' % (
            reason, time.monotonic() * 1000 - self._window_mode_entered_ms, str(self._window_nav_target)))
        self._window_select_mode = False
        self._window_nav_mode = False
        self._window_nav_target = None
        self._display_hint('Window Nav', reason)
        debug.log('WindowSelect', reason)

    def _on_stall_recovered(self, gap_ms):
        """Called when OnIdle notices FL's main thread was likely blocked for a while.

        Anything cached before the gap (focused window, an open window-select/nav modal, held
        modifier state, pending long-press timers) may be stale - a backlog of buffered MIDI events
        and overdue scheduled tasks can all surface in the same instant the stall clears. Rather than
        trust it, drop back to a known-safe state and force a fresh read.
        """
        debug.log('Watchdog', 'OnIdle gap of %dms - resyncing state' % gap_ms)
        if gap_ms > 1500:   # e.g. FL was busy / in the background: tell the user once, briefly
            debug.status('Watchdog', 'FL was unresponsive for %.1fs - controller state resynced' % (
                gap_ms / 1000.0))
        self._exit_window_modes('Resynced')
        self._button_mode = 0
        self._locked_mode = 0
        self._metro_held = False
        scheduler = self._controller.scheduler()
        for task in self._long_press_tasks.values():
            scheduler.CancelTask(task)
        self._long_press_tasks.clear()
        self._poll_focused_window()

    def OnIdle(self):
        """Hooked up to the midi script's OnIdle event (see device_arturia_keylab_mkii.py).

        This is the one place we get a (roughly) regular heartbeat from FL Studio, so it's used for
        four things: detecting stalls (see _on_stall_recovered), refreshing the focused-window cache
        on a throttled interval, timing out a stuck window-select/nav modal, and driving the
        auto-mapper's settle timer.

        IMPORTANT: the stall-gap check below only measures the time between the START of this tick
        and the START of the previous one. Any potentially-slow work THIS tick does (chiefly
        MaybeInterrogatePlugin's parameter scan on a settle-commit) must never be allowed to count
        towards the NEXT tick's gap - that would misattribute our own work as an external FL freeze
        and trigger a self-inflicted state reset (_on_stall_recovered) right when the user might be
        mid-interaction. So _last_idle_ms is re-stamped with a fresh timestamp AFTER any such work,
        not left at the value captured on entry.
        """
        now_ms = time.monotonic() * 1000
        gap = now_ms - self._last_idle_ms
        self._last_idle_ms = now_ms
        if gap > STALL_THRESHOLD_MS:
            self._on_stall_recovered(gap)
            return

        try:   # v1.1.3-19: show a queued layer-focus hint once its delay has passed
            self._controller.encoders().TickLayerHint()
        except Exception as exc:
            debug.log('Focus', 'layer hint tick failed: %s' % repr(exc))
        if now_ms - self._last_focus_poll_ms >= FOCUS_POLL_INTERVAL_MS:
            self._last_focus_poll_ms = now_ms
            self._poll_focused_window()
            # Skip while the Browser has focus - this is exactly the moment a new plugin might be
            # getting inserted, and background scanning work has no reason to run then anyway
            # (nothing plugin-related is being played with yet).
            if self._focused_window != midi.widBrowser:
                t0 = time.monotonic()
                try:
                    self._controller.encoders().MaybeInterrogatePlugin(now_ms)
                except Exception:
                    debug.status('AutoMapper', 'IDLE ERROR: ' + traceback.format_exc().strip().splitlines()[-1])
                took = (time.monotonic() - t0) * 1000
                if took > 150:
                    debug.status('Perf', 'auto-mapper idle tick took %d ms' % took)
            # Re-stamp after potentially-slow work - see docstring above.
            self._last_idle_ms = time.monotonic() * 1000

        self._jog.idle(now_ms)
        try:   # v1.1.3-22: record button blinks during the count-in, lit while recording
            self._controller.record_cue().Idle(now_ms)
        except Exception as exc:
            debug.log('Rec', 'count-in cue failed: %s' % repr(exc))
        if now_ms - getattr(self, '_status_tick_ms', 0) >= 200:
            self._status_tick_ms = now_ms
            self._status.tick()
        if self._window_select_mode or self._window_nav_mode:
            if not self._menu_sticky and now_ms - self._window_mode_entered_ms > WINDOW_MODE_TIMEOUT_MS:
                self._exit_window_modes('Timed out')

    def _legacy_plugin_keys(self, delta):
        """FLEX-style plugin browsers: Up/Down keystrokes move inside the active column;
        falls back to FL's generic next/previous call."""
        key = 'down' if delta > 0 else 'up'
        fallback = ui.next if delta > 0 else ui.previous
        for _ in range(abs(delta)):
            if not self._send_key_spec(key):
                fallback()
        return True

    def _flex_active(self):
        try:
            return (ui.getFocusedPluginName() or '') in getattr(config, 'FLEX_COLUMN_PLUGINS', ())
        except Exception:
            return False

    def _send_key_spec(self, spec):
        """'left', 'shift+tab', 'ctrl+left' ... -> real keystroke to the focused window."""
        parts = str(spec).lower().split('+')
        mods = parts[:-1]
        return bool(Actions.fl_windows_shortcut(parts[-1], shift=int('shift' in mods),
                                                ctrl=int('ctrl' in mods), alt=int('alt' in mods)))

    def _wsh_send(self, keys):
        """SendKeys via wscript (os.system 'start /B' returns at once). Returns (rc, error_text)."""
        try:
            import os
            if str(getattr(config, 'FLEX_WSH_ENGINE', 'file')) == 'file':
                path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'flex_keys.cmd')
                with open(path, 'w') as f:
                    f.write('%d,%s' % (int(time.time() * 1000), keys))
                return 0, ''
            if str(getattr(config, 'FLEX_WSH_ENGINE', 'powershell')) == 'powershell':
                args = '-NoProfile -WindowStyle Hidden -Command "(New-Object -ComObject WScript.Shell).SendKeys(\'%s\')"' % keys
                os.startfile('powershell.exe', 'open', args, None, 0)
                return 0, ''
            vbs = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'flex_sendkeys.vbs')
            if not os.path.exists(vbs):
                with open(vbs, 'w') as f:
                    f.write('CreateObject("WScript.Shell").SendKeys WScript.Arguments(0)\r\n')
            os.startfile(vbs, 'open', '"%s"' % keys, None, 0)
            return 0, ''
        except Exception as e:
            return None, repr(e)

    def _native_call(self, spec):
        """'ui.right', 'ui.jog:1' -> FL's own ui call. Returns (handled_result, error_text)."""
        if str(spec).startswith('wsh:'):
            return self._wsh_send(str(spec)[4:])
        try:
            mod, _, rest = str(spec).partition('.')
            name, _, arg = rest.partition(':')
            fn = getattr(ui if mod == 'ui' else None, name, None)
            if fn is None:
                return None, 'no such call'
            return (fn(int(arg)) if arg else fn()), ''
        except Exception as e:
            return None, repr(e)

    def _flex_column(self, direction):
        """FLEX 2026.2 double browser: < = bank column, > = preset column, via FL-native ui calls
        (keystroke injection is not available in FL's script interpreter)."""
        if not self._flex_active():
            debug.status('FLEX', 'column skipped: focused plugin is not in FLEX_COLUMN_PLUGINS')
            return False
        if getattr(config, 'FLEX_FOCUS_EDITOR', True):
            try:
                channels.focusEditor(channels.selectedChannel())
            except Exception:
                pass
        if getattr(config, 'FLEX_PROBE', False):
            sets = tuple(getattr(config, 'FLEX_PROBE_CALLS', (('ui.left', 'ui.right'),)))
            if direction > 0:
                self._flex_probe_idx = (self._flex_probe_idx + 1) % len(sets)
            idx = self._flex_probe_idx % len(sets)
            spec = sets[idx][1 if direction > 0 else 0]
            res, err = self._native_call(spec)
            label = 'probe %d/%d' % (idx + 1, len(sets))
            debug.status('FLEX', '%s %s -> %r %s' % (label, spec, res, err))
            self._display_hint('FLEX ' + label, spec[:16])
            return True
        spec = getattr(config, 'FLEX_NATIVE_LEFT' if direction < 0 else 'FLEX_NATIVE_RIGHT',
                       'ui.left' if direction < 0 else 'ui.right')
        res, err = self._native_call(spec)
        debug.status('FLEX', 'column %s -> %r %s' % (spec, res, err))
        self._display_hint('FLEX', 'Bank column' if direction < 0 else 'Preset column')
        return True

    def _navigate_window(self, window, delta, implicit=False):
        if window == midi.widBrowser:
            direction = midi.FPT_Down if delta > 0 else midi.FPT_Up
            for _ in range(abs(delta)):
                ui.navigateBrowser(direction, False)
            try:
                caption = ui.getFocusedNodeCaption()
            except Exception:
                caption = ''
            if caption:
                self._display_hint('Browser', str(caption))
        elif window in (midi.widMixer, midi.widChannelRack, midi.widPlaylist, midi.widPianoRoll):
            direction = ui.down if delta > 0 else ui.up
            for _ in range(abs(delta)):
                direction()
        elif window == _WID_PLUGIN:
            # FLEX-style plugin browsers (and similar) have their own internal preset list that
            # isn't exposed through a dedicated FL scripting call - the only way to drive it is to
            # emulate the real Up/Down keystrokes the plugin's own GUI listens for. Falls back to
            # FL's generic next/previous-preset call if pykeys/ctypes SendInput isn't available.
            if implicit and self._jog.turn(delta):
                # Jog = patches by default, or the cursor parameter (see arturia_jog.py)
                self._button_hold_action_committed = True
                return True
            self._legacy_plugin_keys(delta)
        else:
            return False
        self._button_hold_action_committed = True
        return True

    def _window_nav_turn(self, delta):
        if self._window_nav_mode:
            self._window_mode_entered_ms = time.monotonic() * 1000     # activity keeps nav mode alive
        if self._window_select_mode:
            self._button_hold_action_committed = True
            now = time.monotonic() * 1000
            if now - self._menu_stamp_ms < MENU_JOG_GUARD_MS:
                return True         # knob wobble around a click
            self._menu_accum += delta
            detent = max(1, int(getattr(config, 'MENU_JOG_DETENT', 1)))
            if abs(self._menu_accum) < detent:
                return True
            step = 1 if self._menu_accum > 0 else -1
            self._menu_accum = 0
            count = len(self._menu_items())
            self._window_select_index = (self._window_select_index + step) % count
            self._show_window_target()
            return True

        if not self._window_nav_mode or self._window_nav_target is None:
            return False

        return self._navigate_window(self._window_nav_target, delta)

    def _focused_window_nav_turn(self, delta):
        window = self._get_focused_window()
        if window is None:
            return False
        return self._navigate_window(window, delta, implicit=True)

    def _try_cycle_plugin_page(self, delta):
        """For a focused plugin with a curated multi-page map (see vst_maps/), Left/Right cycle
        between its pages - e.g. FL's Sampler maps naturally onto its own tabs. Returns False if
        the plugin has no multi-page map, so the caller falls through to its default behavior."""
        try:
            plugin_name = ui.getFocusedPluginName()
        except Exception:
            return False
        if not plugin_name:
            return False
        mapper = arturia_auto_mapper.get_instance()
        channel_number = channels.channelNumber()
        if not mapper.CyclePage(channel_number, plugin_name, delta):
            return False
        page_name = mapper.GetPageName(channel_number, plugin_name) or ''
        self._display_hint(plugin_name[:16], page_name[:16])
        return True

    def _focused_window_nav_left(self):
        window = self._get_focused_window()
        if window is None:
            debug.log('NavLeft', 'No focused window')
            return False
        debug.log('NavLeft', 'Focused window: %s' % str(window))
        if window == midi.widBrowser:
            ui.navigateBrowserTabs(midi.FPT_Left)
            self._display_hint('Browser Tab', 'Previous')
        elif window in (midi.widMixer, midi.widChannelRack, midi.widPlaylist, midi.widPianoRoll):
            transport.globalTransport(midi.FPT_Jog, -1)
            self._display_hint('Navigate', 'Left')
        elif window == _WID_PLUGIN and (self._flex_column(-1) or self._jog.arrow(-1)):
            pass
        else:
            debug.log('NavLeft', 'Unhandled window type')
            return False
        self._button_hold_action_committed = True
        return True

    def _focused_window_nav_right(self):
        window = self._get_focused_window()
        if window is None:
            debug.log('NavRight', 'No focused window')
            return False
        debug.log('NavRight', 'Focused window: %s' % str(window))
        if window == midi.widBrowser:
            ui.navigateBrowserTabs(midi.FPT_Right)
            self._display_hint('Browser Tab', 'Next')
        elif window in (midi.widMixer, midi.widChannelRack, midi.widPlaylist, midi.widPianoRoll):
            transport.globalTransport(midi.FPT_Jog, 1)
            self._display_hint('Navigate', 'Right')
        elif window == _WID_PLUGIN and (self._flex_column(1) or self._jog.arrow(1)):
            pass
        else:
            debug.log('NavRight', 'Unhandled window type')
            return False
        self._button_hold_action_committed = True
        return True

    def OnNavigationKnobTurned(self, event):
        delta = self._get_knob_delta(event)
        debug.log('OnNavigationKnob', 'Delta = %d' % delta, event=event)
        if self._metro_held:
            self._nudge_tempo(delta * float(getattr(config, 'METRO_TEMPO_JOG_STEP', 1.0)))
            return
        if self._window_nav_turn(delta):
            return
        if not self._window_nav_mode and not self._window_select_mode:
            if self._focused_window_nav_turn(delta):
                return
        if self._button_mode == arturia_macros.SAVE_BUTTON:
            self._change_playlist_track(delta)
        elif self._button_mode or self._locked_mode:
            self._macros.on_macro_actions(self._button_mode | self._locked_mode, arturia_macros.NAV_WHEEL, delta)
            self._button_hold_action_committed = True
        else:
            self._navigation.UpdateValue(delta)

    _KNOB_MAPPING = {
        0: midi.REC_Chan_Plugin_First + 18,
        1: midi.REC_Chan_Plugin_First + 20,
        2: midi.REC_Chan_Plugin_First + 19,
        3: midi.REC_Chan_Plugin_First + 5,
        4: midi.REC_Chan_Plugin_First + 6,
        5: midi.REC_Chan_Plugin_First + 7,
        6: midi.REC_Chan_Plugin_First + 8,
        7: midi.REC_Chan_Plugin_First + 9,
        8: midi.REC_Chan_Plugin_First + 0,
    }

    def OnPanKnobTurned(self, event):
        idx = event.controlNum - 16
        delta = self._get_knob_delta(event)
        self._button_hold_action_committed = True
        if self._button_mode or self._locked_mode:
            macro_id = idx + arturia_macros.ENCODER1
            self._macros.on_macro_actions(self._button_mode | self._locked_mode, macro_id, delta)
        elif self._button_mode == 0:
            self._controller.encoders().ProcessKnobInput(event, idx, delta)

    def _nudge_tempo(self, change):
        """Changes the project tempo by `change` BPM (Metro held)."""
        self._metro_used = True
        bpm = float(mixer.getCurrentTempo())
        if bpm > 1000:      # FL reports BPM x 1000
            bpm /= 1000.0
        bpm = min(522.0, max(10.0, bpm + change))
        general.processRECEvent(midi.REC_Tempo, int(round(bpm * 1000)), midi.REC_Control | midi.REC_UpdateControl)
        self._display_hint('Tempo', '%.1f BPM' % bpm)

    def _metro_skip(self, event, direction):
        """<< >> while Metro is held. Returns True when the event was used for tempo."""
        if self._is_pressed(event):
            if not self._metro_held:
                return False
            self._metro_eaten.add(event.controlNum)
            self._nudge_tempo(direction * float(getattr(config, 'METRO_TEMPO_SKIP_STEP', 10.0)))
            return True
        if event.controlNum in self._metro_eaten:
            self._metro_eaten.discard(event.controlNum)
            return True
        return False

    def OnTransportsBack(self, event):
        debug.log('OnTransportsBack', 'Dispatched', event=event)
        if self._metro_skip(event, -1):
            return
        if self._is_pressed(event):
            transport.continuousMove(-1, SS_START)
            self._controller.paged_display().SetActivePage('Time Marker')
        else:
            transport.continuousMove(-1, SS_STOP)
            self._controller.paged_display().SetActivePage('status')

    def OnTransportsForward(self, event):
        debug.log('OnTransportsForward', 'Dispatched', event=event)
        if self._metro_skip(event, 1):
            return
        if self._is_pressed(event):
            transport.continuousMove(1, SS_START)
            self._controller.paged_display().SetActivePage('Time Marker')
        else:
            transport.continuousMove(1, SS_STOP)
            self._controller.paged_display().SetActivePage('status')

    def OnTransportsStop(self, event):
        if self._is_pressed(event):
            self._button_mode |= arturia_macros.STOP_BUTTON
            self._button_hold_action_committed = False
            debug.log('OnTransportsStop [down]', 'Dispatched', event=event)
            data1 = arturia_midi.INTER_SCRIPT_DATA1_BTN_DOWN_CMD
        else:
            debug.log('OnTransportsStop [up]', 'Dispatched', event=event)
            data1 = arturia_midi.INTER_SCRIPT_DATA1_BTN_UP_CMD
            self._button_mode &= ~arturia_macros.STOP_BUTTON
            if not self._button_hold_action_committed:
                self._controller.metronome().Reset()
                transport.stop()

        arturia_midi.dispatch_message_to_other_scripts(
            arturia_midi.INTER_SCRIPT_STATUS_BYTE,
            data1,
            event.controlNum)

    def _show_and_focus(self, window):
        ui.showWindow(window)
        ui.setFocused(window)

    def OnTransportsPausePlay(self, event):
        debug.log('OnTransportsPausePlay', 'Dispatched', event=event)
        if self._is_pressed(event):
            self._button_mode |= arturia_macros.PLAY_BUTTON
            self._button_hold_action_committed = False
        else:
            self._button_mode &= ~arturia_macros.PLAY_BUTTON
            if self._button_hold_action_committed:
                # Update event happened so do not process button release.
                return
            song_mode = transport.getLoopMode() == 1
            if config.ENABLE_PIANO_ROLL_FOCUS_DURING_RECORD_AND_PLAYBACK:
                if song_mode:
                    self._show_and_focus(midi.widPlaylist)
                else:
                    self._show_and_focus(midi.widPianoRoll)
            transport.globalTransport(midi.FPT_Play, midi.FPT_Play, event.pmeFlags)

    def OnTransportsRecord(self, event):
        if self._is_pressed(event):
            debug.log('OnTransportsRecord [down]', 'Dispatched', event=event)
            self._button_mode |= arturia_macros.REC_BUTTON
            self._button_hold_action_committed = False
            arturia_midi.dispatch_message_to_other_scripts(
                arturia_midi.INTER_SCRIPT_STATUS_BYTE,
                arturia_midi.INTER_SCRIPT_DATA1_BTN_DOWN_CMD,
                event.controlNum)
        else:
            # Release event
            self._button_mode &= ~arturia_macros.REC_BUTTON
            arturia_midi.dispatch_message_to_other_scripts(
                arturia_midi.INTER_SCRIPT_STATUS_BYTE,
                arturia_midi.INTER_SCRIPT_DATA1_BTN_UP_CMD,
                event.controlNum)
            if self._button_hold_action_committed:
                # Update event happened so do not process button release.
                return
            debug.log('OnTransportsRecord [up]', 'Dispatched', event=event)
            if not self._is_pad_recording:
                transport.record()

    def OnTransportsLoop(self, event):
        debug.log('OnTransportsLoop', 'Dispatched', event=event)
        if self._is_pressed(event):
            self._button_mode |= arturia_macros.LOOP_BUTTON
            self._button_hold_action_committed = False
        else:
            self._button_mode &= ~arturia_macros.LOOP_BUTTON
            if self._button_hold_action_committed:
                return
            transport.globalTransport(midi.FPT_LoopRecord, midi.FPT_LoopRecord, event.pmeFlags)

    def OnGlobalSave(self, event):
        debug.log('OnGlobalSave', 'Dispatched', event=event)
        if self._is_pressed(event):
            self._button_mode |= arturia_macros.SAVE_BUTTON
            self._button_hold_action_committed = False
        else:
            self._button_mode &= ~arturia_macros.SAVE_BUTTON
            if not self._button_hold_action_committed:
                transport.setLoopMode()

    def OnGlobalIn(self, event):
        if arturia_leds.ESSENTIAL_KEYBOARD:
            if self._punched:
                # Dispatch to punchOut for essential keyboards since essential only has one punch button.
                self.OnGlobalOut(event)
                return
        self._punched = True
        debug.log('OnGlobalIn', 'Dispatched', event=event)
        transport.globalTransport(midi.FPT_PunchIn, midi.FPT_PunchIn, event.pmeFlags)
        self._controller.lights().SetLights({ArturiaLights.ID_GLOBAL_IN: ArturiaLights.LED_ON})

    def OnGlobalOut(self, event):
        debug.log('OnGlobalOut', 'Dispatched', event=event)
        self._punched = False
        transport.globalTransport(midi.FPT_PunchOut, midi.FPT_PunchOut, event.pmeFlags)
        Actions.fl_windows_shortcut("right", ctrl=1)
        Actions.fl_windows_shortcut("left", ctrl=1)

        if arrangement.selectionStart() < 0:
            self._controller.lights().SetLights({ArturiaLights.ID_GLOBAL_IN: ArturiaLights.LED_OFF})

    def OnGlobalMetro(self, event):
        debug.log('OnGlobalMetro', 'Dispatched', event=event)
        if not getattr(config, 'METRO_TEMPO_MODIFIER', True):
            if self._is_pressed(event):
                transport.globalTransport(midi.FPT_Metronome, midi.FPT_Metronome, event.pmeFlags)
            return
        if self._is_pressed(event):
            self._metro_held = True
            self._metro_used = False
            return
        tapped = self._metro_held and not self._metro_used
        self._metro_held = False
        if tapped:
            transport.globalTransport(midi.FPT_Metronome, midi.FPT_Metronome, event.pmeFlags)

    def OnGlobalUndo(self, event):
        debug.log('OnGlobalUndo', 'Dispatched', event=event)
        self._detect_long_press(event, self.OnGlobalUndoShortPress, self.OnGlobalUndoLongPress)

    def OnGlobalUndoShortPress(self, event):
        debug.log('OnGlobalUndo (short press)', 'Dispatched', event=event)
        transport.globalTransport(midi.FPT_Undo, midi.FPT_Undo, event.pmeFlags)

    def OnGlobalUndoLongPress(self, event):
        debug.log('OnGlobalUndo (long press)', 'Dispatched', event=event)
        # Clear current pattern
        self._show_and_focus(midi.widChannelRack)
        ui.cut()
        self._display_hint('CLEARED ACTIVE', 'CHANNEL PATTERN')

    def OnTrackSolo(self, event):
        debug.log('OnTrackSolo', 'Dispatched', event=event)
        playlist_mode = self._navigation.GetMode() == 'Playlist Track'
        if self._button_mode == arturia_macros.SAVE_BUTTON or playlist_mode:
            current_track = arturia_playlist.current_playlist_track()
            playlist.soloTrack(current_track)
            status = playlist.isTrackSolo(current_track)
            self._display_playlist_track_op_hint("Solo Playlist: %d" % status)
            self._button_hold_action_committed = True
        else:
            channels.soloChannel(channels.selectedChannel())

    def OnTrackMute(self, event):
        debug.log('OnTrackMute', 'Dispatched', event=event)
        playlist_mode = self._navigation.GetMode() == 'Playlist Track'
        if self._button_mode == arturia_macros.SAVE_BUTTON or playlist_mode:
            current_track = arturia_playlist.current_playlist_track()
            playlist.muteTrack(current_track)
            status = playlist.isTrackMuted(current_track)
            self._display_playlist_track_op_hint("Mute Playlist: %d" % status)
            self._button_hold_action_committed = True
        else:
            channels.muteChannel(channels.selectedChannel())

    def _detect_long_press(self, event, short_fn, long_fn, duration_ms=None):
        if duration_ms is None:
            duration_ms = int(getattr(config, 'LONG_PRESS_MS', 350))
        control_id = event.controlNum
        if self._is_pressed(event):
            task = self._controller.scheduler().ScheduleTask(lambda: long_fn(event), delay=duration_ms)
            self._long_press_tasks[control_id] = task
        else:
            # Release event. Attempt to cancel the scheduled long press task.
            if control_id in self._long_press_tasks and self._controller.scheduler().CancelTask(
                    self._long_press_tasks[control_id]):
                # Dispatch short function press if successfully cancelled the long press.
                short_fn(event)

    def OnTrackRecord(self, event):
        debug.log('OnTrackRecord', 'Dispatched', event=event)
        self._detect_long_press(event, self.OnTrackRecordShortPress, self.OnTrackRecordLongPress)

    def _new_empty_pattern(self, linked=True):
        pattern_id = patterns.patternCount() + 1
        if linked:
            pattern_name = arturia_playlist.next_pattern_name()
            color = channels.getChannelColor(channels.selectedChannel())
            patterns.setPatternName(pattern_id, pattern_name)
            patterns.setPatternColor(pattern_id, color)
        patterns.jumpToPattern(pattern_id)
        patterns.selectPattern(pattern_id, 1)
        return pattern_id

    def _new_pattern_from_selected(self):
        self._show_and_focus(midi.widPianoRoll)
        ui.copy()
        self._new_empty_pattern()
        ui.paste()
        # Hack to fix the pattern shift by moving it to far left most.
        transport.globalTransport(midi.FPT_StripJog, -midi.FromMIDI_Max)
        # Deselect region once we've copied it out.
        transport.globalTransport(midi.FPT_PunchOut, midi.FPT_PunchOut)

    def _clone_active_pattern(self):
        active_channel = channels.selectedChannel()
        self._show_and_focus(midi.widChannelRack)
        channels.selectAll()
        ui.copy()
        self._new_empty_pattern()
        ui.paste()
        self._select_one_channel(active_channel)

    def _next_free_mixer_track(self):
        last_track = 0
        for i in range(channels.channelCount()):
            if i == channels.selectedChannel():
                # Skip the assignment for the channel we are assigning.
                continue
            last_track = max(last_track, channels.getTargetFxTrack(i))
        return last_track + 1

    def OnTrackRecordShortPress(self, event):
        debug.log('OnTrackRecord Short', 'Dispatched', event=event)
        # Piano roll needs to be in focus to determine if a new pattern is needed
        piano_roll_visible = ui.getVisible(midi.widPianoRoll)
        self._show_and_focus(midi.widPianoRoll)
        if arrangement.selectionEnd() > arrangement.selectionStart():
            self._new_pattern_from_selected()
        else:
            self._new_empty_pattern()
        if not piano_roll_visible:
            ui.hideWindow(midi.widPianoRoll)

    def OnTrackRecordLongPress(self, event):
        debug.log('OnTrackRecord Long', 'Dispatched', event=event)
        self._clone_active_pattern()

    def _is_pattern_mode(self):
        return transport.getLoopMode() == 0

    def _display_playlist_track_hint(self):
        self._display_playlist_track_op_hint('Playlist Track')

    def _display_playlist_track_op_hint(self, title):
        track = arturia_playlist.current_playlist_track()
        name = arturia_playlist.get_playlist_track_name(track)
        self._display_hint(title, '%d: %s' % (track, name))

    def _change_playlist_track(self, delta):
        # Adjust track number.
        next = arturia_playlist.current_playlist_track() + delta
        if 0 < next <= playlist.trackCount():
            arturia_playlist.set_playlist_track(next)
        self._display_playlist_track_hint()
        self._button_hold_action_committed = True

    def OnTrackRead(self, event):
        debug.log('OnTrackRead', 'Dispatched', event=event)
        # Move to previous pattern (move up pattern list)
        if self._button_mode == arturia_macros.SAVE_BUTTON:
            # Adjust track number.
            self._change_playlist_track(-1)
        else:
            prev = patterns.patternNumber() - 1
            if prev <= 0:
                return
            arturia_playlist.select_playlist_track_from_pattern(prev)

    def OnTrackWrite(self, event):
        debug.log('OnTrackWrite', 'Dispatched', event=event)
        # Move to next pattern (move down pattern list)
        if self._button_mode == arturia_macros.SAVE_BUTTON:
            # Adjust track number.
            self._change_playlist_track(1)
        else:
            next = patterns.patternNumber() + 1
            if next > patterns.patternCount():
                return
            arturia_playlist.select_playlist_track_from_pattern(next)

    def _arrow_trace(self, side):
        try:
            name = ui.getFocusedPluginName()
        except Exception as e:
            name = 'ERR %r' % (e,)
        debug.status('Arrow', '%s pressed: focused=%r nav=%s target=%r select=%s plugin=%r flex=%s' % (
            side, self._focused_window, self._window_nav_mode, self._window_nav_target,
            self._window_select_mode, name, self._flex_active()))

    def OnNavigationLeft(self, event):
        if self._is_pressed(event):
            self._arrow_trace('<')
            if not self._window_nav_mode and not self._window_select_mode:
                if self._focused_window_nav_left():
                    return
            elif self._window_nav_mode and self._window_nav_target == _WID_PLUGIN:
                # In window nav mode for plugin: send left arrow (exit pack mode)
                if not Actions.fl_windows_shortcut('left'):
                    ui.previous()
                self._display_hint('Plugin Browser', 'Exit Pack Mode (Left)')
                self._button_hold_action_committed = True
                return
            if self._window_nav_mode and self._window_nav_target == midi.widBrowser:
                ui.navigateBrowserTabs(midi.FPT_Left)
                self._display_hint('Browser Tab', 'Previous')
                self._button_hold_action_committed = True
                return
            if self._button_mode & arturia_macros.RIGHT_BUTTON:
                Actions.escape(None)
                self._button_hold_action_committed = True
                return

            self._button_mode |= arturia_macros.LEFT_BUTTON
            self._button_hold_action_committed = False
        else:
            self._button_mode &= ~arturia_macros.LEFT_BUTTON

    def OnNavigationRight(self, event):
        if self._is_pressed(event):
            self._arrow_trace('>')
            if not self._window_nav_mode and not self._window_select_mode:
                if self._focused_window_nav_right():
                    return
            elif self._window_nav_mode and self._window_nav_target == _WID_PLUGIN:
                # In window nav mode for plugin: send right arrow (pack select/next)
                if not Actions.fl_windows_shortcut('right'):
                    ui.next()
                self._display_hint('Plugin Browser', 'Pack Select / Next (Right)')
                self._button_hold_action_committed = True
                return
            if self._window_nav_mode and self._window_nav_target == midi.widBrowser:
                ui.navigateBrowserTabs(midi.FPT_Right)
                self._display_hint('Browser Tab', 'Next')
                self._button_hold_action_committed = True
                return
            if self._button_mode & arturia_macros.LEFT_BUTTON:
                Actions.escape(None)
                self._button_hold_action_committed = True
                return

            self._button_mode |= arturia_macros.RIGHT_BUTTON
            self._button_hold_action_committed = False
        else:
            self._button_mode &= ~arturia_macros.RIGHT_BUTTON

    def OnCategory(self, event):
        """Arturia's dedicated CATEGORY button. Short press: existing plugin-browser behavior.
        Long press (2s, deliberately longer than the usual 450ms - this changes a setting, not a
        navigation action, so it shouldn't fire by accident): toggles the auto-mapper between
        FIXED_SLOTS and DYNAMIC_RANKED mode."""
        self._detect_long_press(event, self.OnCategoryShortPress, self.OnCategoryLongPress,
                                duration_ms=AUTO_MAPPER_MODE_TOGGLE_LONG_PRESS_MS)

    def OnCategoryShortPress(self, event):
        """Arturia's dedicated CATEGORY button (built for Analog Lab-style tag filtering).

        On a focused/targeted plugin window (e.g. FLEX), opens its internal Tags panel
        via an emulated Right keystroke - see PLUGIN_CATEGORY_KEY.
        """
        window = self._window_nav_target if self._window_nav_mode else self._get_focused_window()
        if window == _WID_PLUGIN:
            if not Actions.fl_windows_shortcut(PLUGIN_CATEGORY_KEY):
                # Fallback: FL's generic next-preset (same as Right arrow in FLEX)
                ui.next()
                debug.log('OnCategory', 'pykeys unavailable - used ui.next() fallback')
            self._display_hint('Plugin Browser', 'Tags (Right)')
        elif window == midi.widBrowser:
            # Go up one level in the browser tree (per the intended design: Cat/Char = "leave
            # current browser depth"). This was previously Actions.escape(None), which closes/
            # dismisses the browser rather than stepping up a level - a different action.
            if not Actions.fl_windows_shortcut(BROWSER_UP_LEVEL_KEY):
                Actions.escape(None)
                debug.log('OnCategory', 'pykeys unavailable - used Escape fallback')
            self._display_hint('Browser', 'Up a Level')
        else:
            debug.log('OnCategory', 'Not plugin/browser window: %s' % str(window))

    def OnCategoryLongPress(self, event):
        self._toggle_menu()
        self._button_hold_action_committed = True

    def OnPreset(self, event):
        """Short press advances a preset; long press toggles the Encoder 8 volume override."""
        self._detect_long_press(event, self.OnPresetShortPress, self.OnPresetLongPress,
                                duration_ms=AUTO_MAPPER_MODE_TOGGLE_LONG_PRESS_MS)

    def OnPresetShortPress(self, event):
        window = self._window_nav_target if self._window_nav_mode else self._get_focused_window()
        if window == _WID_PLUGIN:
            ui.next()
            self._display_hint('Plugin Browser', 'Next Preset')

    def OnPresetLongPress(self, event):
        enabled = arturia_auto_mapper.get_instance().ToggleEncoder8VolumeOverride()
        self._display_hint('Encoder 8 Volume', 'Enabled' if enabled else 'Disabled')
        debug.log('OnPresetLongPress', 'Encoder 8 volume override %s' % ('enabled' if enabled else 'disabled'))

    def OnNavigationLeftShortPress(self, event):
        debug.log('OnNavigationLeftShortPress', 'Dispatched', event=event)
        if self._button_hold_action_committed:
            return
        self._navigation.PreviousMode()

    def OnNavigationRightShortPress(self, event):
        debug.log('OnNavigationRightShortPress', 'Dispatched', event=event)
        if self._button_hold_action_committed:
            return
        self._navigation.NextMode()

    def OnNavigationKnobLongPressOrShort(self, event):
        self._detect_long_press(
            event,
            self.OnNavigationKnobShortPress,
            self.OnNavigationKnobLongPress,
            duration_ms=WINDOW_SELECT_LONG_PRESS_MS)

    def OnNavigationKnobShortPress(self, event):
        debug.log('OnNavigationKnobShortPress', 'Dispatched', event=event)
        if self._window_nav_mode:
            self._window_mode_entered_ms = time.monotonic() * 1000
        if (self._jog.in_param_mode() and not self._window_select_mode and not self._window_nav_mode
                and self._get_focused_window() == _WID_PLUGIN):
            # Jog press while editing a parameter = back to patch stepping
            self._jog.exit_param_mode()
            self._button_hold_action_committed = True
            return
        if (not self._window_select_mode and not self._window_nav_mode
                and self._get_focused_window() == _WID_PLUGIN and self._flex_active()):
            # FLEX: the jog press is Enter (loads the highlighted preset)
            rc, err = self._wsh_send('{ENTER}') if getattr(config, 'FLEX_WSH', True) else (None, 'off')
            debug.status('FLEX', 'jog press ENTER via wsh -> %r %s' % (rc, err))
            if err and not self._send_key_spec('return'):
                Actions.enter(None)
            self._button_hold_action_committed = True
            return
        if self._window_select_mode:
            # A short press commits the highlighted window and immediately hands
            # the encoder over to contextual navigation for that window.
            self._focus_window_target()
            return
        if self._window_nav_mode:
            # A short press in contextual navigation acts as Enter/select.
            if self._window_nav_target == midi.widBrowser:
                try:
                    ui.selectBrowserMenuItem()
                except Exception:
                    Actions.enter(None)
            else:
                Actions.enter(None)
            self._button_hold_action_committed = True
            return

        # Same implicit-focus behavior Left/Right/turn already have (see
        # _focused_window_nav_left/right, _navigate_window) - no need to explicitly enter the
        # window-select modal every time just to add/remove a highlighted browser item. Only the
        # Browser gets this; other windows keep their existing default knob-press behavior below
        # (bring the focused plugin's editor to front / hide it) rather than being silently
        # reinterpreted as "Enter".
        if self._get_focused_window() == midi.widBrowser:
            try:
                ui.selectBrowserMenuItem()
            except Exception:
                Actions.enter(None)
            self._button_hold_action_committed = True
            return

        # Channel Rack: bring the selected channel's plugin editor to front, or hide it if
        # already showing. Previously this fell through to OnNavigationKnobPressed, which
        # routes through the legacy cyclic NavigationMode system (Channel/Volume/Panning/.../
        # Playlist Track/...) - whatever mode that system happened to be sitting in (e.g.
        # "Playlist Track") would fire instead, which is what made the jog press appear to
        # randomly hide Channel Rack and jump to the Playlist.
        if self._get_focused_window() == midi.widChannelRack:
            self.OnChannelKnobPress()
            self._button_hold_action_committed = True
            return

        self.OnNavigationKnobPressed(event)

    def OnNavigationKnobLongPress(self, event):
        debug.log('OnNavigationKnobLongPress', 'Dispatched', event=event)
        self._toggle_menu()

    def OnNavigationKnobPressed(self, event):
        # Kept as the original normal short-press behaviour.  Long-press handling
        # is wrapped by _detect_long_press below.
        debug.log('OnNavigationKnobPressed', 'Dispatched', event=event)
        self._button_hold_action_committed = True
        was_locked = self._locked_mode
        if self._button_mode & arturia_macros.LOOP_BUTTON:
            self._locked_mode = arturia_macros.LOOP_BUTTON
            self._display_hint('Entering', 'Move Mode')
        elif self._button_mode & arturia_macros.REC_BUTTON:
            self._locked_mode = arturia_macros.REC_BUTTON
            self._display_hint('Entering', 'H. Scroll Mode')
        elif self._button_mode:
            self._locked_mode = self._button_mode
            self._display_hint('Locking', 'Modifier Button')
        else:
            self._locked_mode = 0
            if not was_locked:
                self._navigation.NotifyKnobPressed()
            else:
                self._display_hint('Exiting mode')

    def OnBankNext(self, event):
        self._detect_long_press(event, self.OnBankNextShortPress, self.OnBankNextLongPress)

    def OnBankNextShortPress(self, event):
        debug.log('OnBankNext (short)', 'Dispatched', event=event)
        if self._controller.encoders().TryLayerDismiss():   # v1.1.3-21: only while focus is lost
            return
        if self._controller.encoders().IsPluginMode():
            # Live poll, not the throttled/cached _get_focused_window(): this only runs on a
            # discrete button press, so the cost is negligible, and a stale cache here was the
            # actual cause of paging working once then silently going inert (the cache can miss
            # a floating/undocked third-party plugin editor between its throttled refreshes).
            if not ui.getFocused(_WID_PLUGIN):
                debug.log('OnBankNext', 'Ignored: plugin bank is not active')
                return
        self._controller.encoders().NextControlsPage()

    def OnBankNextLongPress(self, event):
        debug.log('OnBankNext (long)', 'Dispatched', event=event)
        if self._controller.encoders().TryLayerDismiss():   # v1.1.3-21: only while focus is lost
            return
        if self._controller.encoders().IsPluginMode():
            self._cycle_map_mode()
        else:
            self._controller.encoders().ToggleKnobMode()

    def OnBankPrev(self, event):
        self._detect_long_press(event, self.OnBankPrevShortPress, self.OnBankPrevLongPress)

    def OnBankPrevShortPress(self, event):
        debug.log('OnBankPrev (short)', 'Dispatched', event=event)
        if self._controller.encoders().TryLayerCapture():   # v1.1.3-21: only while focus is lost
            return
        if self._controller.encoders().IsPluginMode():
            if not ui.getFocused(_WID_PLUGIN):
                debug.log('OnBankPrev', 'Ignored: plugin bank is not active')
                return
        self._controller.encoders().PrevControlsPage()

    def OnBankPrevLongPress(self, event):
        debug.log('OnBankPrev (long)', 'Dispatched', event=event)
        self._controller.encoders().ToggleCurrentMode()

    def OnLivePart1(self, event):
        debug.log('OnLivePart1', 'Cycle parameter bank forward', event=event)
        if not self._is_pressed(event):
            return
        if ui.getFocused(_WID_PLUGIN) and self._controller.encoders().IsPluginMode():
            self._controller.encoders().NextControlsPage()

    def OnLivePart2(self, event):
        debug.log('OnLivePart2', 'Cycle parameter bank backward', event=event)
        if not self._is_pressed(event):
            return
        if ui.getFocused(_WID_PLUGIN) and self._controller.encoders().IsPluginMode():
            self._controller.encoders().PrevControlsPage()

    def OnBankSelect(self, event):
        bank_index = event.controlNum - 24
        debug.log('OnBankSelect', 'Selected bank index=%d' % bank_index, event=event)
        if self._button_mode or self._locked_mode:
            debug.log('OnBankSelect', 'Dispatching macro. Mod=%d, index=%d' % (self._button_mode, bank_index),
                      event=event)
            channel_index = self._controller.encoders().GetBankChannelIndex(bank_index)
            self._macros.on_macro_actions(self._button_mode | self._locked_mode, bank_index, channel_index)
            self._button_hold_action_committed = True
        else:
            self._controller.encoders().ProcessBankSelection(event, bank_index)

    def OnStartOrEndSliderEvent(self, event):
        debug.log('OnStartOrEndSliderEvent', 'Dispatched', event=event)
        self._controller.encoders().StartOrEndSliderInput()

    _NOTE_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')

    def NotifyNote(self, event):
        """Keys / pads that nothing handled: flash briefly, the last real activity stays."""
        if not getattr(config, 'STATUS_SHOW_NOTES', True):
            return
        try:
            if (event.status & 0xF0) != 0x90 or event.data2 <= 0 or event.handled:
                return
            now = time.monotonic() * 1000
            if now - self._last_note_flash_ms < 150:
                return
            self._last_note_flash_ms = now
            n = event.data1
            self._display_hint('Note', '%s%d v%d' % (self._NOTE_NAMES[n % 12], n // 12 - 1, event.data2),
                               transient=True)
        except Exception:
            pass

    def _display_hint(self, line1=None, line2=None, transient=False):
        if line1 is None:
            line1 = ' '
        if line2 is None:
            line2 = ' '
        if not transient:
            self._status.activity(line1, line2)   # stays on the LCD after the flash
        self._controller.paged_display().SetPageLines('hint', line1=line1, line2=line2)
        self._controller.paged_display().SetActivePage(
            'hint', expires=getattr(config, 'STATUS_FLASH_MS', 2500))

    def _select_one_channel(self, index):
        if SCRIPT_VERSION >= 8:
            channels.selectOneChannel(index)
        else:
            channels.deselectAll()
            channels.selectChannel(index, 1)
        if config.ENABLE_CONTROLS_FL_HINTS:
            ui.setHintMsg('[%d:%d] %s' % (channels.selectedChannel() + 1, patterns.patternNumber(),
                                          channels.getChannelName(channels.selectedChannel())))
