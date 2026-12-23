"""Where the disk space goes: python -m scripts.storage_report [--json FILE] [--largest N]

Reads only; nothing is deleted. Uses DATABASE_URL unless --database-url is given.
"""
from __future__ import annotations

import argparse
import json
import sys

from app.config import get_settings
from app.ops.storage import human, storage_report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--json", default=None, help="also write the full report to this file")
    parser.add_argument("--largest", type=int, default=5, help="largest files to list per project")
    args = parser.parse_args(argv)
    report = storage_report(args.database_url or get_settings().DATABASE_URL, largest=args.largest)
    for drive, disk in report["disks"].items():
        print(f"disk {drive}: {human(disk['free'])} free of {human(disk['total'])} ({disk['free_percent']} %)")
    print(f"projects: {len(report['projects'])}, {human(report['total_bytes'])} in all; "
          f"could be cleaned: {human(report['could_be_cleaned_bytes'])}")
    for p in report["projects"]:
        folders = ", ".join(f"{name} {human(size)}" for name, size in list(p["by_folder"].items())[:4])
        print(f"- {p['project']} ({p['status']}): {human(p['bytes'])} in {p['files']} files; {folders}")
        for c in p["could_be_cleaned"]:
            print(f"    could be cleaned: {human(c['bytes'])} {c['what']} ({c['why']})")
    for m in report["project_folders_missing"]:
        print(f"! {m['project']}: its folder is missing ({m['root']})")
    print(report["note"])
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
