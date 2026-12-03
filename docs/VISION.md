# Vision


**Purpose.** A focused fork of rjuang's Arturia KeyLab FL Studio script that makes an Arturia KeyLab Essential 61 mk2 usable as a plugin-aware controller: any VST gets sensible knob/fader mappings automatically, and the jog, arrows and LCD keep the player oriented without looking at the screen.

**For.** Owner first; other KeyLab Essential owners on FL Studio 2026 (Windows) via MIT release.

**Principles**
- Zero setup: a newly opened plugin is mapped fast and automatically; manual curation is optional.
- Global defaults (`vst_default_maps.json`) plus per-project overrides stored in the .flp.
- Never fight a plugin that wants the controller itself (Analog Lab passthrough).
- The LCD always shows a coherent state: where you are, and the last real activity.
- Quiet console: state lines only.

**Success (measurable)**
- New plugin mapped and bank names shown within seconds on a modest PC (UNVERIFIED on low-end hardware).
- No stalls reported by the watchdog during normal use.
- Jog patch stepping works for most plugins via the patch ladder, or reports clearly when it cannot.
