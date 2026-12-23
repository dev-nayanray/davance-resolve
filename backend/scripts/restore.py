"""Restore a backup into a NEW database and check it: python -m scripts.restore BACKUP_DIR --target-url URL [--media-to DIR]

Refuses a target that already has tables. Exit code 0 only if every table's row count and the schema match.
"""
from __future__ import annotations

import argparse
import json
import sys

from app.ops.backups import BackupError, restore_backup


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup_dir")
    parser.add_argument("--target-url", required=True, help="a database that does not exist yet, or is empty")
    parser.add_argument("--media-to", default=None,
                        help="a new or empty folder for the project files (needs a backup made with --with-media)")
    args = parser.parse_args(argv)
    try:
        report = restore_backup(args.backup_dir, args.target_url, media_to=args.media_to)
    except BackupError as exc:
        print(f"restore refused or failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
