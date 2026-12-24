# CHANGELOG
# 2026-12-23  (v1.1.3-23) set_patch(): patch mode shows the pack tag on line 1 ('VST1: FLEX> STR') and 'Patch > <name>' as a
#             ping-pong scrolling line 2. Any other activity clears it.
"""Persistent LCD status: the last real activity stays on screen, with a shortcode for where you
are in FL Studio (BRW / CHR3 / PR2 / TRK5 / VST3 ...). Brief hints and unmapped presses flash on
top and the previous activity returns afterwards, so the LCD always shows a coherent state."""
import re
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
        self._shown_key = None
        self._since = 0
        self._last_tick_text = None
        self._patch = None          # (code, pack, 'Patch > name', since_ms) while a patch name is on show

    # --- wiring -------------------------------------------------------------------------------
    def set_context_fn(self, fn):
        self._context_fn = fn

    def set_on_change(self, fn):
        self._on_change = fn

    # --- state --------------------------------------------------------------------------------
    def activity(self, title, value=''):
        self._activity = (title or '', value or '')
        self._patch = None
        self._changed()

    def set_idle_text(self, text):
        self._idle_text = text or ' '

    def set_patch(self, pack, name):
        """Patch name on show: line 2 scrolls 'Patch > name', line 1 gets '> pack' after the plugin name."""
        text = getattr(config, 'JOG_PATCH_PREFIX', 'Patch > ') + (name or '')
        self._patch = (self.context()[0], pack or '', text, time.monotonic() * 1000)
        self._changed()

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

    @staticmethod
    def _marquee(text, room, since_ms, now_ms, step_ms):
        """Ping-pong scroll of text in a window of room characters (pause at both ends)."""
        if len(text) <= room:
            return text
        span = len(text) - room
        pause = 3
        cycle = 2 * (span + pause)
        t = int((now_ms - since_ms) // step_ms) % cycle
        if t < pause:
            off = 0
        elif t < pause + span:
            off = t - pause
        elif t < 2 * pause + span:
            off = span
        else:
            off = span - (t - (2 * pause + span))
        return text[off:off + room]

    def _pack_tail(self, code):
        """'> STR' while a patch name is on show for this window, else ''."""
        p = self._patch
        if p and p[0] == code and p[1] and not self._tag:
            return '> ' + p[1]
        return ''

    def _short(self, code):
        """'ChanRack[2]' -> 'ChR2:'  (abbreviations from config.STATUS_ABBR)."""
        m = re.match(r'(\w+)\[(\d+)\]$', code)
        abbr = getattr(config, 'STATUS_ABBR', {})
        if m:
            return abbr.get(m.group(1), m.group(1)[:3]) + m.group(2) + ':'
        return abbr.get(code, code[:3]) + ':'

    def _line1(self):
        code, name = self.context()
        now = time.monotonic() * 1000
        key = (code, name)
        if key != self._shown_key:
            self._shown_key = key
            self._since = now
        full_ms = getattr(config, 'STATUS_FULL_MS', 1500)
        if now - self._since < full_ms:
            text = code + self._tag
            tail = self._pack_tail(code)
            if name and len(text) + 1 < LCD_WIDTH:
                text += ' ' + name[:max(1, LCD_WIDTH - len(text) - 1 - len(tail))]
            return (text + tail)[:LCD_WIDTH]
        head = self._short(code) + self._tag
        tail = self._pack_tail(code)
        if tail and name:
            return (head + ' ' + name[:max(1, LCD_WIDTH - len(head) - 1 - len(tail))] + tail)[:LCD_WIDTH]
        room = LCD_WIDTH - len(head) - 1
        if not name or room <= 0:
            return head[:LCD_WIDTH]
        if len(name) <= room:
            return head + ' ' + name
        # long name: ping-pong marquee (pause at both ends)
        step = max(100, getattr(config, 'STATUS_SCROLL_MS', 350))
        span = len(name) - room
        pause = 3
        cycle = 2 * (span + pause)
        t = int((now - self._since - full_ms) // step) % cycle
        if t < pause:
            off = 0
        elif t < pause + span:
            off = t - pause
        elif t < 2 * pause + span:
            off = span
        else:
            off = span - (t - (2 * pause + span))
        return head + ' ' + name[off:off + room]

    def tick(self):
        """Called from OnIdle: repaint when the time-driven line 1 (expand/collapse, marquee) changes."""
        try:
            text = self._line1() + '\n' + self._line2()
        except Exception:
            return
        if text != self._last_tick_text:
            self._last_tick_text = text
            self._changed()

    def _line2(self):
        if self._patch:
            now = time.monotonic() * 1000
            step = max(100, getattr(config, 'STATUS_SCROLL_MS', 350))
            return self._marquee(self._patch[2], LCD_WIDTH, self._patch[3], now, step)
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
            return code_for('browser', 'Browser'), ''
        if w == getattr(midi, 'widPlugin', -1):
            name = ''
            try:
                name = ui.getFocusedPluginName() or ''
            except Exception:
                pass
            return '%s[%d]' % (code_for('plugin', 'VST'), ch + 1), name or channels.getChannelName(ch)
        if w == midi.widChannelRack:
            return '%s[%d]' % (code_for('channel_rack', 'ChanRack'), ch + 1), channels.getChannelName(ch)
        if w == midi.widPianoRoll:
            n = patterns.patternNumber()
            return '%s[%d]' % (code_for('piano_roll', 'PianoRoll'), n), patterns.getPatternName(n)
        if w == midi.widPlaylist:
            tr = playlist_track_fn() if playlist_track_fn else 0
            return '%s[%d]' % (code_for('playlist', 'Playlist'), tr), ''
        if w == midi.widMixer:
            t = mixer.trackNumber()
            return '%s[%d]' % (code_for('mixer', 'Mixer'), t), mixer.getTrackName(t)
        return code_for('other', 'FL'), ''
    return fn
