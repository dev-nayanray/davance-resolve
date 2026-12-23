"""Back up the database: python -m scripts.backup [--out DIR] [--verify-media] [--with-media]

Writes a new folder with the dump and manifest.json. Uses DATABASE_URL unless --database-url is given.
"""
from __future__ import annotations

import argparse
import json
import sys

from app.config import get_settings
from app.ops.backups import BackupError, create_backup


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="backups", help="folder that will hold the new backup folder")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--verify-media", action="store_true", help="also re-check every media file's checksum (slow)")
    parser.add_argument("--with-media", action="store_true",
                        help="also copy every project's folder, each file with its checksum (for a restore on a new machine)")
    args = parser.parse_args(argv)
    try:
        folder = create_backup(args.database_url or get_settings().DATABASE_URL, args.out, verify_media=args.verify_media,
                               with_media=args.with_media)
    except BackupError as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    print(f"backup written to {folder}")
    print(f"  schema {manifest['schema_revision']}, {len(manifest['tables'])} tables, {sum(manifest['tables'].values())} rows")
    print(f"  media: {manifest['media_summary']}")
    if "media_copy" in manifest:
        copy = manifest["media_copy"]
        print(f"  files copied: {copy['files']} ({copy['bytes'] / 1e6:.1f} MB) from {len(copy['copies'])} places; "
              f"registered but not found: {len(copy['not_found'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
