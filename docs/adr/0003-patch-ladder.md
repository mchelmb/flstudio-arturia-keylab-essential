# ADR 0003: Unified patch ladder for the jog
**Status:** ACCEPTED
**Context:** No single API steps patches for every VST2/VST3/CLAP plugin.
**Decision:** Per plugin try `fl` (FL preset calls), `param` (program/preset parameter by name), `keys` (Up/Down keystrokes), `pc` (MIDI Program Change, experimental), advancing after two steps with no visible change; `patch_nav` pins one.
**Consequences:** Slow-loading plugins may advance too early (pin `fl`); the result is reported on the console as a ready-to-paste value; ladder state is per session.
