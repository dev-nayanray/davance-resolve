# Resolve Controller — Editing Workstation Service

This package runs on the editing workstation next to DaVinci Resolve Studio
(version 20 or later). It is not part of Docker Compose. It polls the backend
over HTTPS with a service token and does not open an inbound port.

**Status:** tested only against the stand-in described at the end of this
page. Nothing here has run on a real Resolve yet. Until the probe passes on the
workstation, Resolve integration is **NOT VERIFIED**.

## Reliability model

- Commands are stored in the backend `controller_commands` outbox with an
  idempotency key, atomic claim token, lease, attempt count, and exact result
  correlation. `events` remains an append-only audit log.
- The controller runs one command at a time and re-posts the exact result if
  acknowledgement fails; posting a result twice is harmless.
- Commands that change something are never blindly retried after a
  disconnect. Their outcome may be unknown, so the backend marks them for
  review instead.
- Commands that change the project fail closed unless the open project (and,
  for timeline and render commands, the timeline) is the expected one.
- Critical commands need a verified non-empty `.drp` backup before they run
  and a successful project save afterwards.
- Commands that add things (markers, titles, audio, timelines) check first
  whether the thing is already there, so a repeated command does not add it
  twice.
- There is no delete or publish command. Render output is never overwritten.

## 1. Install Python dependencies

Use Python 3.10–3.12 unless the installed Resolve scripting documentation
states otherwise. `ffmpeg` must be on PATH for the audio clean-up and proxy
commands.

```bash
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 2. Configure Resolve scripting

Resolve does not put itself on `PYTHONPATH` by default. Set
`RESOLVE_SCRIPT_API`, `RESOLVE_SCRIPT_LIB`, and `PYTHONPATH` for the
workstation operating system. macOS example:

```bash
export RESOLVE_SCRIPT_API="/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
export RESOLVE_SCRIPT_LIB="/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
export PYTHONPATH="$PYTHONPATH:$RESOLVE_SCRIPT_API/Modules/"
```

External scripting needs Resolve Studio, and Resolve must be running. In
Resolve, set Preferences > System > General > External scripting using to
*Local*.

## 3. Run the workstation probe

The probe needs one short clip (5 s or longer; it is only read). Everything
else it makes itself: a throwaway project named `DavanceProbe_<time>`, an
OTIO timeline, an identity LUT and a test tone.

```bash
python -m probe.verify_api --test-clip /path/to/short-clip.mov --fps 24
```

It runs the controller's own command handlers, not separate test code:

- **Required checks (14):** Python version, Resolve import, connection,
  version, Studio edition, throwaway project, project settings, media import,
  OTIO timeline import, marker, project save, `.drp` backup, render queue
  (a real render, checked with ffprobe), render cancel.
- **Optional features (4):** CDL, LUT, Fusion title, audio placement. Each is
  run twice to prove that a repeat does not add a second copy. A feature that
  fails does not fail the probe; the controller then refuses it and the
  backend lists it as a manual step (see `docs/RESOLVE_MANUAL_STEPS.md`).

Afterwards it reopens the project that was open before. It does not delete
the throwaway project or its files.

Files written to `--work-dir` (default `davance_probe/`):

- `RESOLVE_ACCEPTANCE_REPORT.json` — the full report, always written.
- `RESOLVE_CAPABILITY_MATRIX.md` — the same as a readable table.
- `RESOLVE_API_VERIFIED.json` (path set by `--output`) — written **only** when
  every required check passes. The controller will not run without it.

Exit code 0 means PASS, 2 means FAIL. The report contains no machine name.

**Run the probe again after every Resolve update.** The controller compares
the running Resolve version with the probed one and refuses to work when they
differ. Versions before 20 are refused.

## 4. Configure and run the controller

Copy `.env.example` to `.env`, edit it, then run:

```bash
python -m controller.main
```

The controller loads `.env` as a fallback; shell environment variables take
precedence. Settings:

```text
BACKEND_URL=https://your-backend.example.com
CONTROLLER_SERVICE_TOKEN=<same token as backend>
CONTROLLER_ID=editing-workstation-1
POLL_INTERVAL_SECONDS=2
HEARTBEAT_INTERVAL_SECONDS=30
PROJECT_ROOT=/path/to/projects
RESOLVE_API_VERIFIED_PATH=./RESOLVE_API_VERIFIED.json
ARCHIVE_FOLDER=/path/to/projects/14_Archive
PATH_MAP=/app/projects => /Volumes/Studio/projects
```

`PATH_MAP` is needed when the backend sees the project folders under a
different path than this workstation (for example the backend in Docker and
the projects on a shared disk). Pairs are `server folder => workstation folder`,
separated by `;`. With a PATH_MAP set, a path outside every mapped folder is
refused (`path-not-shared`) rather than guessed. Leave it empty when the
backend and Resolve see the same paths.

The controller sends a heartbeat (`POST /controller/heartbeat`) with its
status: whether the probe report is valid, the probed and running versions,
which features passed, and why it is not connected if it is not. The Resolve
page in the dashboard shows this. If Resolve is not running when the
controller starts, the controller keeps running and reconnects before the next
command.

Use HTTPS outside local development. Never commit `.env` or the service
token.

## Testing without Resolve: the stand-in

`fake_resolve.py` and `standin/DaVinciResolveScript.py` are a strict stand-in
for the parts of the Resolve scripting API the controller uses. It is for
tests and demos only. It calls itself *"DaVinci Resolve Studio STAND-IN (not
real Resolve)"*, and the dashboard flags any controller that reports it, so a
stand-in run can never count as verified.

```bash
export PYTHONPATH="$PWD/standin:$PWD"
python -m probe.verify_api --test-clip clip.mp4 --work-dir standin_probe
```

What it does: projects, media pool, OTIO import, markers, `.drp` export, and
real renders with ffmpeg (track V1 plus the top enabled audio track).
What it does **not** do: it stores grades, LUTs and titles but does not burn
them into the rendered pixels. It cannot show whether Resolve accepts the
same calls.

Environment variables for tests: `FAKE_RESOLVE_VERSION` (default `20.2.3.6`)
pretends to be another version; `FAKE_RESOLVE_CONTROL` names a file the
stand-in watches, where writing `close` makes it quit and `open` brings it back.

## What the controller does not do

- Delete projects, media, timelines, render jobs or files.
- Publish to platforms.
- Decide workflow state.
- Run more than one Resolve command at a time.
- Claim Resolve integration is verified without a passing probe report.
