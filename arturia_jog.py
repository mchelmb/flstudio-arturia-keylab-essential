"""Jog behaviour inside a plugin window.

PATCH mode (default): the jog steps through the plugin's patches.
PARAM mode: Left/Right arrows move a cursor over the 16 mapped knobs/sliders (K1-K8, S1-S8) and the
jog edits the cursor's parameter. Stepping past either end moves to the next/previous curated page
(if the plugin has pages) and finally back to PATCH mode.

Patch stepping uses FL's own preset calls where the plugin supports them (plugins.getPresetCount()
> 1). Plugins with only an internal patch browser are detected, reported once on the console, and
the jog falls back to telling you to use the arrows. A JSON entry can force the behaviour with
"patch_nav": "fl" | "keys" | "none".
"""
import time

import channels
import midi
import plugins
import ui

import arturia_auto_mapper
import config
import debug
from arturia_status import get_instance as get_status

PATCH = 0
PARAM = 1
PROBE_DELAY_MS = 1200     # big plugins load a patch slowly; judge the step only after this
FP_MAX = 200


class PluginJog:
    def __init__(self, resolve_fn, display_fn, keys_fn=None):
        """resolve_fn(kind, index) -> parameter index or None for the CURRENT bank.
        display_fn(title, value, transient=False) shows a hint (and records it as activity).
        keys_fn(delta) -> bool: legacy Up/Down keystroke stepping (FLEX)."""
        self._resolve = resolve_fn
        self._display = display_fn
        self._keys = keys_fn
        self.mode = PATCH
        self.cursor = 0
        self._key = None
        self._nav = {}          # plugin -> 'fl' | 'none' | 'keys'  (decided/learned this session)
        self._verified = set()  # plugins where an FL preset step was seen to change parameters
        self._misses = {}
        self._probe = None
        self._last_act_ms = 0

    # ------------------------------------------------------------------ context
    def _ctx(self):
        try:
            name = ui.getFocusedPluginName()
        except Exception:
            name = None
        return channels.selectedChannel(), name

    def _sync(self, ch, name):
        key = (ch, name)
        if key != self._key:
            self._key = key
            self.reset()

    def exit_param_mode(self):
        """Back to patch stepping (jog press / timeout). Returns True if it was in PARAM mode."""
        if self.mode != PARAM:
            return False
        self.reset()
        self._display('Jog', 'PATCH', False)
        return True

    def reset(self):
        self.mode = PATCH
        self.cursor = 0
        get_status().set_tag('')

    def in_param_mode(self):
        return self.mode == PARAM

    # ------------------------------------------------------------------ slots
    @staticmethod
    def _slot_label(slot):
        return ('K%d' % (slot + 1)) if slot < 8 else ('S%d' % (slot - 7))

    def _param(self, slot):
        kind, i = ('knob', slot) if slot < 8 else ('slider', slot - 8)
        return self._resolve(kind, i)

    def _mapped(self):
        return [s for s in range(16) if self._param(s) is not None]

    def _page_state(self, ch, name):
        mapper = arturia_auto_mapper.get_instance()
        count = arturia_auto_mapper.get_page_count(name)
        return mapper, count, mapper._active_page.get(ch, 0)

    # ------------------------------------------------------------------ arrows
    def arrow(self, direction):
        """Left (-1) / Right (+1). Returns True if handled. Never raises into FL."""
        try:
            return self._arrow(direction)
        except Exception as e:
            debug.status('Jog', 'ARROW ERROR: %s' % repr(e))
            self.reset()
            return False

    def _arrow(self, direction):
        ch, name = self._ctx()
        if not name:
            return False
        self._sync(ch, name)
        self._last_act_ms = time.monotonic() * 1000
        status = get_status()
        mapped = self._mapped()
        if not mapped:
            self._display('Jog', 'No params', True)
            return True

        if self.mode == PATCH:
            self.mode = PARAM
            self.cursor = mapped[0] if direction > 0 else mapped[-1]
            status.set_tag('>')
            self._show_cursor(ch)
            return True

        nxt = [s for s in mapped if (s > self.cursor if direction > 0 else s < self.cursor)]
        if nxt:
            self.cursor = nxt[0] if direction > 0 else nxt[-1]
            self._show_cursor(ch)
            return True

        # past the end of this page: next/previous curated page, else back to patch mode
        mapper, count, page = self._page_state(ch, name)
        if count > 1 and ((direction > 0 and page < count - 1) or (direction < 0 and page > 0)):
            mapper.CyclePage(ch, name, direction)
            mapped = self._mapped()
            if mapped:
                self.cursor = mapped[0] if direction > 0 else mapped[-1]
                self._show_cursor(ch)
                return True
        self.reset()
        self._display('Jog', 'PATCH', False)
        return True

    def _show_cursor(self, ch):
        idx = self._param(self.cursor)
        if idx is None:
            return
        self._display('%s %s' % (self._slot_label(self.cursor), self._pname(ch, idx)),
                      self._pvalue(ch, idx))

    @staticmethod
    def _pname(ch, idx):
        try:
            return plugins.getParamName(idx, ch)
        except Exception:
            return '?'

    @staticmethod
    def _pvalue(ch, idx):
        try:
            s = plugins.getParamValueString(idx, ch)
            if s:
                return s
        except Exception:
            pass
        try:
            return '%d%%' % round(100 * plugins.getParamValue(idx, ch))
        except Exception:
            return ''

    # ------------------------------------------------------------------ jog turn
    def turn(self, delta):
        """Jog turned inside a plugin window. Returns True if handled. Never raises into FL."""
        try:
            return self._turn(delta)
        except Exception as e:
            debug.status('Jog', 'TURN ERROR: %s' % repr(e))
            self.reset()
            return False

    def _turn(self, delta):
        ch, name = self._ctx()
        if not name:
            return False
        self._sync(ch, name)
        if self.mode == PARAM:
            self._last_act_ms = time.monotonic() * 1000
            return self._adjust(ch, delta)
        return self._patch_step(ch, name, delta)

    def _adjust(self, ch, delta):
        idx = self._param(self.cursor)
        if idx is None:
            self.reset()
            return False
        step = float(getattr(config, 'JOG_PARAM_STEP', 0.01))
        try:
            v = plugins.getParamValue(idx, ch) + delta * step
            plugins.setParamValue(max(0.0, min(1.0, v)), idx, ch)
        except Exception as e:
            debug.status('Jog', 'PARAM EDIT FAILED: %s' % repr(e))
            return True
        self._show_cursor(ch)
        return True

    # ------------------------------------------------------------------ patches
    def _nav_mode(self, ch, name):
        mode = self._nav.get(name)
        if mode:
            return mode
        entry = arturia_auto_mapper._find_entry(arturia_auto_mapper._load_user_vst_map(), name)
        forced = entry.get('patch_nav') if isinstance(entry, dict) else None
        if forced in ('fl', 'keys', 'none'):
            mode = forced
        elif name in getattr(config, 'PATCH_NAV_KEYS_PLUGINS', ()):
            mode = 'keys'
        else:
            try:
                count = plugins.getPresetCount(ch)
            except Exception:
                count = 0
            mode = 'fl'   # always try FL's preset calls; the probe below reports whether they work
            debug.status('Jog', '%s: FL reports %d presets; patch stepping via FL preset calls' % (
                name, count or 0))
        self._nav[name] = mode
        return mode

    def _preset_name(self, ch):
        try:
            flag = getattr(midi, 'FPN_Preset', 6)
            cur = getattr(midi, 'GPN_GetCurrentPreset', -1)
            return plugins.getName(ch, -1, flag, cur) or ''
        except Exception:
            return ''

    def _fingerprint(self, ch):
        mapper = arturia_auto_mapper.get_instance()
        scanned = mapper._last_scan_params.get(ch)
        idxs = [p[0] for p in scanned[:FP_MAX]] if scanned else range(FP_MAX)
        out = []
        for i in idxs:
            try:
                out.append(round(plugins.getParamValue(i, ch), 4))
            except Exception:
                break
        return tuple(out)

    def _patch_step(self, ch, name, delta):
        mode = self._nav_mode(ch, name)
        if mode == 'keys':
            return bool(self._keys and self._keys(delta))
        if mode == 'none':
            self._display('Patch n/a', 'Use arrows', True)
            return True
        before = (self._fingerprint(ch), self._preset_name(ch)) if name not in self._verified else None
        try:
            for _ in range(abs(delta)):
                (plugins.nextPreset if delta > 0 else plugins.prevPreset)(ch)
        except Exception as e:
            debug.status('Jog', '%s: preset call failed (%s) -> patch stepping off' % (name, repr(e)))
            self._nav[name] = 'none'
            return True
        if before is not None:
            if self._probe is None or self._probe['key'] != (ch, name):
                self._probe = {'key': (ch, name), 'before': before}
            self._probe['due'] = time.monotonic() * 1000 + PROBE_DELAY_MS
        self._display('Patch ' + ('>' if delta > 0 else '<'), self._preset_name(ch)[:8])
        return True

    def idle(self, now_ms):
        try:
            self._idle(now_ms)
        except Exception as e:
            self._probe = None
            debug.status('Jog', 'IDLE ERROR: %s' % repr(e))

    def _idle(self, now_ms):
        """Confirms (or refutes) that FL's preset stepping really changed the plugin."""
        timeout = float(getattr(config, 'JOG_PARAM_TIMEOUT_S', 8)) * 1000
        if self.mode == PARAM and timeout > 0 and now_ms - self._last_act_ms > timeout:
            self.exit_param_mode()
        p = self._probe
        if not p or now_ms < p['due']:
            return
        self._probe = None
        ch, name = p['key']
        fp_before, name_before = p['before']
        changed = sum(1 for a, b in zip(fp_before, self._fingerprint(ch)) if a != b)
        renamed = bool(name_before) and self._preset_name(ch) != name_before
        if changed or renamed:
            self._verified.add(name)
            debug.status('Jog', '%s: patch stepping OK (%d params changed%s)' % (
                name, changed, ', preset name changed' if renamed else ''))
        else:
            self._misses[name] = self._misses.get(name, 0) + 1
            if self._misses[name] == 2:
                # Informational only - never switch stepping off automatically (a slow patch load
                # looks the same as 'no effect'). Force it per plugin in the JSON if needed.
                debug.status('Jog', '%s: no visible change after 2 patch steps (slow load, or the '
                             'plugin keeps its own patch list). Set "patch_nav": "none" or "keys" '
                             'in vst_default_maps.json if stepping is unwanted' % name)
