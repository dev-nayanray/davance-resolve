# Phase 3: Shared infrastructure. Plan

Branch `phase/03-shared-infrastructure`, from Phase 2 (`f49fc24`). Builds on what exists; nothing is removed.

| # | Piece | What it does | Builds on | Acceptance test |
|---|---|---|---|---|
| 1 | Manual-work lock | The owner or an editor marks a step "I am working on this by hand". While locked, no agent runs it and nothing overwrites it; the lock shows who holds it and when it expires. Release by the holder or the owner | Phase 2 holds and assignment | worker skips a locked step; a late agent result is refused; editor can lock only an assigned step; lock expires |
| 2 | Version compare | Compare two versions of a step's result field by field; "start again from here" stays the way to roll back | Phase 1 versions, Phase 2 step page | changed, added and removed fields listed exactly |
| 3 | Licence registry | All licences across projects: type, evidence, commercial use, expiry; warnings for expired, expiring within 30 days, non-commercial footage, missing evidence | Phase 1 licence fields | each warning raised on a crafted asset, none on a clean one |
| 4 | Media library | Search every project's files by name, folder, kind, rights state, licence; find the same file used in several projects by checksum | `project_assets` | search filters and duplicate detection on test data |
| 5 | LUT library | Read the owner's `.cube` files from one folder, check that each parses (size, range), list them next to the built-in names; a recommended LUT without a file is shown as missing | `app/media/color.py` KNOWN_LUTS | valid, broken and missing LUTs reported correctly |
| 6 | Camera profiles | Recognise the camera's picture profile (S-Log3, LogC, C-Log, V-Log, BMD Film, HLG, Rec.709) from the file's own metadata, and say how sure it is. The color step suggests a log conversion only for log footage | ffprobe tags, `recommend_lut_for_analysis` | tagged test clips detected; dark Rec.709 footage no longer gets a log LUT |
| 7 | Backup and restore | `python -m scripts.backup` writes a database dump plus a manifest (checksums, row counts, media list with checksums). `python -m scripts.restore` restores only into a **new, empty** database and compares the counts. It never overwrites | PostgreSQL test already doing dump/restore | backup → restore to a new database → counts and checksums match; restore into an existing database is refused |

Owner rules kept: nothing deletes data; restore never writes over a database; no paid service; Docker is not touched.

Not in this phase: storing backups off this computer (needs your choice of place), real Resolve LUT checks (Phase 4).
