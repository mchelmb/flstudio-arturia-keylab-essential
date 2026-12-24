# CHANGELOG
# 2026-12-24  (v1.1.3-25) RecordCountIn: the Record LED is also re-sent while record is off, so a dropped "off" update
#             can no longer leave it lit.
# 2026-12-24  (v1.1.3-24) RecordCountIn: the Record LED is re-sent every LED_REFRESH_MS, so it stays lit while recording
#             even if an update is dropped by the LED rate limit or overwritten.
# 2026-12-23  (v1.1.3-22) RecordCountIn: the Record button blinks once per beat during the count-in before recording and
#             stays lit while recording (visual metronome + lead-in cue). RECORD_COUNTIN_FLASH, RECORD_LEADIN_BARS,
#             RECORD_BEATS_PER_BAR; [Rec] console lines trace every state change.
from arturia_leds import ArturiaLights

import arturia_leds

import time

import channels
import config
import mixer
import playlist
import transport
import ui

from debug import log


class VisualMetronome:
    """ Manages animating button lights when song/pattern is playing so that user has a visual metronome. """
    def __init__(self, lights):
        self._beat_count = 0
        self._bar_count = -1  # First beat is always a bar, so this needs to get incremented to 0
        self._lights = lights
        self._last_bst_position = (1, 0, 1)

    def Reset(self):
        """ Resets the metronome so that it begins from a rewinded playback state. """
        self._beat_count = 0
        self._bar_count = -1
        # Also turn off all lights
        self._lights.SetLights({
            ArturiaLights.ID_TRANSPORTS_REWIND: ArturiaLights.LED_OFF,
            ArturiaLights.ID_TRANSPORTS_FORWARD: ArturiaLights.LED_OFF,
        })

    def ProcessBeat(self, value):
        """ Notify the metronome that a beat occured (e.g. OnUpdateBeatIndicator). """
        if config.METRONOME_LIGHTS_ONLY_WHEN_METRONOME_ENABLED and not ui.isMetronomeEnabled():
            # Disable metronome if configured to correlate to metronome toggle and is disabled.
            return

        should_color_pads = ((not arturia_leds.ESSENTIAL_KEYBOARD and config.ENABLE_MK2_COLORIZE_PAD_LIGHTS) or
                             (arturia_leds.ESSENTIAL_KEYBOARD and config.ENABLE_COLORIZE_BANK_LIGHTS))
        zero_val = 0
        on_val = ArturiaLights.LED_ON
        if should_color_pads:
            channel_idx = channels.selectedChannel()
            color_val = channels.getChannelColor(channel_idx)
            zero_val = ArturiaLights.fadedColor(color_val)
            on_val = ArturiaLights.fullColor(color_val)

        lights = ArturiaLights.ZeroMatrix(zero=zero_val)
        current_bst_position = (playlist.getVisTimeBar(),
                                playlist.getVisTimeStep(),
                                playlist.getVisTimeTick())
        if current_bst_position < self._last_bst_position:
            self.Reset()

        self._last_bst_position = current_bst_position

        if value == 2:
            # Indicates regular beat
            self._beat_count += 1

        if value == 1:
            # Indicates beat at a bar
            self._beat_count = 0
            self._bar_count += 1

        num_rows = len(lights)
        num_cols = len(lights[0])
        if value != 0:
            row = self._bar_count % num_rows
            col = self._beat_count % num_cols
            lights[row][col] = on_val
            two_step = self._beat_count % 2 == 0

            if config.ENABLE_PAD_METRONOME_LIGHTS:
                self._lights.SetPadLights(lights, rgb=should_color_pads)

            if config.ENABLE_TRANSPORTS_METRONOME_LIGHTS:
                self._lights.SetLights({
                    ArturiaLights.ID_TRANSPORTS_REWIND: ArturiaLights.AsOnOffByte(two_step),
                    ArturiaLights.ID_TRANSPORTS_FORWARD: ArturiaLights.AsOnOffByte(not two_step),
                })


