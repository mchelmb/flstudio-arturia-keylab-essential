""" Heuristic, context-aware VST parameter auto-mapper.

Two-stage pipeline over a plugin's exposed parameters (plugins.getParamCount/getParamName/
getParamValue - no structural/dependency metadata exists in FL's scripting API, so everything
below is inferred from parameter NAMES and VALUES only, never audio analysis, ML, or parameter
perturbation):

  Stage A (gate):  drop structural/MIDI-CC/aftertouch-looking parameters outright; find
                   on/off-ish "switch" parameters by name pattern and deprioritize (or, for the
                   two cases the spec calls out explicitly - zero effect mix, filter bypass on -
                   hard-exclude) other parameters that share its name prefix.
  Stage B (rank):  score every surviving candidate against a fixed 3-tier keyword hierarchy
                   (synthesis-performance relevance, highest to lowest), original parameter index
                   as a stable tiebreak.

A settle timer (config.AUTO_MAP_SETTLE_TIME, default 2.5s) debounces rapid preset browsing: a
channel/plugin change starts a pending timer; a further change before it elapses restarts the
timer from scratch; only once stable does the gate+rank pipeline run and the result atomically
replace the active map for that channel. Manual/hand-curated mappings in arturia_native_plugins.py
are checked upstream of this module entirely (in arturia_encoders.py) and always win - this module
is only ever consulted as a fallback.

NOTE ON RELIABILITY: the name-pattern heuristics below (switch detection, prefix matching, tier
keywords) work well on conventionally-named plugins and will simply miss relationships on plugins
that don't follow that convention. There is no way to make this reliable in the general case -
only defensible in the common one. A missed inference degrades to "included, maybe not top
priority" rather than "silently invisible", except for the two spec-explicit hard-exclusion cases.
"""
import json
import os
import time

import channels
import config
import debug
import ui

from arturia_savedata import SaveData

MODE_FIXED_SLOTS = 'FIXED_SLOTS'
MODE_DYNAMIC_RANKED = 'DYNAMIC_RANKED'
# Strict JSON-only mode: uses ONLY what vst_default_maps.json specifies for the focused plugin,
# with no ranked/heuristic fallback filling the remaining slots. Fixed and Dynamic both already
# consult the JSON file as a priority overlay (see _resolve_json_slots below) - this third mode
# is for when you want to know, unambiguously, that every knob/slider is exactly what you wrote
# in the JSON and nothing else, e.g. while curating a new entry.
MODE_SAVED_ONLY = 'SAVED_ONLY'

# --------------------[ User-editable per-VST default maps ]-----------------------------------
# A third priority layer, between arturia_native_plugins.py (hand-curated Python, highest
# priority, checked upstream in arturia_encoders.py) and this module's own heuristic gate/rank
# fallback (lowest priority): a JSON file mapping plugin name -> knob/slider parameter NAMES
# (not indices - resolved dynamically against each scan, so it survives a plugin reordering its
# own parameter indices between versions, and stays human-readable/editable, including by an
# external tool). Entries can be partial - any slot left null/missing falls through to the normal
# gate/rank fallback for just that slot. See docs/AUTO_MAPPER.md for the schema.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
USER_VST_MAP_PATH = os.path.join(_SCRIPT_DIR, 'vst_default_maps.json')   # next to the script
LEGACY_VST_MAP_PATH = os.path.join(_SCRIPT_DIR, 'vst_maps', 'vst_default_maps.json')

# Every completed parameter scan is also dumped here as <plugin_name>.json (full name/value list,
# not just what got mapped) - a passive, zero-effort way to build up a personal library of what
# each plugin actually exposes, useful as the raw material for curating USER_VST_MAP_PATH by hand
# or with an external tool. Set config.AUTO_MAP_EXPORT_SCANS = False to disable.
SCAN_EXPORT_DIR = os.path.join(_SCRIPT_DIR, 'vst_param_scans')

# Persisted into the project via SaveData (see arturia_savedata.py - encodes small key/value data
# into the last mixer track's name, since FL doesn't limit track-name length and it saves/loads
# with the project automatically). No newer official API for this exists as of FL Studio's current
# MIDI scripting surface - this remains the standard community mechanism. Shared with whatever
# else (e.g. drum-pad pattern data) already uses SaveData in this project - always Load() before
# Commit() so a write here never clobbers unrelated keys.
_SAVEDATA_KEY = 'auto_map_mode'
_ENCODER8_VOLUME_KEY = 'encoder8_volume_override'
_MODE_TO_INT = {MODE_FIXED_SLOTS: 0, MODE_DYNAMIC_RANKED: 1, MODE_SAVED_ONLY: 2}
_INT_TO_MODE = {value: key for key, value in _MODE_TO_INT.items()}
_MODE_CYCLE = (MODE_FIXED_SLOTS, MODE_DYNAMIC_RANKED, MODE_SAVED_ONLY)

SCRIPT_VERSION = None
try:
    import general
    SCRIPT_VERSION = general.getVersion()
    if SCRIPT_VERSION >= 8:
        import plugins
except Exception:
    pass

PATCH_SETTLE_TIME = getattr(config, 'AUTO_MAP_SETTLE_TIME', 0.8)
MAX_PARAM_SCAN = 8192
MAX_PARAMETER_BANKS = 16
PARAMETERS_PER_BANK = 16

# Params scanned per idle tick during a settle-commit. Scanning (not gating/ranking, which are
# cheap pure-Python list ops on an already-small result) is the part that makes real FL API calls
# per parameter - one per plugins.getParamName/getParamValue - so it's the part that needs to be
# spread across multiple ticks rather than done in one long synchronous burst, which would block
# button responsiveness for however long a big plugin's full scan takes.
SCAN_CHUNK_SIZE = 32
# Time-budgeted scanning: each idle tick scans as many params as fit in this many seconds (never
# fewer than SCAN_CHUNK_SIZE), so a fast PC finishes in a few ticks and a slow one stays responsive.
SCAN_TIME_BUDGET = getattr(config, 'AUTO_MAP_SCAN_BUDGET', 0.012)
# Stop early after this many consecutive empty/stub names once real params were found (VSTs pad
# their list with hundreds of MIDI-CC stubs / blank slots; reading them is the slow part).
SCAN_STUB_RUN_LIMIT = 48

# Structural/internal/global-controller parameter names that are never musically relevant controls
# for a hardware knob/slider, regardless of ranking.
EXCLUDED_NAME_SUBSTRINGS = (
    'midi cc', 'aftertouch', 'internal', 'reserved', 'unused', 'debug', 'test param',
)

# Words that, as the LAST word of a parameter name, indicate an on/off/bypass/enable switch.
# Checked as whole trailing words, not substrings - 'on' as a raw substring would false-positive
# match inside names like "Resonance".
SWITCH_LAST_WORDS = frozenset({'on', 'off', 'on/off', 'enable', 'enabled', 'active', 'bypass'})

# Stage B priority tiers - lower tier number = higher priority. Checked longest-keyword-first
# within a tier is unnecessary here since these are independent categories, not overlapping
# synonyms for one slot (contrast arturia_encoders.NAMED_KNOBS/NAMED_SLIDERS, which do need that).
TIER_1_KEYWORDS = (
    'cutoff', 'resonance', 'attack', 'decay', 'sustain', 'release', 'shape', 'osc mix',
    'oscillator mix', 'fm amount', 'fm amt', 'lfo depth', 'lfo amount', 'effect mix', 'mix',
)
TIER_2_KEYWORDS = (
    'unison', 'pulse width', 'pwm', 'lfo rate', 'lfo speed', 'spread', 'fine pitch', 'fine tune',
    'detune', 'macro',
)
TIER_3_KEYWORDS = (
    'routing', 'algorithm', 'voice count', 'voices', 'polyphony',
)
TIER_UNRANKED = 4  # anything matching no tier - still a valid candidate, lowest priority

