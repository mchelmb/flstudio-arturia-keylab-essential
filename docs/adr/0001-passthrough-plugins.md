# ADR 0001: Passthrough plugins bypass jog and auto-mapper
**Status:** ACCEPTED
**Context:** Analog Lab drives the KeyLab itself in its own mode; script interception (jog, arrows, native knob handling) made it dead.
**Decision:** `config.PASSTHROUGH_PLUGINS = ('analog lab',)`; auto-mapper, jog and encoders return early for these plugins and MIDI is forwarded via `device.forwardMIDICC`.
**Consequences:** No LCD status/mapping for those plugins; extending the list is a config change.
