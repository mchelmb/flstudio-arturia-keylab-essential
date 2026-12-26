# CHANGELOG
# 2026-12-26  (v1.1.3-31) FLEX pack edge: if a jog click leaves the name unchanged (the list's blank and heading rows),
#             the step is repeated, up to JOG_SKIP_BLANK_ROWS times.
# 2026-12-25  (v1.1.3-28) Window caption: icon glyphs are removed first, so the ' (Master)' tag is stripped too.
# 2026-12-24  (v1.1.3-27) Patch name shows as soon as it differs from the name before the step (was compared with a read
#             taken after it, which held a new name back); [Name] line reports how long it took.
# 2026-12-23  (v1.1.3-23) Patch name: read from the best source (JOG_NAME_SOURCE: window caption / preset / channel name) and
#             polled until it has been stable for JOG_NAME_SETTLE_MS (FLEX keeps loading after the step), so the LCD no longer
#             lags one patch behind. The full name scrolls on line 2 ('Patch > name') and the pack tag (STR) goes on line 1.
#             [Name] console lines list every candidate for tuning.
# 2026-12-23  (v1.1.3-20) The patch name on the LCD is read JOG_NAME_DELAY_MS after the step (and once more later), not
#             straight after it: FLEX (and other slow plugins) update their name after the call returns, so the LCD
#             showed the previous patch (offset -1).
"""Jog behaviour inside a plugin window.

PATCH mode (default): the jog steps through the plugin's patches.
PARAM mode: Left/Right arrows move a cursor over the 16 mapped knobs/sliders (K1-K8, S1-S8) and the
jog edits the cursor's parameter. Stepping past either end moves to the next/previous curated page
(if the plugin has pages) and finally back to PATCH mode.

Patch stepping uses FL's own preset calls where the plugin supports them (plugins.getPresetCount()
> 1). Plugins with only an internal patch browser are detected, reported once on the console, and
the jog falls back to telling you to use the arrows. A JSON entry can force the behaviour with
"patch_nav": "fl" | "param" | "keys" | "pc" | "none".

Unified patch ladder (tried in order until one is seen to change the plugin, ~2 steps each):
  fl     FL's own preset calls (VST2 programs, VST3 program lists)
  param  a program/preset/patch/bank parameter found by name (VST2/3/CLAP exposing one)
  keys   real Up/Down keystrokes to the plugin window (plugins with their own browser)
  pc     MIDI Program Change sent to the plugin (experimental; the plugin must listen to it)
The one that worked is reported on the console as a ready-to-paste "patch_nav" value.
"""
import re
import time
from typing import Any, Dict, Optional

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
LADDER = ('fl', 'param', 'keys', 'pc')
MISS_LIMIT = 2
PARAM_NAME_RE = re.compile(r'^\s*(program|prog|preset|patch|bank|sound|instrument|patch\s*select|preset\s*select)\b', re.I)
PROBE_DELAY_MS = 1200     # big plugins load a patch slowly; judge the step only after this
FP_MAX = 200
SKIP_AFTER_POLLS = 5   # unchanged name on this many polls (about 0.5 s) before a step is repeated
NAME_POLL_MS = 100        # v1.1.3-23: re-read the patch name this often after a step
NAME_BASELINE_HOLD_MS = 700   # an unchanged name is not shown before this (it is probably still the previous patch)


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
        self._name_job: Optional[Dict[str, Any]] = None   # delayed patch-name read (v1.1.3-20)
        self._last_act_ms = 0
        self._prog_param = {}   # plugin -> param index or None
        self._pc_prog = {}      # plugin -> last Program Change number sent

    # ------------------------------------------------------------------ context
    def _ctx(self):
        try:
            name = ui.getFocusedPluginName()
        except Exception:
            name = None
        if arturia_auto_mapper.is_passthrough(name):
            name = None   # Analog Lab etc.: jog/arrows keep their original behaviour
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
        if forced in LADDER or forced == 'none':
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
        if mode == 'param':
            return self._step_param(ch, name, delta)
        if mode == 'pc':
            return self._step_pc(ch, name, delta)
        if mode == 'none':
            self._display('Patch n/a', 'Use arrows', True)
            return True
        before = (self._fingerprint(ch), self._preset_name(ch)) if name not in self._verified else None
        previous = self._best_name(ch, name)   # read BEFORE the step: any different name is the new patch
        try:
            if mode == 'keys':
                if not (self._keys and self._keys(delta)):
                    return False
            else:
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
        self._show_patch_name(ch, '>' if delta > 0 else '<', name, previous)
        return True

    @staticmethod
    def pack_of(name):
        """'STR Violas Pizzicato' -> 'STR': a leading all-caps word of 2-5 letters followed by more words."""
        parts = (name or '').split()
        if len(parts) > 1 and 2 <= len(parts[0]) <= 5 and parts[0].isalpha() and parts[0].isupper():
            return parts[0]
        return ''

    def _name_candidates(self, ch, plug):
        """The patch name as seen by each source. Caption = FL window title minus a trailing ' (Master)' insert tag."""
        cap = ''
        try:
            cap = re.sub(r'[\ue000-\uf8ff]', '', ui.getFocusedFormCaption() or '').strip()   # icon glyphs
            cap = re.sub(r'\s*\([^()]*\)$', '', cap).strip()
        except Exception:
            pass
        chan = ''
        try:
            chan = (channels.getChannelName(ch) or '').strip()
        except Exception:
            pass
        return {'caption': cap, 'preset': (self._preset_name(ch) or '').strip(), 'channel': chan}

    def _best_name(self, ch, plug, cands=None):
        cands = cands or self._name_candidates(ch, plug)
        src = str(getattr(config, 'JOG_NAME_SOURCE', 'auto'))
        if src in cands:
            return cands[src]
        for key in ('caption', 'preset', 'channel'):
            v = cands[key]
            if v and v != plug:
                return v
        return ''

    def _show_patch_name(self, ch, arrow, plug='', previous=''):
        """v1.1.3-20/23: the plugin updates its preset name after the step call returns, so an immediate read shows the
        PREVIOUS patch. Show a placeholder now, then poll until the name has been stable for JOG_NAME_SETTLE_MS."""
        now = time.monotonic() * 1000
        self._display('Patch ' + arrow, '...')
        rows = int(getattr(config, 'JOG_SKIP_BLANK_ROWS', 2)) if self._nav_mode(ch, plug) == 'keys' else 0
        self._name_job = {'ch': ch, 'arrow': arrow, 'plug': plug, 't0': now,
                          'due': now + max(0, int(getattr(config, 'JOG_NAME_DELAY_MS', 150))),
                          'base': previous, 'last': None, 'stable': now, 'shown': '',
                          'skips': rows, 'same': 0}

    def _service_name_job(self, now_ms):
        job = self._name_job
        if not job or now_ms < job['due']:
            return
        job['due'] = now_ms + NAME_POLL_MS
        cands = self._name_candidates(job['ch'], job['plug'])
        name = self._best_name(job['ch'], job['plug'], cands)
        if name != job['last']:
            job['last'] = name
            job['stable'] = now_ms
            debug.log('Name', 'caption=%r preset=%r channel=%r -> %r' % (
                cands['caption'], cands['preset'], cands['channel'], name))
        if job['skips'] and job['base'] and name == job['base']:
            job['same'] += 1     # counted in polls, so a stall while FL loads a preset does not trigger a repeat
            if job['same'] >= SKIP_AFTER_POLLS and self._keys:
                job['skips'] -= 1
                job['same'] = 0
                job['t0'] = job['stable'] = now_ms
                debug.status('Name', 'unchanged - stepping again')
                self._keys(1 if job['arrow'] == '>' else -1)
                return
        else:
            job['skips'] = 0     # a new name: the step landed on a patch
        held = name == job['base'] and now_ms - job['t0'] < NAME_BASELINE_HOLD_MS
        if name and not held and name != job['shown']:
            job['shown'] = name
            debug.status('Name', '%r after %d ms' % (name, now_ms - job['t0']))
            self._display('Patch ' + job['arrow'], name[:16], True)   # flash (transient)
            get_status().set_patch(self.pack_of(name), name)          # persistent: scrolling line 2 + pack on line 1
        settle = int(getattr(config, 'JOG_NAME_SETTLE_MS', 1200))
        if now_ms - job['stable'] >= settle and not held or now_ms - job['t0'] >= settle + 3000:
            self._name_job = None

    # ---- param strategy: a program/preset parameter stepped through its discrete values
    def _find_prog_param(self, ch, name):
        if name in self._prog_param:
            return self._prog_param[name]
        found = None
        try:
            count = plugins.getParamCount(ch)
            for i in range(min(count, 512)):
                if PARAM_NAME_RE.match(plugins.getParamName(i, ch) or ''):
                    found = i
                    break
        except Exception:
            pass
        self._prog_param[name] = found
        return found

    def _step_param(self, ch, name, delta):
        idx = self._find_prog_param(ch, name)
        if idx is None:
            return self._advance(ch, name, delta, 'no program/preset parameter found')
        try:
            n = plugins.getPresetCount(ch)
        except Exception:
            n = 0
        steps = (n - 1) if n and n > 1 else 127
        cur = plugins.getParamValue(idx, ch)
        before = plugins.getParamValueString(idx, ch)
        pos = int(round(cur * steps)) + (1 if delta > 0 else -1) * abs(delta)
        pos = pos % (steps + 1)
        plugins.setParamValue(pos / float(steps), idx, ch)
        after = plugins.getParamValueString(idx, ch)
        if after == before and abs(plugins.getParamValue(idx, ch) - cur) < 1e-6:
            return self._advance(ch, name, delta, 'program parameter did not move')
        self._verified.add(name)
        self._display('Patch ' + ('>' if delta > 0 else '<'), (after or str(pos))[:8])
        return True

    # ---- pc strategy: MIDI Program Change straight to the plugin (experimental)
    def _step_pc(self, ch, name, delta):
        import device
        from types import SimpleNamespace
        prog = (self._pc_prog.get(name, 0) + (1 if delta > 0 else -1) * abs(delta)) % 128
        self._pc_prog[name] = prog
        status = 0xC0
        ev = SimpleNamespace(status=status, data1=prog, data2=0, midiId=status, midiChan=0,
                             midiChanEx=0, handled=False, timestamp=0, sysex=None,
                             inEv=prog, outEv=0, isIncrement=False, res=0, pmeFlags=0, port=0,
                             controlNum=prog, controlVal=0)
        try:
            device.forwardMIDICC(ev)
        except Exception as e:
            return self._advance(ch, name, delta, 'MIDI Program Change not accepted: %r' % e)
        self._display('Patch PC', 'Prog %d' % prog)
        self._arm_probe(ch, name)
        return True

    def _arm_probe(self, ch, name):
        if name in self._verified:
            return
        if self._probe is None or self._probe['key'] != (ch, name):
            self._probe = {'key': (ch, name), 'before': (self._fingerprint(ch), self._preset_name(ch))}
        self._probe['due'] = time.monotonic() * 1000 + PROBE_DELAY_MS

    def _advance(self, ch, name, delta, why):
        """Moves this plugin to the next strategy on the ladder (or reports there is none left)."""
        cur = self._nav.get(name, 'fl')
        pos = LADDER.index(cur) if cur in LADDER else -1
        if pos + 1 < len(LADDER):
            nxt = LADDER[pos + 1]
            self._nav[name] = nxt
            self._misses[name] = 0
            self._probe = None
            debug.status('Jog', '%s: %s (%s) -> trying "%s"' % (name, cur, why, nxt))
            return self._patch_step(ch, name, delta)
        self._nav[name] = 'none'
        debug.status('Jog', '%s: no patch method worked (%s) - use arrows' % (name, why))
        self._display('Patch n/a', 'Use arrows', True)
        return True

    def idle(self, now_ms):
        try:
            self._idle(now_ms)
        except Exception as e:
            self._probe = None
            debug.status('Jog', 'IDLE ERROR: %s' % repr(e))

    def _idle(self, now_ms):
        """Confirms (or refutes) that FL's preset stepping really changed the plugin."""
        self._service_name_job(now_ms)
        timeout = float(getattr(config, 'JOG_PARAM_TIMEOUT_S', 8)) * 1000
        if self.mode == PARAM and timeout > 0 and now_ms - self._last_act_ms > timeout:
            self.exit_param_mode()
        p = self._probe
        if not p or now_ms < p['due']:
            return
        self._probe = None
        ch, name = p['key']
        if name in getattr(config, 'PATCH_NAV_KEYS_PLUGINS', ()) and self._nav.get(name) == 'keys':
            return      # pinned: FLEX columns do not always show a visible change, never demote
        fp_before, name_before = p['before']
        changed = sum(1 for a, b in zip(fp_before, self._fingerprint(ch)) if a != b)
        renamed = bool(name_before) and self._preset_name(ch) != name_before
        if changed or renamed:
            self._verified.add(name)
            debug.status('Jog', '%s: patch stepping OK via "%s" (%d params changed%s) - to pin it: '
                         '"patch_nav": "%s"' % (name, self._nav.get(name), changed,
                                                 ', preset name changed' if renamed else '',
                                                 self._nav.get(name)))
        else:
            self._misses[name] = self._misses.get(name, 0) + 1
            if self._misses[name] >= MISS_LIMIT:
                # Nothing visibly changed after 2 steps: move down the ladder (the next jog turn uses it).
                cur = self._nav.get(name, 'fl')
                pos = LADDER.index(cur) if cur in LADDER else len(LADDER)
                if pos + 1 < len(LADDER):
                    self._nav[name] = LADDER[pos + 1]
                    self._misses[name] = 0
                    debug.status('Jog', '%s: "%s" showed no change after %d steps -> next jog turn '
                                 'tries "%s"' % (name, cur, MISS_LIMIT, LADDER[pos + 1]))
                else:
                    debug.status('Jog', '%s: no ladder method visibly changed the patch - use arrows '
                                 '(or "patch_nav": "none")' % name)