# Hardware-printed names for knobs 1-8 and sliders 1-8 (from a photo of the KeyLab layout; knob 9/
# slider 9 are hardwired elsewhere - VST volume / master - and never go through this table).
# Keywords are tried longest-first per slot so a specific phrase like "filter cutoff" is preferred
# over a generic one like "freq". Only used in AUTO_MAP_MODE == 'FIXED_SLOTS'; ignored entirely in
# 'DYNAMIC_RANKED' mode, where these knobs/sliders are filled from the ranked pool like everything
# else. Param 1-4 have no name printed on the hardware in FIXED mode, so they're filled from the
# gated/ranked pool directly (see AutoMapper._commit), not from this table.
NAMED_KNOBS = [
    frozenset({'cutoff', 'filter cutoff', 'filter freq', 'lpf', 'freq', 'frequency'}),
    frozenset({'resonance', 'filter resonance', 'reso', 'emphasis'}),
    frozenset({'lfo rate', 'lfo speed', 'rate'}),
    frozenset({'lfo amount', 'lfo amt', 'lfo depth', 'depth'}),
]
NAMED_SLIDERS = [
    frozenset({'attack', 'atk'}),   # Envelope 1 (Attack/Decay/Sustain/Release, CH1-4 labels)
    frozenset({'decay', 'dec'}),
    frozenset({'sustain', 'sus'}),
    frozenset({'release', 'rel'}),
    frozenset({'attack', 'atk'}),   # Envelope 2 (second ADSR quad, CH5-8 labels)
    frozenset({'decay', 'dec'}),
    frozenset({'sustain', 'sus'}),
    frozenset({'release', 'rel'}),
]

VOLUME_NAME_PRIORITY = (
    'master volume', 'output volume', 'main volume', 'volume', 'output level', 'level',
)


def find_volume_param(params):
    """Find the best exposed VST volume parameter for the Encoder 8 override."""
    candidates = [(idx, name) for idx, name, _value in params]
    for wanted in VOLUME_NAME_PRIORITY:
        for idx, name in candidates:
            if name.strip().lower() == wanted:
                return idx
    for wanted in VOLUME_NAME_PRIORITY:
        for idx, name in candidates:
            if wanted in name.lower():
                return idx
    return None


def _is_excluded_name(name):
    lowered = name.lower()
    return any(token in lowered for token in EXCLUDED_NAME_SUBSTRINGS)


def _rank_tier(name, tiers=None):
    """tiers: optional {'1': [...], '2': [...], '3': [...]} from the plugin type in the JSON map;
    None = the built-in generic hierarchy."""
    lowered = name.lower()
    if tiers:
        for tier in (1, 2, 3):
            if any(k in lowered for k in tiers.get(str(tier), ())):
                return tier
        return TIER_UNRANKED
    for keyword in TIER_1_KEYWORDS:
        if keyword in lowered:
            return 1
    for keyword in TIER_2_KEYWORDS:
        if keyword in lowered:
            return 2
    for keyword in TIER_3_KEYWORDS:
        if keyword in lowered:
            return 3
    return TIER_UNRANKED


def _switch_prefix(name):
    """If name's last word looks like an on/off/bypass/enable switch, returns its module-prefix
    token (everything before that word, lowercased/trimmed) for sibling matching. Returns None
    if name doesn't look like a switch. Whole-word check only - 'on' as a raw substring would
    false-positive match inside names like "Resonance"."""
    words = name.lower().strip().split()
    if not words:
        return None
    last_word = words[-1].strip('/:-')
    if last_word in SWITCH_LAST_WORDS:
        prefix = ' '.join(words[:-1]).strip()
        return prefix or None
    return None


def scan_params(channel_number):
    """Stage 0: raw scan. Returns list of (index, name, value), empty/excluded names dropped."""
    if SCRIPT_VERSION is None or SCRIPT_VERSION < 8:
        return []
    params = []
    try:
        count = min(plugins.getParamCount(channel_number), MAX_PARAM_SCAN)
        for i in range(count):
            name = plugins.getParamName(i, channel_number)
            if not name or _is_excluded_name(name):
                continue
            try:
                value = plugins.getParamValue(i, channel_number)
            except Exception:
                value = None
            params.append((i, name, value))
    except Exception:
        return []
    return params


def gate_candidates(params, log=False):
    """Stage A: contextual filtering by inferred module activity. Returns the subset of params
    that survive, each as (index, name, value, deprioritized: bool)."""
    # Find switch-like parameters and what they imply about their sibling module. The switch/mix/
    # bypass parameter's own index is tracked separately and never self-excluded - a zero-value
    # mix knob is itself the useful "reactivate this effect" control, not an internal parameter of
    # the thing it gates (per spec wording: "its internal parameters" fall out, not the switch).
    hard_excluded_prefixes = set()   # effect mix == 0, or a bypass switch reading "on"
    deprioritized_prefixes = set()   # generic enable/active/on switch reading "off"
    switch_indices = set()

    for idx, name, value in params:
        if value is None:
            continue
        lowered = name.lower()
        if 'mix' in lowered and value <= 0.02:
            # Spec-explicit hard exclusion: effect mix at zero.
            prefix = lowered.split('mix')[0].strip()
            if prefix:
                hard_excluded_prefixes.add(prefix)
                switch_indices.add(idx)
            continue
        if 'bypass' in lowered and value >= 0.5:
            # Spec-explicit hard exclusion: filter/effect bypass switched on.
            prefix = lowered.split('bypass')[0].strip()
            if prefix:
                hard_excluded_prefixes.add(prefix)
                switch_indices.add(idx)
            continue
        prefix = _switch_prefix(name)
        if prefix is not None and value <= 0.05:
            deprioritized_prefixes.add(prefix)
            switch_indices.add(idx)

    gated = []
    for idx, name, value in params:
        lowered = name.lower()
        if idx not in switch_indices and any(
                lowered.startswith(p) for p in hard_excluded_prefixes if p):
            if log:
                debug.log('AutoMapper', 'excluded (inactive module): %s' % name)
            continue
        deprioritized = (idx not in switch_indices and
                         any(lowered.startswith(p) for p in deprioritized_prefixes if p))
        gated.append((idx, name, value, deprioritized))
    return gated


def rank_candidates(gated, tiers=None):
    """Stage B: sort gated candidates by (tier asc, deprioritized last, original index asc)."""
    scored = [(idx, name, value, deprioritized, _rank_tier(name, tiers))
              for idx, name, value, deprioritized in gated]
    scored.sort(key=lambda c: (1 if c[3] else 0, c[4], c[0]))
    return scored


def _sanitize_filename(name):
    """Makes a plugin name safe to use as a filename - keeps it human-readable rather than
    hashing it, since these files are meant to be opened and read by a person (or their own
    tooling)."""
    safe = ''.join(c if (c.isalnum() or c in ' ._-') else '_' for c in name)
    return safe.strip() or 'unnamed'


# ------------------------[ plugin TYPES: the one global heuristic file ]----------------------------
# vst_default_maps.json's "_types" section describes what each kind of plugin favours (samplers:
# volume + amp envelope; subtractive: cutoff/resonance/envelopes; FM: algorithm/feedback/operator
# levels...). Per type: "detect" (parameter-name hints used to classify an unknown plugin),
# "knob"/"slider" (8 slots, each a list of name keywords tried in order) and "tiers" (ranking
# keywords for the remaining banks). A plugin entry may force its type with "type": "sampler".
# No "_types" in the file = the built-in generic hierarchy above, exactly as before.
def _resolve_type(user_map, entry, params):
    """Returns (type_name, type_def) or (None, None)."""
    types = user_map.get('_types') if isinstance(user_map, dict) else None
    if not isinstance(types, dict) or not types:
        return None, None
    want = (entry.get('type') or entry.get('architecture')) if isinstance(entry, dict) else None
    if isinstance(types.get(want), dict):
        return want, types[want]
    names = [n.lower() for _i, n, _v in params]
    best, best_hits = (None, None), 0
    for tname, tdef in types.items():
        if not isinstance(tdef, dict):
            continue
        hits = sum(1 for k in (tdef.get('detect') or []) if any(k in n for n in names))
        if hits >= tdef.get('min_hits', 2) and hits > best_hits:
            best, best_hits = (tname, tdef), hits
    return best


