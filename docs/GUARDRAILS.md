# Guardrails


| ID | Rule | Origin |
|----|------|--------|
| I-1 | Never ship a .py named like an FL built-in (ui, plugins, channels, midi, mixer, ...); see stub_guard.py / deploy.ps1 | shadowing breaks FL |
| I-2 | FL embedded Python: no os.makedirs/os.replace; plain open() works | observed in FL |
| I-3 | Handlers stay fast; heavy work is chunked/time-budgeted in OnIdle (watchdog flags >1.5 s gaps) | responsiveness |
| I-4 | Passthrough plugins (Analog Lab) are never intercepted by jog, arrows or auto-mapper | Analog Lab mode |
| I-5 | Console stays quiet: debug.status for state lines only; debug.log is silenced by QUIET | console noise |
| I-6 | vst_default_maps.json is user data: patches and deploys never replace it without a backup/preview | user maps |
| I-7 | Code is Pylance/pyright clean | owner preference |
| I-8 | Every new behaviour gets a config.py switch (or JSON key) and a CHANGELOG line in the same patch | scope gate |
| I-9 | Long-press actions use LONG_PRESS_MS; modal states must not trap the user (menu exit = same long press) | usability |
| I-10 | Patches are numbered `<level>-NN-slug.patch`, applied in order, never re-sent once applied | ckit workflow |
