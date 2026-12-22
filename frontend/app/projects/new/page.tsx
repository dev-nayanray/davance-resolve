"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, type Mode } from "../../../lib/api";
import { ModeSelect } from "../../../components/owner";

export default function NewProjectPage() {
  const [name, setName] = useState("");
  const [type, setType] = useState("youtube_essay");
  const [targetDuration, setTargetDuration] = useState("");
  const [aspectRatio, setAspectRatio] = useState("16:9");
  const [frameRate, setFrameRate] = useState("30");
  const [resolution, setResolution] = useState("1920x1080");
  const [mode, setMode] = useState<Mode>("HYBRID");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const router = useRouter();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const video = type !== "photo"; // a photo project has no duration, frame rate or video size
      const project = await api.createProject({
        name,
        type,
        target_duration: video && targetDuration ? parseInt(targetDuration) : undefined,
        aspect_ratio: video ? aspectRatio || undefined : undefined,
        frame_rate: video && frameRate ? parseFloat(frameRate) : undefined,
        resolution: video ? resolution || undefined : undefined,
        operating_mode: mode,
      });
      router.push(`/projects/${project.id}`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{ maxWidth: 600, margin: "0 auto" }}>
      <h1 style={{ fontSize: "1.5rem", fontWeight: 700, marginBottom: "1.5rem" }}>New Project</h1>
      <form onSubmit={submit} className="card" style={{ display: "grid", gap: "1rem" }}>
        <div>
          <label htmlFor="name">Project Name *</label>
          <input id="name" value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
        </div>
        <div>
          <label htmlFor="type">Project Type *</label>
          <select id="type" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="youtube_essay">YouTube Essay (16:9)</option>
            <option value="short">Short / Reel (9:16)</option>
            <option value="documentary">Documentary</option>
            <option value="tutorial">Tutorial</option>
            <option value="photo">Photos (retouch, design, export)</option>
          </select>
        </div>
        {type === "photo" ? (
          <p className="muted" style={{ fontSize: "0.85rem" }}>
            Put the photos in the project&apos;s 04_Images folder. Formats, text and export settings are chosen on the Photos page.
          </p>
        ) : (
          <>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>
            <div>
              <label htmlFor="duration">Target Duration (seconds)</label>
              <input
                id="duration"
                type="number"
                value={targetDuration}
                onChange={(e) => setTargetDuration(e.target.value)}
              />
            </div>
            <div>
              <label htmlFor="aspect">Aspect Ratio</label>
              <input id="aspect" value={aspectRatio} onChange={(e) => setAspectRatio(e.target.value)} />
            </div>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>
            <div>
              <label htmlFor="fps">Frame Rate</label>
              <input id="fps" type="number" step="0.01" value={frameRate} onChange={(e) => setFrameRate(e.target.value)} />
            </div>
            <div>
              <label htmlFor="res">Resolution</label>
              <input id="res" value={resolution} onChange={(e) => setResolution(e.target.value)} />
            </div>
          </div>
          </>
        )}
        <div>
          <label htmlFor="mode">Operating mode</label>
          <ModeSelect id="mode" value={mode} allowCustom showHelp onChange={(m) => m && setMode(m)} />
        </div>
        {error && <p role="alert" style={{ color: "#f87171", fontSize: "0.85rem" }}>{error}</p>}
        <div style={{ display: "flex", gap: "0.75rem" }}>
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? "Creating…" : "Create Project"}
          </button>
          <button type="button" className="btn" onClick={() => router.back()}>
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
}