def _type_slots(type_def):
    """8 knob + 8 slider keyword slots from a type, else the built-in fixed-label tables."""
    def build(key, fallback):
        raw = type_def.get(key) if type_def else None
        if isinstance(raw, list) and len(raw) == 8:
            return [frozenset(str(k).lower() for k in (slot or [])) for slot in raw]
        return fallback
    return build('knob', NAMED_KNOBS), build('slider', NAMED_SLIDERS)


def _spec_for(idx, params):
    """JSON spec for a scanned parameter: its name, plus '#N' when the name repeats."""
    names = [(i, n) for i, n, _v in params]
    name = next((n for i, n in names if i == idx), None)
    if name is None:
        return None
    same = [i for i, n in names if n.lower() == name.lower()]
    return name if len(same) < 2 else '%s#%d' % (name, same.index(idx) + 1)


def _fnv(text):
    h = 2166136261
    for c in text:
        h = ((h ^ ord(c)) * 16777619) & 0xFFFFFFFF
    return h


def _append_user_map_entry(plugin_name, entry):
    """Adds a NEW plugin entry to the global JSON by inserting text before the final brace, so
    existing hand formatting is untouched. Validates the result before writing, keeps a .bak of
    the previous file. FL's Python has no os.replace, so this is a plain write. Returns True if
    written."""
    try:
        with open(USER_VST_MAP_PATH, 'r', encoding='utf-8') as f:
            raw = f.read()
        doc = json.loads(raw)
        if not isinstance(doc, dict) or plugin_name in doc:
            return False
        block = json.dumps({plugin_name: entry}, indent=2, ensure_ascii=False)[1:-1].strip('\n')
        head = raw[:raw.rstrip().rfind('}')].rstrip()
        new = head + ('' if head.endswith('{') else ',') + '\n\n' + block + '\n}\n'
        json.loads(new)
        with open(USER_VST_MAP_PATH + '.bak', 'w', encoding='utf-8') as f:
            f.write(raw)
        with open(USER_VST_MAP_PATH, 'w', encoding='utf-8') as f:
            f.write(new)
        debug.status('AutoMapper', 'JSON SAVED: added %s -> %s' % (plugin_name, USER_VST_MAP_PATH))
        return True
    except Exception as e:
        debug.status('AutoMapper', 'JSON SAVE FAILED (add %s): %s' % (plugin_name, repr(e)))
        return False


def _ensure_dir(path):
    """True if path is an existing folder, creating it if possible. Never raises - FL's embedded
    Python can fail mkdir with an error that is not a normal OSError."""
    if os.path.isdir(path):
        return True
    try:
        os.makedirs(path)
    except Exception:
        pass
    return os.path.isdir(path)


def export_scan(plugin_name, params):
    """Dumps a completed scan's full name/value list to SCAN_EXPORT_DIR/<plugin_name>.json.
    Best-effort - a failure here (e.g. no write permission) never blocks the actual mapping."""
    if not getattr(config, 'AUTO_MAP_EXPORT_SCANS', True):
        return
    try:
        from arturia_menu import latency_gate
        if not latency_gate.allow_disk_io():
            return
    except ImportError:
        pass
    try:
        # FL's embedded Python cannot reliably create folders (os.makedirs raises "mkdir returned
        # NULL without setting an exception" on some installs), and the old unconditional
        # makedirs call meant EVERY export failed silently. So: use vst_param_scans/ if it exists
        # or can be created, otherwise fall back to the script folder, which always exists.
        if _ensure_dir(SCAN_EXPORT_DIR):
            path = os.path.join(SCAN_EXPORT_DIR, _sanitize_filename(plugin_name) + '.json')
        else:
            path = os.path.join(_SCRIPT_DIR, 'scan_' + _sanitize_filename(plugin_name) + '.json')
        payload = {
            'plugin_name': plugin_name,
            'api_version': SCRIPT_VERSION,
            'params': [{'index': idx, 'name': name, 'value': value}
                       for idx, name, value in params],
        }
        with open(path, 'w') as f:
            json.dump(payload, f, indent=2)
        if getattr(config, 'AUTO_MAP_DEBUG', False):
            debug.log('AutoMapper', 'Exported %d params for %s -> %s' % (
                len(params), plugin_name, path))
    except Exception as e:
        debug.status('AutoMapper', 'SCAN EXPORT FAILED (%s): %s' % (plugin_name, repr(e)))


_user_vst_map_cache = None


_legacy_migrated = [False]


def _migrate_legacy_map():
    """Once per session: if an old vst_maps/vst_default_maps.json exists, bring it across - copy
    it if the new file is missing, otherwise add any plugin entries the new file lacks. Never
    overwrites anything already in the new file; the old copy is left in place, unused."""
    if _legacy_migrated[0]:
        return
    _legacy_migrated[0] = True
    try:
        if not os.path.isfile(LEGACY_VST_MAP_PATH):
            return
        with open(LEGACY_VST_MAP_PATH, 'r', encoding='utf-8') as f:
            legacy_raw = f.read()
        legacy = json.loads(legacy_raw)
        if not os.path.isfile(USER_VST_MAP_PATH):
            with open(USER_VST_MAP_PATH, 'w', encoding='utf-8') as f:
                f.write(legacy_raw)
            return
        with open(USER_VST_MAP_PATH, 'r', encoding='utf-8') as f:
            current = json.load(f)
        for key, value in legacy.items():
            if isinstance(value, dict) and not str(key).startswith('_') and key not in current:
                _append_user_map_entry(key, value)
    except Exception as e:
        debug.status('AutoMapper', 'JSON MIGRATION FAILED (vst_maps/ -> script folder): %s' % repr(e))


def is_passthrough(plugin_name):
    """True for plugins listed in config.PASSTHROUGH_PLUGINS (e.g. Analog Lab): never mapped,
    scanned, healed or hijacked by the jog - their MIDI CC forwarding must keep working."""
    lowered = (plugin_name or '').lower()
    return any(tok in lowered for tok in getattr(config, 'PASSTHROUGH_PLUGINS', ()))


_MAP_CACHE: list = [None, None]   # [mtime, parsed map]; reparsed only when the file changes


