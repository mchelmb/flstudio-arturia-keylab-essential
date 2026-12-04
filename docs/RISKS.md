# Risks


| ID | Risk | L | I | Mitigation |
|----|------|---|---|------------|
| R-1 | Idle work blocks FL's main thread (low-end PCs) | M | H | Time-budgeted chunked scan, scan cache, watchdog, latency gate while recording |
| R-2 | Alt-tab/idle freeze of the script (cause unknown, not reproduced since) | L | H | Watchdog resync, `[Perf]`/`[WindowNav]` diagnostics; capture console on recurrence |
| R-3 | Patch ladder misjudges slow-loading plugins and moves off `fl` | M | L | Per-plugin `patch_nav` pin in the JSON |
| R-4 | `pc` method may not be accepted by FL's API | M | L | Last on the ladder; falls back to "Use arrows" |
| R-5 | Deploy overwrites the user's maps | M | H | Back up the Hardware folder before `deploy.ps1`; maps live in git |
| R-6 | A stub module named like an FL built-in shadows FL's real one | L | H | stub_guard.py, deploy.ps1 exclusion list |
| R-8 | FLEX does not switch columns on plain Left/Right | M | L | `FLEX_COLUMN_KEYS` is configurable; `FLEX_COLUMN_PLUGINS = ()` restores the cursor |
| R-7 | Hardware limits (Encoder 9, DAW/User mode split) | H | M | Documented non-goal |
