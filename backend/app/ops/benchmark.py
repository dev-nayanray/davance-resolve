"""Measure this machine for the studio's work (Phase 12): before any hardware advice.

Everything is measured, nothing estimated: render and proxy speed with ffmpeg (as the app runs it), photo speed with
the app's own photo engine, disk speed, database speed, free memory and disk, and, from a database, how long each
step really took and what AI calls cost. Each measurement that fails is reported with its error; it is never
replaced by a guess.

Hardware advice is given only for a run on the production machine (`production_machine`), against the targets
below. They are written down before the run, and are assumptions for you to change.
"""
from __future__ import annotations

import os
import platform
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import psutil

# Targets for the production machine: assumptions to agree with the owner, not measured facts.
TARGETS: Dict[str, Dict[str, Any]] = {
    "render_realtime": {"min": 1.0, "unit": "x real time", "why": "a 10-minute film renders in 10 minutes or less"},
    "proxy_realtime": {"min": 2.0, "unit": "x real time", "why": "an hour of footage gets its proxies in 30 minutes"},
    "photo_seconds": {"max": 5.0, "unit": "s per 24 MP photo", "why": "a 200-photo shoot exports in under 17 minutes"},
    "free_memory_gb": {"min": 4.0, "unit": "GB free at rest", "why": "room for a render, the photo engine and the app"},
    "free_disk_percent": {"min": 20.0, "unit": "% free", "why": "room for a shoot plus its exports and backups"},
    "disk_write_mb_s": {"min": 200.0, "unit": "MB/s", "why": "copying a card and writing renders without waiting"},
}

CLIP_SECONDS = 10


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def measured(fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    """Run fn, recording its time and the peak memory of this process and its children (ffmpeg)."""
    me = psutil.Process()
    base = me.memory_info().rss
    peak = {"bytes": 0}
    done = threading.Event()

    def watch():
        while not done.is_set():
            try:
                total = me.memory_info().rss - base
                for child in me.children(recursive=True):
                    try:
                        total += child.memory_info().rss
                    except psutil.Error:
                        pass
                peak["bytes"] = max(peak["bytes"], total)
            except psutil.Error:
                pass
            time.sleep(0.05)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    start = time.perf_counter()
    try:
        result = fn()
        result["ok"] = True
    except Exception as exc:  # noqa: BLE001 — a failed measurement is a result, never a guess
        result = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[-400:]}"}
    finally:
        done.set()
        watcher.join()
    result["seconds"] = round(time.perf_counter() - start, 3)
    result["peak_memory_mb"] = round(peak["bytes"] / 1e6, 1)
    return result


def machine(work_dir: str) -> Dict[str, Any]:
    memory = psutil.virtual_memory()
    disk = shutil.disk_usage(work_dir)
    try:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=30).stdout.splitlines()[0]
    except (OSError, IndexError, subprocess.SubprocessError):
        ffmpeg = "not found"
    freq = psutil.cpu_freq()
    return {
        "system": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_cores": psutil.cpu_count(logical=False),
        "cpu_threads": psutil.cpu_count(logical=True),
        "cpu_mhz": round(freq.max or freq.current) if freq else None,
        "memory_total_gb": round(memory.total / 1e9, 1),
        "memory_free_gb": round(memory.available / 1e9, 2),
        "disk_total_gb": round(disk.total / 1e9, 1),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "disk_free_percent": round(100 * disk.free / disk.total, 1),
        "python": platform.python_version(),
        "ffmpeg": ffmpeg,
    }