def _load_user_vst_map():
    """Re-reads USER_VST_MAP_PATH fresh on every call (cheap for a small JSON file, and means
    edits made externally - by hand or by your own tooling - take effect on the very next patch
    commit, no script reload needed). Returns {} on any error (missing file, malformed JSON) -
    never raises, so a syntax mistake in the file degrades to "no user maps" rather than breaking
    the whole auto-mapper."""
    _migrate_legacy_map()
    try:
        mt = os.path.getmtime(USER_VST_MAP_PATH)
        if _MAP_CACHE[0] == mt and _MAP_CACHE[1] is not None:
            return _MAP_CACHE[1]
        with open(USER_VST_MAP_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        _MAP_CACHE[0], _MAP_CACHE[1] = mt, data
        return data
    except FileNotFoundError:
        return {}
    except Exception as e:
        debug.status('AutoMapper', 'JSON UNREADABLE (map ignored): %s' % repr(e))
        return {}


def _norm(text):
    """Lowercase letters/digits only, so 'Filter 1 Cutoff', 'filter1cutoff' and "Nils' K1v" /
    'Nils’ K1v' compare equal."""
    return ''.join(c for c in str(text).lower() if c.isalnum())


def _find_entry(user_map, plugin_name):
    """Looks up a plugin's entry in the user VST map: exact key first, then ignoring case and
    punctuation (FL can report 'Poizone' where the file says 'PoiZone'). Keys starting with '_'
    (comments, templates) are never matched fuzzily."""
    if not plugin_name or not isinstance(user_map, dict):
        return None
    entry = user_map.get(plugin_name)
    if isinstance(entry, dict):
        return entry
    wanted = _norm(plugin_name)
    if not wanted:
        return None
    for key, value in user_map.items():
        if isinstance(value, dict) and not str(key).startswith('_') and _norm(key) == wanted:
            return value
    return None


# FL's host API cuts some plugins' parameter names short (VK-1 reports 'Resonanc' for 'Resonance').
# A wanted name may therefore match a scanned name that is a PREFIX of it - but only a small cut,
# so 'Filter Cutoff' can never silently land on a parameter that is merely called 'Filter'.
_TRUNC_MIN_LEN = 5
_TRUNC_MAX_CUT = 4


class _NameIndex:
    """A scan indexed for the JSON resolver. Parameter names are NOT unique in many plugins (a
    4-source synth reports 'Wave' four times), so each name maps to ALL of its indices, in scan
    order."""

    def __init__(self, params):
        self.indices = set()
        self._by_lower = {}
        self._by_norm = {}
        for idx, name, _value in params:
            self.indices.add(idx)
            self._by_lower.setdefault(name.strip().lower(), []).append(idx)
            n = _norm(name)
            if n:
                self._by_norm.setdefault(n, []).append(idx)

    def lookup(self, wanted, truncation=True):
        """Returns (indices, how) for a bare name, or ([], None) if absent. how is 'exact',
        'normalized' or 'truncated'."""
        hit = self._by_lower.get(str(wanted).strip().lower())
        if hit:
            return hit, 'exact'
        n = _norm(wanted)
        hit = self._by_norm.get(n)
        if hit:
            return hit, 'normalized'
        if truncation and n:
            best = None
            for scanned, idxs in self._by_norm.items():
                cut = len(n) - len(scanned)
                if (len(scanned) >= _TRUNC_MIN_LEN and 0 < cut <= _TRUNC_MAX_CUT
                        and n.startswith(scanned)
                        and (best is None or len(scanned) > len(best[0]))):
                    best = (scanned, idxs)
            if best:
                return best[1], 'truncated'
        return [], None


def _slot_list(page, label):
    """The knob/slider spec list of an entry or page, accepting older spellings."""
    return (page.get(label) or page.get(label + 's') or page.get('priority_' + label + 's') or [])


def _resolve_spec(spec, index, claimed):
    """Resolves one knob/slider entry from the JSON map to a parameter index. Returns
    (param_index or None, how). Accepted forms:
      "Cutoff"    a name. If several parameters share it, the first one NOT already claimed by an
                  earlier slot is used, so listing "Wave" four times maps four different sources.
      "Wave#2"    the 2nd parameter called "Wave" (1-based) - exact and order-independent.
      39 or "@39" a raw parameter index (exact, but breaks if a plugin update reorders them)."""
    if isinstance(spec, bool):
        return None, None
    if isinstance(spec, int):
        return (spec, 'index') if spec in index.indices else (None, None)
    text = str(spec).strip()
    if text.startswith('@') and text[1:].isdigit():
        n = int(text[1:])
        return (n, 'index') if n in index.indices else (None, None)

    # 1. the literal text as a name (so a parameter genuinely called 'Osc #2' still works)
    cands, how = index.lookup(text, truncation=False)
    if cands:
        for c in cands:
            if c not in claimed:
                return c, how
        return cands[0], how     # every same-named parameter already claimed: legacy behaviour
    # 2. "Name#N"
    base, sep, num = text.rpartition('#')
    if sep and base.strip() and num.strip().isdigit():
        cands, how = index.lookup(base, truncation=True)
        n = int(num)
        if 1 <= n <= len(cands):
            return cands[n - 1], how
        return None, None
    # 3. a plain name that FL has truncated
    cands, how = index.lookup(text, truncation=True)
    if cands:
        for c in cands:
            if c not in claimed:
                return c, how
        return cands[0], how
    return None, None


def get_page_count(plugin_name):
    """Returns how many curated pages plugin_name has in the user VST map, or 0 if it has no
    multi-page entry (either no entry at all, or an old-style flat single-page one). Callers use
    this to decide whether Left/Right should cycle pages for the currently focused plugin."""
    entry = _find_entry(_load_user_vst_map(), plugin_name)
    pages = entry.get('pages') if entry else None
    return len(pages) if isinstance(pages, list) and pages else 0


def _resolve_json_slots(plugin_name, params, page_index=0):
    """Looks up plugin_name in the user VST map and resolves each named slot to its current
    parameter index against this scan's actual results (see _resolve_spec for the accepted forms:
    names, "Name#2" occurrences, FL-truncated names, raw indices). Returns
    (knob_prefill, slider_prefill, claimed) - two 8-entry lists (None where unresolved/unspecified)
    and the set of indices they claim, so the normal gate/rank fallback never double-assigns
    something the user's map already claimed.

    Supports two formats: a flat single-page entry ({"knob": [...], "slider": [...]}), or a
    multi-page one ({"pages": [{"name": ..., "knob": [...], "slider": [...]}, ...]}) - page_index
    selects which page of the latter to use, clamped to a valid range."""
    entry = _find_entry(_load_user_vst_map(), plugin_name)
    knob_prefill: list = [None] * 8
    slider_prefill: list = [None] * 8
    claimed = set()
    if not entry:
        return knob_prefill, slider_prefill, claimed

    pages = entry.get('pages')
    if isinstance(pages, list) and pages:
        page_index = max(0, min(page_index, len(pages) - 1))
        entry = pages[page_index]

    index = _NameIndex(params)
    for label, prefill in (('knob', knob_prefill), ('slider', slider_prefill)):
        wanted = _slot_list(entry, label)
        for i, spec in enumerate(wanted[:8]):
            if spec is None or spec == '':
                continue
            idx, how = _resolve_spec(spec, index, claimed)
            if idx is None:
                debug.log('AutoMapper', 'User map: "%s" not found in current scan for %s' % (
                    spec, plugin_name))
                continue
            prefill[i] = idx
            claimed.add(idx)
            if how not in ('exact', 'index'):
                debug.log('AutoMapper', 'User map: "%s" matched by %s -> param %d (%s)' % (
                    spec, how, idx, plugin_name))
    return knob_prefill, slider_prefill, claimed


def _match_named_slots(discovered_names, slots, preclaimed=None):
    """Greedy best-effort match: for each hardware-printed slot, in priority order, tries its
    keywords longest-first against still-unclaimed discovered parameter names. discovered_names
    is a list of (index, name). Returns (params_out, claimed_indices)."""
    claimed = set(preclaimed or ())
    params_out = [None] * len(slots)
    for position, keywords in enumerate(slots):
        if not keywords:
            continue
        for keyword in sorted(keywords, key=len, reverse=True):
            found = None
            for idx, name in discovered_names:
                if idx in claimed:
                    continue
                if keyword in name.lower():
                    found = idx
                    break
            if found is not None:
                params_out[position] = found
                claimed.add(found)
                break
    return params_out, claimed


class AutoMapper:
    """Owns the settle timer and the committed active map, per channel."""

    def __init__(self):
        self._pending_key = None
        self._pending_since_ms = None
        self._last_key = None       # last (channel, plugin) already queued for a scan
        self._active_map = {}       # channel_number -> {'knob': [8], 'slider': [8]}
        self._bank_maps = {}        # channel_number -> 16 maps of 8 knobs and 8 sliders
        self._volume_params = {}    # channel_number -> discovered VST volume parameter index
        self._savedata = SaveData()
        self._mode = None           # lazily loaded - see _get_mode()
        self._scan = None           # in-progress chunked scan state, or None
        self._scan_count = 0
        self._scan_cache = {}       # (plugin_name, raw_count) -> params; revisits commit instantly
        self._active_page = {}      # channel_number -> current page index, multi-page maps
        self._last_scan_params = {} # channel_number -> params from its most recent full
                                     # scan, so CyclePage re-commits without a re-scan
        self._display_hint_fn = None  # optional callable(title, value) - see set_display_hint_fn
        self._overrides = {}        # (plugin key, page) -> {'knob': [8], 'slider': [8]} working copy
        self._dirty = set()         # override keys edited but not yet saved to the project
        self._current = {}          # channel_number -> (plugin_name, page_index) of last commit
        self._learn: 'dict | None' = None          # in-progress "learn a parameter" state, or None
        self._auto_added = set()    # plugins already offered to the global JSON this session
        self._healed = set()        # (plugin, page) stale-entry repairs already attempted

    def set_display_hint_fn(self, fn):
        """Wire an LCD hint callback (e.g. ArturiaInputControls._display_hint) so _commit can
        announce, on plugin load, whether a saved JSON map was found and used for it. Called
        once from arturia_encoders.py at construction time; safe to leave unset (hints are just
        skipped, nothing else depends on this)."""
        self._display_hint_fn = fn

    def _debug_enabled(self):
        return bool(getattr(config, 'AUTO_MAP_DEBUG', False))

    def _get_mode(self):
        """Loads the persisted per-project mode on first use, falling back to config.AUTO_MAP_MODE
        if nothing's been persisted yet for this project (e.g. a brand new project, or one created
        before this feature existed)."""
        if self._mode is not None:
            return self._mode
        default = getattr(config, 'AUTO_MAP_MODE', MODE_FIXED_SLOTS)
        try:
            self._savedata.Load()
            stored = self._savedata.Get(_SAVEDATA_KEY)
            self._mode = _INT_TO_MODE.get(stored[0], default) if stored else default
        except Exception:
            self._mode = default
        return self._mode

    def ToggleMode(self):
        """Cycles FIXED_SLOTS -> DYNAMIC_RANKED -> SAVED_ONLY -> FIXED_SLOTS, persists the
        choice into the project, and immediately re-commits the currently selected channel/
        plugin under the new mode rather than waiting for the settle timer - this is a
        deliberate one-off action (a long CATEGORY press), not rapid preset browsing, so instant
        feedback is the right call here. Returns the new mode string for an LCD confirmation."""
        current = self._get_mode()
        new_mode = _MODE_CYCLE[(_MODE_CYCLE.index(current) + 1) % len(_MODE_CYCLE)]
        self._mode = new_mode
        try:
            self._savedata.Load()  # merge with whatever else already uses this shared mechanism
            self._savedata.Put(_SAVEDATA_KEY, [_MODE_TO_INT[new_mode]])
            saved = self._savedata.Commit()
        except Exception:
            saved = False
        debug.status('AutoMapper', 'MODE -> %s (project save %s)' % (new_mode, 'ok' if saved else 'FAILED'))
        try:
            if not ui.getFocused(5):  # WID_PLUGIN
                if self._debug_enabled():
                    debug.log('AutoMapper', 'ToggleMode: no plugin focused, nothing to re-map yet')
            else:
                channel_number = channels.channelNumber()
                plugin_name = ui.getFocusedPluginName()
                if plugin_name and plugin_name not in config.AUTO_MAP_EXCLUDED_PLUGINS:
                    self._pending_key = None
                    self._pending_since_ms = None
                    self._start_scan((channel_number, plugin_name))
        except Exception as e:
            if self._debug_enabled():
                debug.log('AutoMapper', 'ToggleMode re-map failed: %s' % repr(e))
        return new_mode

    def IsEncoder8VolumeOverrideEnabled(self):
        try:
            self._savedata.Load()
            stored = self._savedata.Get(_ENCODER8_VOLUME_KEY)
            return bool(stored and stored[0])
        except Exception:
            return False

    def ToggleEncoder8VolumeOverride(self):
        enabled = not self.IsEncoder8VolumeOverrideEnabled()
        try:
            self._savedata.Load()
            self._savedata.Put(_ENCODER8_VOLUME_KEY, [1 if enabled else 0])
            self._savedata.Commit()
        except Exception:
            if self._debug_enabled():
                debug.log('AutoMapper', 'Failed to persist Encoder 8 volume override (non-fatal)')
        return enabled

    def NotifyChannelPlugin(self, channel_number, plugin_name, now_ms):
        """Call every idle tick with the currently selected channel + plugin name. Starts/resets
        the settle timer on a change; does nothing else (the pipeline only runs on commit)."""
        if is_passthrough(plugin_name):
            return
        key = (channel_number, plugin_name)
        if key == self._pending_key or key == self._last_key:
            return   # already queued, or already scanned: never re-scan the same plugin on every tick
        self._pending_key = key
        self._pending_since_ms = now_ms
        if self._scan is not None and (self._scan['channel_number'], self._scan['plugin_name']) != key:
            self._scan = None   # user moved on; don't finish scanning a plugin nobody is looking at
        if self._debug_enabled():
            debug.log('AutoMapper', 'Pending: %s (settling %.1fs)' % (plugin_name,
                                                                        PATCH_SETTLE_TIME))

    def IsScanning(self):
        return self._scan is not None

    def Idle(self, now_ms):
        """Call every idle tick. Advances an in-progress chunked scan if one is running (bounded
        to SCAN_CHUNK_SIZE parameters per call); otherwise, starts one once the pending key has
        been stable for PATCH_SETTLE_TIME seconds.

        Latency gate: while recording (or strict live mode) new discovery is suppressed so the
        MIDI thread stays responsive for notes and transport. An in-progress chunked scan is
        still allowed to finish (it is already bounded) but no new settle commits are started.
        """
        if self._learn is not None:
            self._advance_learn(now_ms)
        try:
            from arturia_menu import latency_gate
            if not latency_gate.allow_discovery():
                # Drop any pending settle so we don't resume a heavy scan the moment recording ends
                # unless the plugin focus actually changes again.
                if self._scan is None:
                    self._pending_key = None
                    self._pending_since_ms = None
                    self._last_key = None
                    return
                # Allow an already-running chunked scan to drain, but do not start a new one.
        except ImportError:
            pass

        if self._scan is not None:
            self._advance_scan()
            return
        if self._pending_key is None:
            return
        if now_ms - self._pending_since_ms < PATCH_SETTLE_TIME * 1000:
            return
        key = self._pending_key
        self._pending_key = None
        self._pending_since_ms = None
        self._last_key = key
        self._start_scan(key)

    def _start_scan(self, key):
        channel_number, plugin_name = key
        if SCRIPT_VERSION is None or SCRIPT_VERSION < 8:
            return
        debug_on = self._debug_enabled()
        try:
            raw_count = plugins.getParamCount(channel_number)
            count = min(raw_count, MAX_PARAM_SCAN)
            if debug_on:
                debug.log('AutoMapper', 'Starting scan: %s, channel %d, %d params (capped at %d)'
                          % (plugin_name, channel_number, raw_count, MAX_PARAM_SCAN))
        except Exception as e:
            count = 0
            if debug_on:
                debug.log('AutoMapper', 'getParamCount failed: %s' % repr(e))
        cached = self._scan_cache.get((plugin_name, raw_count)) if count else None
        if cached is not None:
            if debug_on:
                debug.log('AutoMapper', 'Scan cache hit: %s (%d params)' % (plugin_name, len(cached)))
            fresh = []
            for (i, n, v) in cached:   # names are stable per (plugin, count); values are not
                try:
                    v = plugins.getParamValue(i, channel_number)
                except Exception:
                    pass
                fresh.append((i, n, v))
            self._scan_count += 1
            debug.status('AutoMapper', 'SCAN #%d %s: %d params (cached, instant)' % (
                self._scan_count, plugin_name, len(fresh)))
            self._commit(key, fresh)
            return
        self._scan = {
            'channel_number': channel_number,
            'plugin_name': plugin_name,
            'next_index': 0,
            'count': count,
            'raw_count': raw_count if count else 0,
            'stub_run': 0,
            't0': time.time(),
            'params': [],
        }
        if count == 0:
            self._advance_scan()  # nothing to scan - finishes (and commits) immediately

    def _advance_scan(self):
        scan = self._scan
        if scan is None:
            return
        channel_number = scan['channel_number']
        t0 = time.time()
        i = scan['next_index']
        done = 0
        count = scan['count']
        while i < count:
            try:
                name = plugins.getParamName(i, channel_number)
                if name and not _is_excluded_name(name):
                    try:
                        value = plugins.getParamValue(i, channel_number)
                    except Exception:
                        value = None
                    scan['params'].append((i, name, value))
                    scan['stub_run'] = 0
                else:
                    scan['stub_run'] += 1
            except Exception:
                scan['stub_run'] += 1
            i += 1
            done += 1
            if scan['params'] and scan['stub_run'] >= SCAN_STUB_RUN_LIMIT:
                i = count   # only stubs/blank slots left
                break
            if done >= SCAN_CHUNK_SIZE and time.time() - t0 >= SCAN_TIME_BUDGET:
                break
        scan['next_index'] = i
        if i >= count:
            self._scan = None
            self._scan_count += 1
            debug.status('AutoMapper', 'SCAN #%d %s: %d usable of %d params in %.1fs' % (
                self._scan_count, scan['plugin_name'], len(scan['params']), scan['raw_count'],
                time.time() - scan['t0']))
            if scan['raw_count']:
                self._scan_cache[(scan['plugin_name'], scan['raw_count'])] = list(scan['params'])
            self._commit((channel_number, scan['plugin_name']), scan['params'])

    def _commit(self, key, params, export=True):
        channel_number, plugin_name = key
        if is_passthrough(plugin_name):
            return
        debug_on = self._debug_enabled()

        if export:   # not on page flips: the plugin hasn't changed, so skip the disk write
            export_scan(plugin_name, params)
        self._last_scan_params[channel_number] = params

        user_map = _load_user_vst_map()
        entry = _find_entry(user_map, plugin_name)
        type_name, type_def = _resolve_type(user_map, entry, params)
        gated = gate_candidates(params, log=debug_on)
        ranked = rank_candidates(gated, type_def.get('tiers') if type_def else None)

        if debug_on:
            debug.log('AutoMapper', 'PATCH STABLE: %s' % plugin_name)
            debug.log('AutoMapper', 'valid candidates: %d' % len(ranked))
            for i, c in enumerate(ranked[:16]):
                debug.log('AutoMapper', 'ranked candidates: %d: %s' % (i + 1, c[1]))

        page_index = self._active_page.get(channel_number, 0)
        knob_prefill, slider_prefill, claimed = _resolve_json_slots(
            plugin_name, params, page_index)
        # Per-project customisation (saved in the .flp) outranks the global JSON in every mode.
        claimed = self._apply_overrides(channel_number, plugin_name, page_index, params,
                                        knob_prefill, slider_prefill, claimed)

        mode = self._get_mode()
        if mode == MODE_SAVED_ONLY:
            new_map = self._build_saved_only_map(knob_prefill, slider_prefill)
        elif mode == MODE_DYNAMIC_RANKED:
            new_map = self._build_dynamic_map(ranked, knob_prefill, slider_prefill, claimed)
        else:
            discovered_names = [(idx, name) for idx, name, _value, _dep in gated]
            new_map = self._build_fixed_slots_map(discovered_names, ranked,
                                                   knob_prefill, slider_prefill, claimed,
                                                   type_def)

        if self._display_hint_fn and export:   # only when a plugin is (re)loaded, not on page flips
            try:
                if claimed:
                    self._display_hint_fn('Saved Map', plugin_name[:16])
                elif mode == MODE_SAVED_ONLY:
                    self._display_hint_fn('No Saved Map', plugin_name[:16])
            except Exception:
                pass

        # Atomic replace - the whole map is built above before this assignment, never mutated
        # in place, so a knob/slider read mid-calculation can't see a half-built map.
        self._active_map[channel_number] = new_map
        self._bank_maps[channel_number] = self._build_parameter_banks(
            ranked, new_map, knob_prefill, slider_prefill, claimed)
        self._volume_params[channel_number] = find_volume_param(params)
        debug.status('AutoMapper', 'MAP %s: mode=%s source=%s knobs=%d/8 sliders=%d/8%s' % (
            plugin_name, mode, 'json' if claimed else 'heuristic',
            sum(1 for v in new_map['knob'] if v is not None),
            sum(1 for v in new_map['slider'] if v is not None),
            ' (project override)' if (_norm(plugin_name), page_index) in self._overrides else ''))
        if entry is None:
            self._maybe_auto_add(plugin_name, type_name, params, gated, ranked, type_def)
        else:
            self._maybe_heal(plugin_name, entry, page_index, params, knob_prefill, slider_prefill,
                             claimed, gated, ranked, type_def)

        if debug_on:
            self._log_committed_map(plugin_name, new_map, dict((c[0], c[1]) for c in ranked))

    def _log_committed_map(self, plugin_name, new_map, names_by_index):
        for label, key in (('Knob', 'knob'), ('Slider', 'slider')):
            for i, param_index in enumerate(new_map[key]):
                if param_index is not None:
                    debug.log('AutoMapper', '%s %d -> %s' % (
                        label, i + 1, names_by_index.get(param_index, '?')))

    @staticmethod
    def _build_saved_only_map(knob_prefill, slider_prefill):
        """AUTO_MAP_MODE == 'SAVED_ONLY': exactly what the JSON map resolved, nothing else.
        Slots the JSON didn't cover for this plugin/page stay None (unmapped) rather than
        falling through to the ranked/heuristic pool - the point of this mode is knowing with
        certainty that every control is exactly what's written in vst_default_maps.json."""
        return {'knob': list(knob_prefill), 'slider': list(slider_prefill)}

    @staticmethod
    def _build_dynamic_map(ranked, knob_prefill, slider_prefill, claimed):
        """AUTO_MAP_MODE == 'DYNAMIC_RANKED': the user's JSON map (if any) is honored first, then
        every remaining slot filled in ranked order - no fixed hardware-label identity at all."""
        knob_params = list(knob_prefill)
        slider_params = list(slider_prefill)
        leftover = iter(c[0] for c in ranked if c[0] not in claimed)
        for i in range(8):
            if knob_params[i] is None:
                knob_params[i] = next(leftover, None)
        for i in range(8):
            if slider_params[i] is None:
                slider_params[i] = next(leftover, None)
        return {'knob': knob_params, 'slider': slider_params}

    @staticmethod
    def _build_parameter_banks(ranked, first_map, knob_prefill, slider_prefill, claimed):
        """Build sixteen banks of eight knobs and eight sliders from the ranked VST pool.

        Bank 0 retains the normal curated/heuristic map. Later banks consume the remaining
        ranked parameters in groups of sixteen, allowing the LIVE/BANK controls to expose
        substantially more of a large VST without changing the normal first-bank behavior.
        """
        banks = [first_map]
        reserved = set(claimed)
        reserved.update(param for param in first_map['knob'] if param is not None)
        reserved.update(param for param in first_map['slider'] if param is not None)
        remaining = [candidate[0] for candidate in ranked if candidate[0] not in reserved]
        for bank_index in range(1, MAX_PARAMETER_BANKS):
            start = (bank_index - 1) * PARAMETERS_PER_BANK
            values = remaining[start:start + PARAMETERS_PER_BANK]
            banks.append({
                'knob': values[:8] + [None] * (8 - len(values[:8])),
                'slider': values[8:16] + [None] * (8 - len(values[8:16])),
            })
        return banks

    @staticmethod
    def _build_fixed_slots_map(discovered_names, ranked, knob_prefill, slider_prefill, claimed,
                               type_def=None):
        """AUTO_MAP_MODE == 'FIXED_SLOTS' (default): the user's JSON map (if any) is honored
        first. Any knob/slider slot it doesn't cover falls through to the existing fixed
        hardware-label identity (Cutoff/Resonance/.../ADSR x2, via plain name matching), and
        anything still empty after that (generic Param knobs, or an ADSR slot with no match) is
        filled from the gated/ranked pool."""
        knob_slots, slider_slots = _type_slots(type_def)
        matched_knobs, name_claimed = _match_named_slots(discovered_names, knob_slots, claimed)
        matched_sliders, slider_name_claimed = _match_named_slots(
            discovered_names, slider_slots, name_claimed)

        # NAMED_KNOBS only defines slots 0-3 - matched_knobs may be shorter than 8.
        knob_params = list(knob_prefill)
        for i, v in enumerate(matched_knobs):
            if knob_params[i] is None:
                knob_params[i] = v
        slider_params = list(slider_prefill)
        for i, v in enumerate(matched_sliders):
            if slider_params[i] is None:
                slider_params[i] = v

        all_claimed = claimed | name_claimed | slider_name_claimed
        leftover = iter(c[0] for c in ranked if c[0] not in all_claimed)
        for i in range(8):
            if knob_params[i] is None:
                knob_params[i] = next(leftover, None)
        # Sliders too (e.g. a plugin with one ADSR leaves sliders 5-8 with no match): the
        # docstring always promised this, but only knobs were being filled.
        for i in range(8):
            if slider_params[i] is None:
                slider_params[i] = next(leftover, None)

        return {'knob': knob_params, 'slider': slider_params}

    # ----------------------[ per-project customisation + learn ]-------------------------------
    def _hint(self, title, value):
        if self._display_hint_fn:
            try:
                self._display_hint_fn(title, value)
            except Exception:
                pass

    def _apply_overrides(self, channel, plugin_name, page, params, knob_prefill, slider_prefill,
                         claimed):
        key = (_norm(plugin_name), page)
        self._current[channel] = (plugin_name, page)
        ov = self._overrides.get(key)
        if ov is None:
            ov = self._load_saved_override(key)
            if ov is not None:
                self._overrides[key] = ov
        if not ov:
            return claimed
        valid = set(i for i, _n, _v in params)   # a plugin update may have dropped an index
        for label, prefill in (('knob', knob_prefill), ('slider', slider_prefill)):
            for i, v in enumerate(ov[label]):
                if v is not None and v in valid:
                    prefill[i] = v
        return set(v for v in knob_prefill + slider_prefill if v is not None)

    @staticmethod
    def _save_key(key):
        return 'pm%08x_%d' % (_fnv(key[0]), key[1])

    def _load_saved_override(self, key):
        try:
            self._savedata.Load()
            flat = self._savedata.Get(self._save_key(key))
        except Exception:
            return None
        if len(flat) != 16:
            return None
        vals = [None if v < 0 else v for v in flat]
        return {'knob': vals[:8], 'slider': vals[8:]}

    def _recommit(self, channel):
        cur = self._current.get(channel)
        params = self._last_scan_params.get(channel)
        if cur and params is not None:
            self._commit((channel, cur[0]), params, export=False)

    def SetOverride(self, channel, kind, slot, param_index):
        """Live (unsaved) customisation of one knob/slider slot on the current page."""
        cur = self._current.get(channel)
        if not cur:
            return False
        key = (_norm(cur[0]), cur[1])
        ov = self._overrides.setdefault(key, {'knob': [None] * 8, 'slider': [None] * 8})
        ov[kind][slot] = param_index
        self._dirty.add(key)
        self._recommit(channel)
        debug.status('AutoMapper', 'PROJECT SAVE PENDING: %s %s %d edited (LOOP+bank 4 to save)' % (
            cur[0], kind, slot + 1))
        return True

    def SaveOverrides(self, channel):
        """Writes this plugin/page's customisation into the project (.flp). Returns slot count."""
        cur = self._current.get(channel)
        key = (_norm(cur[0]), cur[1]) if cur else None
        ov = self._overrides.get(key) if key else None
        if not ov or cur is None or key is None:
            return 0
        flat = [-1 if v is None else v for v in ov['knob'] + ov['slider']]
        try:
            self._savedata.Load()
            self._savedata.Put(self._save_key(key), flat)
            if not self._savedata.Commit():
                return 0
        except Exception as e:
            debug.status('AutoMapper', 'PROJECT SAVE FAILED (%s): %s' % (cur[0], repr(e)))
            return 0
        debug.status('AutoMapper', 'PROJECT SAVED: %s overrides stored in .flp' % cur[0])
        self._dirty.discard(key)
        return sum(1 for v in flat if v >= 0)

    def ClearOverrides(self, channel):
        cur = self._current.get(channel)
        if not cur:
            return False
        key = (_norm(cur[0]), cur[1])
        self._overrides.pop(key, None)
        self._dirty.discard(key)
        try:
            self._savedata.Load()
            self._savedata.Put(self._save_key(key), [])
            self._savedata.Commit()
        except Exception as e:
            debug.status('AutoMapper', 'PROJECT SAVE FAILED (clear %s): %s' % (cur[0], repr(e)))
        debug.status('AutoMapper', 'OVERRIDES CLEARED: %s' % cur[0])
        self._recommit(channel)
        return True

    # Learn: arm -> touch a hardware knob/slider (picks the slot) -> move the parameter in the
    # plugin window (the first parameter whose value changes is assigned to that slot).
    LEARN_TIMEOUT_MS = 30000
    LEARN_EPSILON = 0.004
    LEARN_CHUNK = 64

    def ArmLearn(self, channel, now_ms=0):
        if channel not in self._current or channel not in self._last_scan_params:
            self._hint('Learn', 'No scan yet')
            return False
        self._learn = {'stage': 'armed', 'channel': channel, 't0': None}
        debug.status('AutoMapper', 'LEARN armed')
        self._hint('Learn', 'Touch knob/fader')
        return True

    def IsLearnArmed(self):
        return self._learn is not None

    def LearnOnControl(self, kind, slot):
        """Called by the knob/slider handlers; True = the touch was consumed by learn."""
        st = self._learn
        if st is None:
            return False
        if st['stage'] == 'armed':
            st.update(stage='base', kind=kind, slot=slot, pos=0, base={}, t0=None)
            self._hint('Learn %s %d' % (kind, slot + 1), 'Move param in VST')
        return True

    def _advance_learn(self, now_ms):
        st = self._learn
        if st is None:
            return
        if st['t0'] is None:
            st['t0'] = now_ms
        if now_ms - st['t0'] > self.LEARN_TIMEOUT_MS:
            self._learn = None
            debug.status('AutoMapper', 'LEARN timed out')
            self._hint('Learn', 'Timed out')
            return
        if st['stage'] == 'armed':
            return
        channel = st['channel']
        order = [i for i, _n, _v in self._last_scan_params.get(channel, [])]
        end = min(st['pos'] + self.LEARN_CHUNK, len(order))
        for idx in order[st['pos']:end]:
            try:
                v = plugins.getParamValue(idx, channel)
            except Exception:
                continue
            if st['stage'] == 'base':
                st['base'][idx] = v
            elif idx in st['base'] and abs(v - st['base'][idx]) > self.LEARN_EPSILON:
                self._learn = None
                self.SetOverride(channel, st['kind'], st['slot'], idx)
                name = dict((i, n) for i, n, _x in self._last_scan_params[channel]).get(idx, '?')
                debug.status('AutoMapper', 'LEARNED %s %d -> %s' % (st['kind'], st['slot'] + 1, name))
                self._hint('Learned %s %d' % (st['kind'], st['slot'] + 1), name[:16])
                return
        st['pos'] = end
        if st['pos'] >= len(order):
            st['pos'] = 0
            st['stage'] = 'watch'

    def _maybe_heal(self, plugin_name, entry, page_index, params, knob_prefill, slider_prefill,
                    claimed, gated, ranked, type_def):
        """An existing entry whose names no longer match what the plugin reports (written for a
        different version, or with generic names) gets its UNRESOLVED slots replaced with the
        heuristic's picks, using the plugin's real names. Resolved slots are never touched, an
        entry with "locked": true is never touched, and each fix is stamped "healed": date."""
        if not getattr(config, 'AUTO_MAP_HEAL_STALE_ENTRIES', True):
            return
        key = (_norm(plugin_name), page_index)
        if key in self._healed or entry.get('locked'):
            return
        self._healed.add(key)
        page = entry
        pages = entry.get('pages')
        if isinstance(pages, list) and pages:
            page = pages[max(0, min(page_index, len(pages) - 1))]
        stale = []
        for kind, prefill in (('knob', knob_prefill), ('slider', slider_prefill)):
            for i, spec in enumerate(_slot_list(page, kind)[:8]):
                if spec not in (None, '') and prefill[i] is None:
                    stale.append((kind, i))
        if not stale:
            return
        try:
            from arturia_menu import latency_gate
            if not latency_gate.allow_disk_io():
                self._healed.discard(key)
                return
        except ImportError:
            pass
        discovered = [(idx, name) for idx, name, _v, _d in gated]
        heur = self._build_fixed_slots_map(discovered, ranked, list(knob_prefill),
                                           list(slider_prefill), set(claimed), type_def)
        fixes = []
        for kind, i in stale:
            idx = heur[kind][i]
            spec = _spec_for(idx, params) if idx is not None else None
            if spec:
                fixes.append((kind, i, spec))
        if not fixes:
            return
        try:
            with open(USER_VST_MAP_PATH, 'r', encoding='utf-8') as f:
                raw = f.read()
            doc = json.loads(raw)
            real_key = next((k for k in doc if k == plugin_name), None) or next(
                (k for k, v in doc.items() if isinstance(v, dict) and not str(k).startswith('_')
                 and _norm(k) == _norm(plugin_name)), None)
            tgt = doc[real_key]
            if isinstance(tgt.get('pages'), list) and tgt['pages']:
                tgt = tgt['pages'][max(0, min(page_index, len(tgt['pages']) - 1))]
            for kind, i, spec in fixes:
                field = next((k for k in (kind, kind + 's', 'priority_' + kind + 's') if tgt.get(k)),
                             kind)
                row = list(tgt.get(field) or [])
                row += [None] * (8 - len(row))
                row[i] = spec
                tgt[field] = row
            tgt['healed'] = time.strftime('%Y-%m-%d')
            with open(USER_VST_MAP_PATH + '.bak', 'w', encoding='utf-8') as f:
                f.write(raw)
            with open(USER_VST_MAP_PATH, 'w', encoding='utf-8') as f:
                f.write(json.dumps(doc, indent=2, ensure_ascii=False) + '\n')
            self._hint('Map updated', '%s: %d slots' % (plugin_name[:10], len(fixes)))
            debug.status('AutoMapper', 'JSON SAVED: healed %s (%d stale slots) -> %s' % (
                plugin_name, len(fixes), USER_VST_MAP_PATH))
        except Exception as e:
            debug.status('AutoMapper', 'JSON SAVE FAILED (heal %s): %s' % (plugin_name, repr(e)))

    # -----------------------[ new plugins -> the global JSON ]---------------------------------
    def _maybe_auto_add(self, plugin_name, type_name, params, gated, ranked, type_def):
        """A plugin with no entry in the global JSON gets one written from its heuristic top-16
        (marked "auto": true so you can curate it later), so the next load is deterministic."""
        if not getattr(config, 'AUTO_MAP_ADD_NEW_VSTS', True) or plugin_name in self._auto_added:
            return
        self._auto_added.add(plugin_name)
        try:
            from arturia_menu import latency_gate
            if not latency_gate.allow_disk_io():
                self._auto_added.discard(plugin_name)
                return
        except ImportError:
            pass
        discovered = [(idx, name) for idx, name, _v, _d in gated]
        m = self._build_fixed_slots_map(discovered, ranked, [None] * 8, [None] * 8, set(), type_def)
        specs = lambda row: [None if i is None else _spec_for(i, params) for i in row]
        if not any(i is not None for i in m['knob'] + m['slider']):
            return
        entry = {'auto': True, 'type': type_name or 'generic',
                 'pages': [{'name': 'Auto', 'knob': specs(m['knob']), 'slider': specs(m['slider'])}]}
        if _append_user_map_entry(plugin_name, entry):
            self._hint('New VST saved', plugin_name[:16])

    def GetKnobParam(self, channel_number, index, bank_index=0):
        banks = self._bank_maps.get(channel_number)
        # Only bank 0 has a safe legacy fallback. A requested later bank must remain unmapped
        # until the scan has committed its bank table; falling back to the first bank would make
        # Part/Next/Prev appear to work while still changing the old parameter.
        if banks:
            m = banks[bank_index % MAX_PARAMETER_BANKS]
        elif bank_index == 0:
            m = self._active_map.get(channel_number)
        else:
            m = None
        return m['knob'][index] if m else None

    def GetPageCount(self, plugin_name):
        return get_page_count(plugin_name)

    def GetPageName(self, channel_number, plugin_name):
        """Returns the current page's display name, or None if this plugin has no multi-page
        map."""
        entry = _find_entry(_load_user_vst_map(), plugin_name)
        pages = entry.get('pages') if entry else None
        if not (isinstance(pages, list) and pages):
            return None
        idx = self._active_page.get(channel_number, 0) % len(pages)
        return pages[idx].get('name', 'Page %d' % (idx + 1))

    def CyclePage(self, channel_number, plugin_name, delta):
        """Cycles the curated multi-page map's active page for this channel and immediately
        re-commits using the cached scan (no full re-scan needed - the plugin hasn't changed,
        only which curated names we resolve against). Returns False if this plugin has no
        multi-page map, so callers fall through to their own default Left/Right behavior."""
        count = get_page_count(plugin_name)
        if count == 0:
            return False
        self._active_page[channel_number] = (
            self._active_page.get(channel_number, 0) + delta) % count
        params = self._last_scan_params.get(channel_number)
        if params is not None:
            self._commit((channel_number, plugin_name), params, export=False)
        else:
            self._start_scan((channel_number, plugin_name))
        return True

    def GetVolumeParam(self, channel_number):
        return self._volume_params.get(channel_number)

    def GetSliderParam(self, channel_number, index, bank_index=0):
        banks = self._bank_maps.get(channel_number)
        if banks:
            m = banks[bank_index % MAX_PARAMETER_BANKS]
        elif bank_index == 0:
            m = self._active_map.get(channel_number)
        else:
            m = None
        return m['slider'][index] if m else None


_instance = AutoMapper()


def get_instance():
    return _instance
