"""Persistent LCD status: the last real activity stays on screen, with a shortcode for where you
are in FL Studio (BRW / CHR3 / PR2 / TRK5 / VST3 ...). Brief hints and unmapped presses flash on
top and the previous activity returns afterwards, so the LCD always shows a coherent state."""
import time

import channels
import midi
import mixer
import patterns
import ui

import config

LCD_WIDTH = 16
_CONTEXT_CACHE_MS = 250


def fit_line(title, value):
    """'Cutoff' + '63%' -> 'Cutoff       63%' within 16 chars (value kept whole where possible)."""
    title = (title or '').strip()
    value = (value or '').strip()
    if not value:
        return title[:LCD_WIDTH]
    value = value[:8]
    room = LCD_WIDTH - len(value) - 1
    return title[:max(room, 0)].ljust(max(room, 0)) + ' ' + value


class StatusLine:
    def __init__(self):
        self._activity = None       # (title, value) of the last real activity
        self._idle_text = ' '       # shown on line 2 until the first activity (pattern name)
        self._tag = ''              # e.g. '>' while the jog edits a parameter
        self._context_fn = None
        self._on_change = None
        self._ctx_cache = ('FL', '')
        self._ctx_time = 0

    # --- wiring -------------------------------------------------------------------------------
    def set_context_fn(self, fn):
        self._context_fn = fn

    def set_on_change(self, fn):
        self._on_change = fn

    # --- state --------------------------------------------------------------------------------
    def activity(self, title, value=''):
        self._activity = (title or '', value or '')
        self._changed()

    def set_idle_text(self, text):
        self._idle_text = text or ' '

    def set_tag(self, tag):
        if tag != self._tag:
            self._tag = tag
            self._changed()

    def invalidate(self):
        self._ctx_time = 0
        self._changed()

    def _changed(self):
        if self._on_change:
            try:
                self._on_change()
            except Exception:
                pass

    # --- rendering ----------------------------------------------------------------------------
    def context(self):
        now = time.monotonic() * 1000
        if self._context_fn and now - self._ctx_time > _CONTEXT_CACHE_MS:
            try:
                self._ctx_cache = self._context_fn()
            except Exception:
                pass
            self._ctx_time = now
        return self._ctx_cache

    def line1(self):
        try:
            return self._line1()
        except Exception:
            return ' '

    def line2(self):
        try:
            return self._line2()
        except Exception:
            return ' '

    def _line1(self):
        code, name = self.context()
        text = code + self._tag
        if name:
            text += ' ' + name
        return text[:LCD_WIDTH]

    def _line2(self):
        if self._activity is None:
            return self._idle_text[:LCD_WIDTH]
        return fit_line(*self._activity)


_instance = None


def get_instance():
    global _instance
    if _instance is None:
        _instance = StatusLine()
    return _instance


def make_context_fn(get_window, playlist_track_fn=None):
    """Builds the (code, name) provider from the processor's cached focused window."""
    codes = getattr(config, 'STATUS_CODES', {})

    def code_for(key, default):
        return codes.get(key, default)

    def fn():
        w = get_window()
        ch = channels.selectedChannel()
        if w == midi.widBrowser:
            return code_for('browser', 'BRW'), ''
        if w == midi.widPlugin:
            name = ''
            try:
                name = ui.getFocusedPluginName() or ''
            except Exception:
                pass
            return '%s%d' % (code_for('plugin', 'VST'), ch + 1), name or channels.getChannelName(ch)
        if w == midi.widChannelRack:
            return '%s%d' % (code_for('channel_rack', 'CHR'), ch + 1), channels.getChannelName(ch)
        if w == midi.widPianoRoll:
            n = patterns.patternNumber()
            return '%s%d' % (code_for('piano_roll', 'PR'), n), patterns.getPatternName(n)
        if w == midi.widPlaylist:
            tr = playlist_track_fn() if playlist_track_fn else 0
            return '%s%d' % (code_for('playlist', 'PL'), tr), ''
        if w == midi.widMixer:
            t = mixer.trackNumber()
            return '%s%d' % (code_for('mixer', 'TRK'), t), mixer.getTrackName(t)
        return code_for('other', 'FL'), ''
    return fn