def _clip(path: str, seconds: int = CLIP_SECONDS) -> str:
    """A 1080p30 test clip with sound, made by ffmpeg (no footage of yours is used)."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=30:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:v", "libx264", "-preset",
                    "ultrafast", "-crf", "18", "-c:a", "aac", "-shortest", path],
                   capture_output=True, text=True, check=True, timeout=600)
    return path


def render_speed(clip: str, out_dir: str, *, preset: str, threads: int) -> Dict[str, Any]:
    out = os.path.join(out_dir, f"render_{preset}_{threads}.mp4")
    args = ["ffmpeg", "-y", "-v", "error", "-i", clip, "-vf", "scale=1920:1080,format=yuv420p", "-c:v", "libx264",
            "-preset", preset, "-crf", "20", "-c:a", "aac"]
    if threads:
        args += ["-threads", str(threads)]

    def run():
        done = subprocess.run([*args, out], capture_output=True, text=True, timeout=1800)
        if done.returncode != 0:
            raise RuntimeError(done.stderr.strip()[-400:])
        return {"preset": preset, "threads": threads or "ffmpeg's choice", "output_mb": round(os.path.getsize(out) / 1e6, 1)}

    result = measured(run)
    if result["ok"]:
        result["realtime"] = round(CLIP_SECONDS / result["seconds"], 2)
    return result


def proxy_speed(clip: str, out_dir: str) -> Dict[str, Any]:
    from app.media.engine import generate_proxy

    result = measured(lambda: {"proxy_mb": round(os.path.getsize(generate_proxy(clip, os.path.join(out_dir, "proxy.mp4"))) / 1e6, 2)})
    if result["ok"]:
        result["realtime"] = round(CLIP_SECONDS / result["seconds"], 2)
    return result


def photo_speed(out_dir: str, count: int = 3) -> Dict[str, Any]:
    """The local photo engine on generated 24 MP photos: render the recipe (colour, look, crop) and export."""
    import numpy as np
    from PIL import Image

    from app.photo import recipe as rc
    from app.photo.engine import LocalPhotoEngine

    sources = []
    rng = np.random.default_rng(12)
    for n in range(count):
        y, x = np.mgrid[0:4000, 0:6000]
        picture = np.stack([(x * 255 // 6000), (y * 255 // 4000), np.full_like(x, 90 + 40 * n)], axis=-1)
        picture = np.clip(picture + rng.normal(0, 6, picture.shape), 0, 255).astype("uint8")
        path = os.path.join(out_dir, f"photo_{n}.jpg")
        Image.fromarray(picture).save(path, quality=92)
        sources.append(path)
        del y, x, picture
    recipes = []
    for n, path in enumerate(sources):
        r = rc.new_recipe({"sha256": f"bench{n}", "file": os.path.basename(path), "path": path})
        r["color"]["cdl"] = rc.combine_cdl(rc.look_cdl("warm"), slope=[1.1, 1.0, 0.95])
        r["transform"]["crop_ratio"] = "4:5"
        r["transform"]["crop_box"] = rc.crop_box_for((4000, 6000), "4:5")
        recipes.append(r)
    export_dir = os.path.join(out_dir, "exports")
    os.makedirs(export_dir)
    result = measured(lambda: {"photos": len(LocalPhotoEngine().export(recipes, {"format": "jpeg"}, export_dir)["files"]),
                               "megapixels": 24})
    if result["ok"]:
        result["seconds_per_photo"] = round(result["seconds"] / count, 2)
    return result


def disk_speed(out_dir: str, megabytes: int = 256) -> Dict[str, Any]:
    path = os.path.join(out_dir, "disk_test.bin")
    block = os.urandom(8 * 1024 * 1024)

    def write():
        with open(path, "wb") as handle:
            for _ in range(megabytes // 8):
                handle.write(block)
            handle.flush()
            os.fsync(handle.fileno())
        return {"megabytes": megabytes}

    result = measured(write)
    if result["ok"]:
        result["write_mb_s"] = round(megabytes / result["seconds"], 1)
        start = time.perf_counter()
        with open(path, "rb") as handle:
            while handle.read(8 * 1024 * 1024):
                pass
        result["read_mb_s"] = round(megabytes / (time.perf_counter() - start), 1)
        result["read_note"] = "read just after writing, so partly from the system's cache"
    if os.path.exists(path):
        os.remove(path)
    return result


def database(database_url: str) -> Dict[str, Any]:
    """Query speed, how long each step took (from the task events), and what AI calls cost."""
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(database_url)
    try:
        with engine.connect() as c:
            times = []
            for _ in range(200):
                start = time.perf_counter()
                c.execute(text("SELECT 1")).scalar()
                times.append((time.perf_counter() - start) * 1000)
            tables = inspect(c).get_table_names()
            steps: Dict[str, List[float]] = {}
            if {"events", "tasks"} <= set(tables):
                rows = c.execute(text("SELECT e.task_id, t.stage_name, e.from_state, e.to_state, e.created_at "
                                      "FROM events e JOIN tasks t ON t.id = e.task_id "
                                      "WHERE e.event_type = 'task_transition' ORDER BY e.task_id, e.created_at, e.id")).all()
                started: Dict[str, Any] = {}
                for task_id, stage, before, after, at in rows:
                    if after == "RUNNING":
                        started[task_id] = at
                    elif before == "RUNNING" and task_id in started:
                        if after == "SUCCEEDED":
                            steps.setdefault(stage, []).append((at - started[task_id]).total_seconds())
                        started.pop(task_id, None)
            ai = {}
            if "ai_usage_entries" in tables:
                calls, cost = c.execute(text("SELECT COUNT(*), COALESCE(SUM(cost_usd), 0) FROM ai_usage_entries "
                                             "WHERE status = 'OK'")).one()
                ai = {"calls": int(calls), "cost_usd": round(float(cost), 4)}
    finally:
        engine.dispose()
    step_times = {stage: {"runs": len(v), "median_s": round(statistics.median(v), 2), "max_s": round(max(v), 2)}
                  for stage, v in sorted(steps.items(), key=lambda kv: -statistics.median(kv[1]))}
    return {"query_ms_median": round(statistics.median(times), 3), "query_ms_p95": round(sorted(times)[189], 3),
            "step_times": step_times, "ai_spending": ai}


def _verdict(name: str, value: Optional[float]) -> Dict[str, Any]:
    target = TARGETS[name]
    if value is None:
        return {"value": None, "target": target, "met": None}
    met = value >= target["min"] if "min" in target else value <= target["max"]
    return {"value": value, "target": target, "met": met}


def advice(report: Dict[str, Any]) -> Dict[str, Any]:
    """Compare a production-machine run with the targets. Only measured numbers are compared."""
    r = report["results"]
    best_render = max((x.get("realtime") or 0 for x in r["render"] if x.get("ok")), default=None) or None
    checks = {
        "render_realtime": _verdict("render_realtime", best_render),
        "proxy_realtime": _verdict("proxy_realtime", r["proxy"].get("realtime")),
        "photo_seconds": _verdict("photo_seconds", r["photo"].get("seconds_per_photo")),
        "free_memory_gb": _verdict("free_memory_gb", report["machine"]["memory_free_gb"]),
        "free_disk_percent": _verdict("free_disk_percent", report["machine"]["disk_free_percent"]),
        "disk_write_mb_s": _verdict("disk_write_mb_s", r["disk"].get("write_mb_s")),
    }
    short = [name for name, c in checks.items() if c["met"] is False]
    unknown = [name for name, c in checks.items() if c["met"] is None]
    if short:
        summary = "Below target: " + ", ".join(short) + ". Look at these before buying anything; " \
                  "a setting (threads, proxy size) may be enough."
    elif unknown:
        summary = "Not all targets could be measured: " + ", ".join(unknown) + "."
    else:
        summary = "Every target is met: no new hardware is needed for this work."
    return {"checks": checks, "summary": summary}


def run_benchmark(work_dir: Optional[str] = None, *, database_url: Optional[str] = None,
                  production_machine: Optional[str] = None, quick: bool = False) -> Dict[str, Any]:
    base = tempfile.mkdtemp(prefix="davance-bench-", dir=work_dir)
    try:
        report: Dict[str, Any] = {"started_at": _now(), "machine": machine(base),
                                  "production_machine": production_machine, "results": {}}
        clip = measured(lambda: {"path": _clip(os.path.join(base, "clip.mp4"))})
        results = report["results"]
        results["clip"] = {k: v for k, v in clip.items() if k != "path"}
        if clip["ok"]:
            clip_path = os.path.join(base, "clip.mp4")
            presets = [("ultrafast", 0), ("ultrafast", 2)] if quick else [("ultrafast", 0), ("ultrafast", 2), ("medium", 0)]
            results["render"] = [render_speed(clip_path, base, preset=p, threads=t) for p, t in presets]
            results["proxy"] = proxy_speed(clip_path, base)
        else:
            results["render"], results["proxy"] = [], {"ok": False, "error": "no test clip"}
        results["photo"] = photo_speed(base, count=1 if quick else 3)
        results["disk"] = disk_speed(base, 64 if quick else 256)
        if database_url:
            results["database"] = measured(lambda: database(database_url))
        report["finished_at"] = _now()
        report["advice"] = advice(report) if production_machine else {
            "summary": "No hardware advice: this run is not on the production machine. Run it on the Mac mini with "
                       "--production-machine \"Mac mini\" to compare with the targets."}
        report["targets"] = TARGETS
        return report
    finally:
        shutil.rmtree(base, ignore_errors=True)


def markdown(report: Dict[str, Any]) -> str:
    m, r = report["machine"], report["results"]
    lines = [f"# Benchmark: {m['system']} ({report['started_at']})", "",
             f"- Processor: {m['processor']}, {m['cpu_cores']} cores / {m['cpu_threads']} threads"
             f"{', ' + str(m['cpu_mhz']) + ' MHz' if m['cpu_mhz'] else ''}",
             f"- Memory: {m['memory_total_gb']} GB, {m['memory_free_gb']} GB free at the start",
             f"- Disk: {m['disk_free_gb']} GB free of {m['disk_total_gb']} GB ({m['disk_free_percent']} %)",
             f"- {m['ffmpeg']}; Python {m['python']}", "",
             "| Measurement | Result | Time | Peak memory |", "|---|---|---|---|"]

    def row(name, item, value):
        if not item.get("ok"):
            lines.append(f"| {name} | FAILED: {item.get('error', '')[:160]} | {item.get('seconds', '')} s | "
                         f"{item.get('peak_memory_mb', '')} MB |")
        else:
            lines.append(f"| {name} | {value} | {item['seconds']} s | {item['peak_memory_mb']} MB |")

    for item in r.get("render", []):
        row(f"Render 1080p, {item.get('preset', '')}, threads {item.get('threads', '')}", item,
            f"{item.get('realtime')} x real time")
    row("Proxy (720p)", r["proxy"], f"{r['proxy'].get('realtime')} x real time")
    row("Photo export, 24 MP", r["photo"], f"{r['photo'].get('seconds_per_photo')} s per photo")
    row("Disk", r["disk"], f"write {r['disk'].get('write_mb_s')} MB/s, read {r['disk'].get('read_mb_s')} MB/s (cached)")
    db = r.get("database")
    if db:
        row("Database query", db, f"median {db.get('query_ms_median')} ms, p95 {db.get('query_ms_p95')} ms")
        if db.get("step_times"):
            lines += ["", "Step times from the database (succeeded attempts):", "",
                      "| Step | Runs | Median | Max |", "|---|---|---|---|"]
            for stage, t in list(db["step_times"].items())[:15]:
                lines.append(f"| {stage} | {t['runs']} | {t['median_s']} s | {t['max_s']} s |")
        if db.get("ai_spending"):
            lines += ["", f"AI calls: {db['ai_spending']['calls']}, cost ${db['ai_spending']['cost_usd']}"]
    lines += ["", "## Advice", "", report["advice"]["summary"]]
    for name, c in (report["advice"].get("checks") or {}).items():
        t = c["target"]
        bound = f">= {t['min']}" if "min" in t else f"<= {t['max']}"
        lines.append(f"- {name}: {c['value']} (target {bound} {t['unit']}: {t['why']}) -> "
                     f"{'met' if c['met'] else 'not measured' if c['met'] is None else 'NOT met'}")
    return "\n".join(lines) + "\n"
