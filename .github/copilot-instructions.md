# Copilot instructions

## Repository status

This is a Windows/FL Studio MIDI controller script, not a standalone Python application. The
runtime interpreter is embedded in FL Studio; `.venv` and the API stubs are editor/development
tools only. Real MIDI and plugin behavior must be verified in FL Studio.

## Setup and validation

Create or refresh the project-local development environment from PowerShell:

```powershell
.\setup-dev.ps1
```

The interpreter is `.venv\Scripts\python.exe` (Python 3.12). Select `.venv` as the VS Code
interpreter. Do not copy `.venv`, `requirements*.txt`, or `pyrightconfig.json` into FL Studio.

Run the repository-wide syntax check:

```powershell
.venv\Scripts\python.exe -m compileall -q .
```

The equivalent syntax check used in contributing docs is:

```powershell
.venv\Scripts\python.exe -m py_compile *.py
```

There is no pytest/unittest suite. `tests_import.py` is the import smoke test:

```powershell
.venv\Scripts\python.exe tests_import.py
```

Run a narrow single-file check by compiling that file:

```powershell
.venv\Scripts\python.exe -m py_compile arturia_processor.py
```

Pyright/Pylance uses `pyrightconfig.json`; keep the code basic-type-check clean. There is no
configured standalone Pyright script. The pre-commit hook is enabled by `setup-dev.ps1` and
automatically advances `version.py\CHANGE_DATE`.

Preview deployment or deploy runtime files to FL Studio:

```powershell
.\deploy.ps1 -Preview
.\deploy.ps1
.\deploy.ps1 -Destination "D:\SomeOther\Hardware\my-script"
```

`deploy.ps1` copies root `*.py` files and `vst_maps/`, excluding development and FL built-in names.
Reload the controller from FL Studio's MIDI Settings after deployment.

## Architecture

FL Studio calls the two script entry points:

- `device_arturia_keylab_mkii.py` owns DAW-port callbacks (`OnInit`, `OnMidiMsg`, `OnIdle`,
  `OnRefresh`) and creates the controller and processor.
- `device_arturia_keylab_mkii_midi.py` owns the optional plain/second port, including pad and
  Analog Lab forwarding.

The layers are:

1. Entry callbacks call `ArturiaController` and `ArturiaMidiProcessor`.
2. `arturia.py` wires the display, paged pages, LEDs, scheduler, processor, and encoder controls.
3. `arturia_processor.py` is the central event dispatcher for MIDI controls, long presses, window
   navigation, the sticky CATEGORY menu, watchdog handling, and idle work.
4. Control modules implement hardware modes: `arturia_encoders.py`, `arturia_jog.py`,
   `arturia_navigation.py`, `arturia_macros.py`, `macro_actions.py`, `config_macros.py`,
   `arturia_playlist.py`, `arturia_metronome.py`, and `arturia_recorder.py`.
5. Mapping logic splits between `arturia_native_plugins.py` (hand-curated maps),
   `arturia_auto_mapper.py` (settled, chunked heuristic scans), and the root
   `vst_default_maps.json` (user-editable JSON overlay). Legacy `vst_maps/` content is migration
   input, not the authoritative runtime file.
6. `arturia_savedata.py` stores project data by encoding key/value data into the name of the last
   real mixer track.
7. Status, pages, display, and LEDs are represented in `arturia_status.py`,
   `arturia_pages.py`, `arturia_display.py`, and `arturia_leds.py`.

The runtime is cooperative and single-threaded. `OnMidiMsg` dispatches immediately;
`OnIdle` is the place for deferred work. Heavy auto-map scans are split into chunks across idle
ticks. Irregular idle gaps trigger a GUI-coherence watchdog that resynchronizes focused-window and
modal state.

## Repository-specific conventions

- Never add or deploy a Python file named for an FL Studio built-in module, including `ui.py`,
  `plugins.py`, `channels.py`, `mixer.py`, `midi.py`, `device.py`, `patterns.py`, `playlist.py`,
  `transport.py`, `arrangement.py`, `general.py`, `launchMapPages.py`, `screen.py`, or `utils.py`.
  These shadow FL's real modules. Use `stub_guard.py` and `deploy.ps1` as guards.
- Keep event handlers fast. Defer expensive work to the scheduler or time-budgeted `OnIdle`
  processing.
- Keep Analog Lab/native passthrough behavior separate. Plugins in `PASSTHROUGH_PLUGINS` must not
  be intercepted by jog or auto-mapping. Native/passthrough behavior takes priority over new
  feature logic.
- Long-press behavior uses `LONG_PRESS_MS` from `config.py` and must not leave modal navigation
  trapped; `_window_select_mode` is sticky menu state, while `_window_nav_mode` is timed
  contextual state.
- Every new user-visible behavior needs a `config.py` switch or JSON control and documentation,
  plus a changelog entry in the same change.
- Put a dated changelog block at the top of each edited source file, newest first.
- Do not use `os.makedirs` or `os.replace` in runtime code; the embedded FL Python environment
  has no reliable support for them. Use plain `open()` for file access as documented in
  `docs/GUARDRAILS.md`.
- Keep `debug.status` for coherent state lines and use `debug.log` for optional diagnostics;
  `QUIET` silences `debug.log` but not state output.
- Preserve the save-data mechanism: load existing project data before committing, or a write can
  overwrite unrelated keys.
- `vst_default_maps.json` is user-facing data. Deployments must preserve or preview changes to
  existing maps; never silently overwrite user mappings.
- Unless the user says otherwise, deliver every codebase change through the ckit numbered-patch
  workflow, not as a direct edit/commit. Get a name with `python ckit.py patch next <slug>` and
  create/check the patch with `python ckit.py patch make <name>`. Submit the resulting `.patch`
  file to the local patch directory configured by `CKIT_PATCHES` in `.vscode/tasks.json`. The user
  can check and apply it with the VS Code task **1. Apply patch (check, then apply)** and inspect
  pending/applied patches with **1b. Patch status**. Do not commit or push unless asked.
- Do not commit or copy private development directories or generated local state. Relevant public
  details come from `README.md`, `CONTRIBUTING.md`, `docs/ARCHITECTURE.md`,
  `docs/GUARDRAILS.md`, `docs/SCOPE.md`, `docs/AUTO_MAPPER.md`, and `docs/CONFIGURATION.md`.