class RecordCountIn:
    """Record button as a count-in cue. ARMED = record pressed, not playing (lit, as before). When playback starts and FL
    counts in (precount on) the button blinks once per beat for RECORD_LEADIN_BARS x RECORD_BEATS_PER_BAR beats at the
    current tempo, then stays lit while recording. Pure timing from the tempo; FL exposes no count-in length."""
    IDLE, ARMED, COUNTIN, RECORDING = 0, 1, 2, 3
    NAMES = ('idle', 'armed', 'count-in', 'recording')
    LED_REFRESH_MS = 200

    def __init__(self, lights):
        self._lights = lights
        self._state = RecordCountIn.IDLE
        self._t0 = 0.0
        self._beat_ms = 500.0
        self._total_beats = 4
        self._led = False       # LED value while counting in
        self._last_sent = None
        self._sent_ms = 0.0

    def _to(self, state, why):
        log('Rec', '%s -> %s (%s) rec=%s playing=%s precount=%s' % (
            RecordCountIn.NAMES[self._state], RecordCountIn.NAMES[state], why,
            transport.isRecording(), transport.isPlaying(), ui.isPrecountEnabled()))
        self._state = state
        self._last_sent = None

    def _set_led(self, on):
        now_ms = time.monotonic() * 1000
        if on != self._last_sent or now_ms - self._sent_ms >= RecordCountIn.LED_REFRESH_MS:
            self._last_sent = on
            self._sent_ms = now_ms
            self._lights.SetLights({ArturiaLights.ID_TRANSPORTS_RECORD: ArturiaLights.AsOnOffByte(on)})

    def LedValue(self):
        """Value for the Record LED when FL syncs the LEDs (so the sync does not undo the blink)."""
        if self._state == RecordCountIn.COUNTIN:
            return ArturiaLights.AsOnOffByte(self._led)
        return ArturiaLights.AsOnOffByte(transport.isRecording())

    def _begin(self, now_ms, why):
        if not ui.isPrecountEnabled():
            self._to(RecordCountIn.RECORDING, why + ', no precount')
            return
        bpm = float(mixer.getCurrentTempo())
        if bpm > 1000:
            bpm /= 1000.0
        self._beat_ms = 60000.0 / max(bpm, 20.0)
        self._total_beats = max(1, int(getattr(config, 'RECORD_LEADIN_BARS', 1)) * int(getattr(config, 'RECORD_BEATS_PER_BAR', 4)))
        self._t0 = now_ms
        self._to(RecordCountIn.COUNTIN, '%s: %d beats at %.1f bpm' % (why, self._total_beats, 60000.0 / self._beat_ms))

    def OnBeat(self, value):
        """OnUpdateBeatIndicator: the first beat after arming starts the count-in even if isPlaying() lags."""
        if (getattr(config, 'RECORD_COUNTIN_FLASH', True) and self._state == RecordCountIn.ARMED
                and value in (1, 2) and transport.isRecording()):
            self._begin(time.monotonic() * 1000, 'beat callback')

    def Idle(self, now_ms):
        if not getattr(config, 'RECORD_COUNTIN_FLASH', True):
            self._state = RecordCountIn.IDLE
            return
        if not transport.isRecording():
            if self._state != RecordCountIn.IDLE:
                self._to(RecordCountIn.IDLE, 'record off')
            self._set_led(False)
            return
        playing = transport.isPlaying()
        if self._state == RecordCountIn.IDLE:
            self._to(RecordCountIn.RECORDING if playing else RecordCountIn.ARMED, 'record on')
        elif self._state == RecordCountIn.ARMED and playing:
            self._begin(now_ms, 'playback started')
        elif self._state == RecordCountIn.RECORDING and not playing:
            self._to(RecordCountIn.ARMED, 'playback stopped, still armed')
        if self._state == RecordCountIn.COUNTIN:
            beats = (now_ms - self._t0) / self._beat_ms
            if beats >= self._total_beats:
                self._to(RecordCountIn.RECORDING, 'count-in done')
                self._set_led(True)
            else:
                self._led = (beats - int(beats)) < 0.5       # lit for the first half of every beat
                self._set_led(self._led)
        elif self._state in (RecordCountIn.ARMED, RecordCountIn.RECORDING):
            self._set_led(True)
