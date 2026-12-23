"""Measure this machine for the studio's work: python -m scripts.benchmark [--out DIR] [--database-url URL]
[--production-machine NAME] [--quick]

Writes benchmark.json and benchmark.md into a new folder under --out. Uses only generated test media.
Hardware advice is given only with --production-machine (the Mac mini), against the targets in app/ops/benchmark.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from app.ops.benchmark import markdown, run_benchmark


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="benchmarks", help="folder that will hold the new report folder")
    parser.add_argument("--work-dir", default=None, help="where the test files are made (default: the system temp)")
    parser.add_argument("--database-url", default=None, help="also measure this database and its step times")
    parser.add_argument("--production-machine", default=None, help="name it only when this IS the production machine")
    parser.add_argument("--quick", action="store_true", help="fewer and smaller measurements")
    args = parser.parse_args(argv)
    report = run_benchmark(args.work_dir, database_url=args.database_url,
                           production_machine=args.production_machine, quick=args.quick)
    folder = Path(args.out) / f"benchmark-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    folder.mkdir(parents=True)
    (folder / "benchmark.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (folder / "benchmark.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    print(f"written to {folder}")
    failed = [name for name, item in report["results"].items()
              if isinstance(item, dict) and item.get("ok") is False]
    failed += [f"render {i}" for i, item in enumerate(report["results"].get("render", [])) if not item.get("ok")]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
