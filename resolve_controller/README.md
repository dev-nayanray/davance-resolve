# Resolve Controller — Editing Workstation Service

This package runs on the editing workstation with DaVinci Resolve Studio 20.
It is not part of Docker Compose. It polls the backend over HTTPS with a
service token and does not expose an inbound port.

## Reliability model

- Commands are stored in the backend `controller_commands` outbox with an
  idempotency key, atomic claim token, lease, attempt count, and exact result
  correlation. `events` remains an append-only audit log.
- The controller executes one command at a time and re-posts the exact result
  if acknowledgement fails; duplicate result submission is idempotent.
- Mutating commands are never blindly retried after a disconnect. Their
  outcome may be ambiguous and requires reconciliation.
- Mutating Resolve commands fail closed unless exact project identity can be
  verified. Timeline/render commands also verify timeline identity.
- Critical commands require a verified non-empty `.drp` backup before
  execution and a successful project save afterwards.
- There is no delete or publish command.

## 1. Install Python dependencies

Use Python 3.10–3.12 unless the installed Resolve scripting documentation
states otherwise.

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

External scripting requires Resolve Studio. Resolve must be running.

## 3. Run workstation acceptance

Acceptance requires a disposable test clip and an OTIO timeline referencing
it. The probe creates a uniquely named disposable project, imports media,
imports the OTIO timeline, adds/read-backs a marker, saves, exports a `.drp`,
runs a disposable render job, verifies output, tests render cancellation,
and attempts to restore the previously open project. It does not delete the
disposable project.

```bash
python -m probe.verify_api \
  --test-clip /path/to/short-clip.mp4 \
  --test-otio /path/to/timeline.otio \
  --archive-folder /path/to/project/14_Archive \
  --render-dir /path/to/project/09_Exports
```

Outputs:

- `RESOLVE_ACCEPTANCE_REPORT.json` — structured report, always written.
- `RESOLVE_ACCEPTANCE_REPORT.md` — human-readable summary.
- `RESOLVE_API_VERIFIED.json` — written **only** when every required check
  passes, including Resolve Studio 20 identification.

`--skip-test-project` is diagnostics only and cannot pass acceptance.
Until a real Resolve Studio 20 workstation passes this probe, Resolve
integration is **NOT VERIFIED**, regardless of mock/fake tests.

If the default render settings are rejected by the installed Resolve build,
supply a JSON file with workstation-verified settings:

```bash
python -m probe.verify_api \
  --test-clip /path/to/short-clip.mp4 \
  --test-otio /path/to/timeline.otio \
  --render-settings-json /path/to/render-settings.json
```

## 4. Configure and run the controller

Copy `.env.example` to `.env`, edit it, then run:

```bash
python -m controller.main
```

The controller loads `.env` as a fallback; shell environment variables take
precedence. Important settings:

```text
BACKEND_URL=https://your-backend.example.com
CONTROLLER_SERVICE_TOKEN=<same token as backend>
CONTROLLER_ID=editing-workstation-1
POLL_INTERVAL_SECONDS=2
HEARTBEAT_INTERVAL_SECONDS=30
PROJECT_ROOT=/path/to/projects
RESOLVE_API_VERIFIED_PATH=./RESOLVE_API_VERIFIED.json
ARCHIVE_FOLDER=/path/to/projects/14_Archive
```

Use HTTPS outside local development. Never commit `.env` or the service
token.

## What the controller does not do

- Delete projects, media, timelines, or files.
- Publish to platforms.
- Decide workflow state.
- Run more than one Resolve command at a time.
- Claim Resolve integration is verified without a passing workstation
  acceptance report.
