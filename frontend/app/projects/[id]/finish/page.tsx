"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { api, type FinishOverview, type FinishSettings, type FinishSubtitles } from "../../../../lib/api";
import { useSession } from "../../../../lib/workflow";
import { ErrorState, Spinner } from "../../../../components/ui";

const FUSION_STAGE = 10;
const AUDIO_STAGE = 11;
const THUMBNAIL_STAGE = 18;
const CUT_NAMES: Record<string, string> = { main: "Main edit", highlight: "Highlight", short: "Short (9:16)" };
const VOICE_TEXT: Record<string, string> = {
  own_recording: "My own recording (03_Audio/voiceover)",
  system_draft: "Draft computer voice, for timing only (free)",
  none: "No narration",
};

const sec = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v.toFixed(1)} s`);
const db = (v: number | null | undefined, unit = "dB") => (v === null || v === undefined ? "—" : `${v.toFixed(1)} ${unit}`);
const clock = (v: number) => `${Math.floor(v / 60)}:${(v % 60).toFixed(1).padStart(4, "0")}`;

type Act = (work: () => Promise<unknown>, done: string) => Promise<void>;

export default function FinishPage() {
  const projectId = useParams<{ id: string }>().id;
  const role = useSession().role;
  const canChange = role === "owner" || role === "editor";
  const isOwner = role === "owner";
  const [data, setData] = useState<FinishOverview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api.finish(projectId));
      setLoadError(null);
    } catch (e: any) {
      setLoadError(e.message);
    }
  }, [projectId]);

  useEffect(() => {
    const timeout = setTimeout(() => void load(), 0);
    return () => clearTimeout(timeout);
  }, [load]);

  const act: Act = async (work, done) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await work();
      setNotice(done);
    } catch (e: any) {
      setError(e.message);
    }
    await load();
    setBusy(false);
  };

  if (!data) return loadError ? <ErrorState message={loadError} onRetry={() => void load()} /> : <Spinner label="Loading the finish…" />;

  return (
    <div style={{ display: "grid", gap: "1.25rem", minWidth: 0 }}>
      <header>
        <Link href={`/projects/${projectId}`} className="muted">← Back to the project</Link>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700 }}>Sound, Subtitles &amp; Graphics</h1>
        <p className="muted">
          Agent 7 cleans each clip and mixes every cut: the voice, your narration, music below the voice that dips while anyone speaks, and
          ambient sound in the pauses, all from files cleared in the rights report. Agent 8 makes the subtitles through the cuts and checks
          their timing against the finished sound. Agent 9 draws the titles, name captions and end card, and picks thumbnails from real
          frames of the render. Listen and read here; your choices below are used the next time each step runs.
        </p>
      </header>

      {loadError && <p role="alert" className="error-text">Cannot refresh: {loadError}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status" className="notice">{notice}</p>}

      {data.audio_warnings.length > 0 && (
        <section className="card" aria-labelledby="warn">
          <h2 id="warn" style={{ fontWeight: 600 }}>To look at</h2>
          <ul style={{ fontSize: "0.9rem" }}>
            {data.audio_warnings.map((w) => <li key={w} className="hold">{w}</li>)}
          </ul>
        </section>
      )}
      {data.audio_notes?.length > 0 && (
        <section className="card" aria-labelledby="notes">
          <h2 id="notes" style={{ fontWeight: 600 }}>Notes</h2>
          <ul style={{ fontSize: "0.9rem" }}>
            {data.audio_notes.map((w) => <li key={w}>{w}</li>)}
          </ul>
        </section>
      )}

      {!data.has_audio_run ? (
        <p className="card muted">The audio step has not run yet. It runs after you approve the colour.</p>
      ) : (
        <>
          <Mixes data={data} />
          <Clips data={data} />
          <Narration data={data} />
          {Object.entries(data.subtitles).map(([kind, subs]) => (
            <Subtitles key={kind} projectId={projectId} kind={kind} subs={subs} />
          ))}
          <Pronunciation data={data} />
        </>
      )}
      <Transcripts data={data} projectId={projectId} canChange={canChange} busy={busy} act={act} />
      <Graphics data={data} />
      <Thumbnails data={data} />
      <Settings data={data} projectId={projectId} canChange={canChange} busy={busy} act={act} />
      {isOwner && <Rerun projectId={projectId} busy={busy} act={act} />}
    </div>
  );
}

function Mixes({ data }: { data: FinishOverview }) {
  const music = data.sound_library.music;
  return (
    <section className="card" aria-labelledby="mixes">
      <h2 id="mixes" style={{ fontWeight: 600 }}>The mix of each cut</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        Music: {music?.chosen ? <><b>{music.chosen}</b> — {music.reason}</> : music?.reason || "none"}.
        {data.sound_library.ambient ? ` Ambient sound: ${data.sound_library.ambient}.` : " No cleared ambient sound."}
        {data.sound_library.not_cleared?.length ? ` Not cleared, so not used: ${data.sound_library.not_cleared.join(", ")}.` : ""}
      </p>
      <div style={{ display: "grid", gap: "1rem", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 20rem), 1fr))" }}>
        {Object.entries(data.mixes).map(([kind, mix]) => (
          <div key={kind} style={{ minWidth: 0 }}>
            <h3 style={{ fontWeight: 600 }}>{CUT_NAMES[kind] || kind}</h3>
            {mix.url ? <audio src={`/api${mix.url}`} controls preload="none" aria-label={`${kind} mix`} style={{ width: "100%" }} /> : <p className="muted">File not available.</p>}
            <dl className="facts" style={{ fontSize: "0.85rem" }}>
              <dt>Loudness</dt>
              <dd className={mix.within_target ? "" : "hold"}>
                {db(mix.lufs, "LUFS")} (target {db(mix.target_lufs, "LUFS")}), true peak {db(mix.true_peak_dbtp, "dBTP")} ·{" "}
                {mix.within_target ? "within target" : "outside the target"}
              </dd>
              <dt>Length</dt>
              <dd>{sec(mix.seconds)}</dd>
              {mix.music && (
                <>
                  <dt>Music dips</dt>
                  <dd>{db(mix.music.ducking_db)} under the voice (measured on the music track)</dd>
                </>
              )}
              {mix.ambient && (
                <>
                  <dt>Ambient</dt>
                  <dd>{mix.ambient.pauses.length} pause{mix.ambient.pauses.length === 1 ? "" : "s"}</dd>
                </>
              )}
              {mix.sfx.length > 0 && (
                <>
                  <dt>Effects</dt>
                  <dd>{mix.sfx.map((e) => `${e.file} at ${sec(e.at)}`).join(", ")}</dd>
                </>
              )}
            </dl>
            <p style={{ fontSize: "0.8rem" }}>
              Stems for Fairlight:{" "}
              {Object.entries(mix.stems).map(([name, url], i) => (
                <span key={name}>
                  {i > 0 && " · "}
                  {url ? <a href={`/api${url}`}>{name}</a> : name}
                </span>
              ))}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}

function Clips({ data }: { data: FinishOverview }) {
  if (!data.clips.length) return null;
  return (
    <section className="card" aria-labelledby="clips">
      <h2 id="clips" style={{ fontWeight: 600 }}>Each clip, cleaned</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        The noise reduction is set from each recording: how loud its background is and how far the voice stands above it. A clean recording
        gets none. Each clip is then brought to the same loudness.
      </p>
      <div style={{ overflowX: "auto" }}>
        <table className="facts" aria-label="Clips">
          <thead>
            <tr>
              <th scope="col">Clip</th><th scope="col">Background before → after</th><th scope="col">Voice above background</th>
              <th scope="col">Reduction</th><th scope="col">Loudness</th>
            </tr>
          </thead>
          <tbody>
            {data.clips.map((c) => {
              const n = c.noise_reduction;
              return (
                <tr key={c.file}>
                  <td>{c.file}</td>
                  <td>{db(n?.noise_floor_before_db, "dBFS")} → {n?.noise_floor_after_db != null ? db(n.noise_floor_after_db, "dBFS") : "unchanged"}</td>
                  <td>{db(n?.snr_before_db)} → {n?.snr_after_db != null ? db(n.snr_after_db) : "unchanged"}</td>
                  <td title={n?.reason}>{n?.reduction_db ? db(n.reduction_db) : "none"}<br /><span className="muted" style={{ fontSize: "0.8rem" }}>{n?.reason}</span></td>
                  <td className={n?.loudness_within_1lu === false ? "hold" : ""}>{db(c.measured_lufs, "LUFS")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Narration({ data }: { data: FinishOverview }) {
  const n = data.narration;
  return (
    <section className="card" aria-labelledby="narration">
      <h2 id="narration" style={{ fontWeight: 600 }}>Narration</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        Voice: {VOICE_TEXT[n.provider || "own_recording"] || n.provider}. {n.note}
      </p>
      {n.placed && n.placed.length > 0 && (
        <ul style={{ fontSize: "0.9rem" }}>
          {n.placed.map((p) => (
            <li key={p.file}>
              {p.file} at {clock(p.at)} for {sec(p.length)} — {p.placement}
              {p.draft ? <b className="hold"> (draft computer voice: replace before delivery)</b> : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Subtitles({ projectId, kind, subs }: { projectId: string; kind: string; subs: FinishSubtitles }) {
  const [shown, setShown] = useState(false);
  const t = subs.timing;
  const id = `subs-${kind}`;
  const sync = new Map(subs.timing_rows.map((r) => [r.index, r]));
  return (
    <section className="card" aria-labelledby={id}>
      <h2 id={id} style={{ fontWeight: 600 }}>Subtitles: {CUT_NAMES[kind] || kind}{subs.burned ? " (burned into the picture)" : ""}</h2>
      {subs.cues.length === 0 ? (
        <p className="muted">No subtitles: no transcript for the recordings in this cut. Add one below.</p>
      ) : (
        <>
          <p style={{ fontSize: "0.9rem" }}>
            Timing <b className={t.status === "PASS" ? "" : "hold"}>{t.status}</b>: {t.in_sync} of {t.cues} cues start within{" "}
            {t.rules.onset_within_seconds} s of the sound (median {t.median_offset_seconds ?? "—"} s), {t.source}.
          </p>
          {subs.problems.length > 0 && (
            <ul style={{ fontSize: "0.85rem" }}>{subs.problems.map((p) => <li key={p} className="hold">{p}</li>)}</ul>
          )}
          <p style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <button className="btn" onClick={() => void api.downloadSubtitles(projectId, kind, "original", "srt")}>Download SRT</button>
            <button className="btn" onClick={() => void api.downloadSubtitles(projectId, kind, "original", "vtt")}>Download WebVTT</button>
            {Object.entries(subs.languages).map(([lang, l]) =>
              l.ok ? (
                <button key={lang} className="btn" onClick={() => void api.downloadSubtitles(projectId, kind, lang, "srt")}>
                  {lang} SRT{l.mock ? " (mock, not a translation)" : ""}
                </button>
              ) : (
                <span key={lang} className="hold" style={{ fontSize: "0.85rem" }}>{lang}: {l.error}</span>
              ),
            )}
            <button className="btn" aria-expanded={shown} onClick={() => setShown(!shown)}>{shown ? "Hide" : "Show"} {subs.cues.length} cues</button>
          </p>
          {shown && (
            <div style={{ overflowX: "auto" }}>
              <table className="facts" aria-label={`${kind} subtitle cues`}>
                <thead><tr><th scope="col">#</th><th scope="col">Time</th><th scope="col">Text</th><th scope="col">Chars/s</th><th scope="col">In sync</th></tr></thead>
                <tbody>
                  {subs.cues.map((c) => {
                    const row = sync.get(c.index);
                    return (
                      <tr key={c.index}>
                        <td>{c.index}</td>
                        <td>{clock(c.start)}–{clock(c.end)}</td>
                        <td>{c.lines.map((line, i) => <div key={i}>{line}</div>)}</td>
                        <td className={c.cps > 17 ? "hold" : ""}>{c.cps}</td>
                        <td className={row?.ok ? "" : "hold"}>{row?.ok ? "yes" : `no (${row?.offset_seconds ?? "no sound"} s)`}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Pronunciation({ data }: { data: FinishOverview }) {
  const words = data.pronunciation_review.words || [];
  if (!words.length) return null;
  return (
    <section className="card" aria-labelledby="say">
      <h2 id="say" style={{ fontWeight: 600 }}>Pronunciation check</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>{data.pronunciation_review.how_to_review}</p>
      <ul style={{ fontSize: "0.9rem" }}>
        {words.map((w) => (
          <li key={w.word}>
            <b>{w.word}</b> — say “{w.say}”{w.note ? ` (${w.note})` : ""}:{" "}
            {w.heard_at_seconds.length ? `heard at ${w.heard_at_seconds.map(clock).join(", ")}` : "not in the subtitles"}
            {w.in_script ? "; in the narration script" : ""}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Transcripts({ data, projectId, canChange, busy, act }: { data: FinishOverview; projectId: string; canChange: boolean; busy: boolean; act: Act }) {
  const [sha, setSha] = useState("");
  const [format, setFormat] = useState<"srt" | "vtt" | "text">("text");
  const [content, setContent] = useState("");
  const used = new Map(data.transcripts.map((t) => [t.file, t]));
  const pick = (value: string) => {
    setSha(value);
    const current = data.recordings.find((r) => r.sha256 === value)?.transcript;
    setFormat((current?.format as "srt" | "vtt" | "text") || "text");
    setContent(current?.content || "");
  };
  return (
    <section className="card" aria-labelledby="transcripts">
      <h2 id="transcripts" style={{ fontWeight: 600 }}>What is said (transcripts)</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        Subtitles come from these. Paste an SRT or WebVTT to keep its times, or plain text: then the times are worked out from where the
        recording has sound. A file beside the clip with the same name (clip.srt, clip.txt) is used when you give nothing here.
      </p>
      <ul style={{ fontSize: "0.9rem" }}>
        {data.recordings.map((r) => {
          const t = used.get(r.file_name);
          return (
            <li key={r.sha256}>
              {r.file_name}: {r.transcript ? `your ${r.transcript.format.toUpperCase()} (saved ${new Date(r.transcript.changed_at).toLocaleString()})` : t?.source || t?.error || "none yet"}
              {t?.phrases ? ` · ${t.phrases} phrase${t.phrases === 1 ? "" : "s"}` : ""}
            </li>
          );
        })}
      </ul>
      {canChange && data.recordings.length > 0 && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void act(() => api.setTranscript(projectId, sha, format, content), "Saved. It is used the next time the audio step runs.");
          }}
          style={{ display: "grid", gap: "0.5rem" }}
        >
          <label>
            Recording{" "}
            <select value={sha} onChange={(e) => pick(e.target.value)} required>
              <option value="">Choose…</option>
              {data.recordings.map((r) => <option key={r.sha256} value={r.sha256}>{r.file_name}</option>)}
            </select>
          </label>
          <label>
            Format{" "}
            <select value={format} onChange={(e) => setFormat(e.target.value as "srt" | "vtt" | "text")}>
              <option value="text">Plain text</option>
              <option value="srt">SRT</option>
              <option value="vtt">WebVTT</option>
            </select>
          </label>
          <label>
            Transcript
            <textarea value={content} onChange={(e) => setContent(e.target.value)} rows={6} required style={{ width: "100%" }} />
          </label>
          <p style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <button className="btn btn-primary" disabled={busy || !sha}>Save transcript</button>
            {data.recordings.find((r) => r.sha256 === sha)?.transcript && (
              <button type="button" className="btn" disabled={busy}
                onClick={() => void act(() => api.clearTranscript(projectId, sha), "Your transcript is taken back (the history stays).")}>
                Take it back
              </button>
            )}
          </p>
        </form>
      )}
    </section>
  );
}

function Graphics({ data }: { data: FinishOverview }) {
  const kinds = Object.entries(data.graphics).filter(([, items]) => items.length);
  return (
    <section className="card" aria-labelledby="graphics">
      <h2 id="graphics" style={{ fontWeight: 600 }}>Graphics</h2>
      {!data.has_graphics_run ? (
        <p className="muted">The graphics are drawn in the Fusion step, after the colour approval.</p>
      ) : (
        <>
          <p className="muted" style={{ fontSize: "0.9rem" }}>
            Text contrast in the worst case {data.graphics_checks.text_contrast_worst_case}:1 (needed {data.graphics_checks.contrast_needed}:1).
            Safe area: {data.graphics_checks.safe_area}.
          </p>
          {kinds.map(([kind, items]) => (
            <div key={kind}>
              <h3 style={{ fontWeight: 600 }}>{CUT_NAMES[kind] || kind}</h3>
              <div style={{ display: "grid", gap: "0.75rem", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 14rem), 1fr))" }}>
                {items.map((g) => (
                  <figure key={`${g.kind}-${g.start}`} style={{ margin: 0 }}>
                    {/* eslint-disable-next-line @next/next/no-img-element -- signed, short-lived links; nothing to optimise */}
                    {g.url && <img src={`/api${g.url}`} alt={`${g.kind}: ${g.text}`} loading="lazy"
                      style={{ width: "100%", background: "repeating-conic-gradient(#555 0% 25%, #333 0% 50%) 50% / 16px 16px" }} />}
                    <figcaption style={{ fontSize: "0.8rem" }}>
                      {g.kind.replace("_", " ")} · {clock(g.start)}–{clock(g.end)} · {g.text}
                      {g.credits?.length ? ` · ${g.credits.length} credit line${g.credits.length === 1 ? "" : "s"}` : ""}
                    </figcaption>
                  </figure>
                ))}
              </div>
            </div>
          ))}
          {[...data.graphics_notes, ...data.manual_steps].length > 0 && (
            <ul style={{ fontSize: "0.85rem" }}>
              {[...data.graphics_notes, ...data.manual_steps].map((n) => <li key={n} className="hold">{n}</li>)}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

function Thumbnails({ data }: { data: FinishOverview }) {
  if (!data.thumbnails.length) return null;
  return (
    <section className="card" aria-labelledby="thumbs">
      <h2 id="thumbs" style={{ fontWeight: 600 }}>Thumbnails</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>{data.thumbnail_review.reason}</p>
      <div style={{ display: "grid", gap: "0.75rem", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 16rem), 1fr))" }}>
        {data.thumbnails.map((t, i) => (
          <figure key={t.variation_id} style={{ margin: 0 }}>
            {/* eslint-disable-next-line @next/next/no-img-element -- signed, short-lived links; nothing to optimise */}
            {t.url && <img src={`/api${t.url}`} alt={`Thumbnail ${t.variation_id}: ${t.text_options[0]}`} loading="lazy" style={{ width: "100%" }} />}
            <figcaption style={{ fontSize: "0.8rem" }}>
              {t.variation_id}{data.thumbnail_review.recommended === i ? " (recommended)" : ""} · {t.provider}
              {t.source_seconds != null ? ` at ${clock(t.source_seconds)}` : ""}
              {t.score != null ? ` · score ${t.score}` : ""}
              {t.checks ? ` · text contrast ${t.checks.panel_added ? `${t.checks.contrast_with_panel}:1 with a panel` : `${t.checks.contrast_behind_text}:1`} · ${Math.round(t.checks.size_bytes / 1024)} KB` : ""}
            </figcaption>
          </figure>
        ))}
      </div>
    </section>
  );
}

const lines = (rows: string[][] | undefined | null) => (rows || []).map((r) => r.join(" | ")).join("\n");
const parse = (text: string) => text.split("\n").map((l) => l.split("|").map((x) => x.trim())).filter((r) => r[0]);

function Settings({ data, projectId, canChange, busy, act }: { data: FinishOverview; projectId: string; canChange: boolean; busy: boolean; act: Act }) {
  const s = data.settings;
  const [mood, setMood] = useState(s.music_mood || "calm");
  const [track, setTrack] = useState(s.music_track || "");
  const [voice, setVoice] = useState(s.voice_provider || "own_recording");
  const [script, setScript] = useState(s.narration_script || "");
  const [languages, setLanguages] = useState((s.subtitle_languages || []).join(", "));
  const [burn, setBurn] = useState<string[]>(s.burn_subtitles || ["short"]);
  const [people, setPeople] = useState(lines(s.people?.map((p) => [p.name, p.role, p.match])));
  const [places, setPlaces] = useState(lines(s.locations?.map((p) => [p.name, String(p.lat ?? ""), String(p.lon ?? ""), p.section || ""])));
  const [words, setWords] = useState(lines(s.pronunciations?.map((w) => [w.word, w.say])));
  const [credits, setCredits] = useState((s.credits || []).join("\n"));
  const [thumbText, setThumbText] = useState(s.thumbnail_text || "");
  const [sfx, setSfx] = useState(Boolean(s.sfx_at_sections));
  const num = (v: string) => (v === "" ? null : Number(v));

  function save() {
    const body: FinishSettings = {
      music_mood: mood, voice_provider: voice, narration_script: script, sfx_at_sections: sfx, burn_subtitles: burn,
      subtitle_languages: languages.split(",").map((x) => x.trim()).filter(Boolean),
      people: parse(people).map(([name, role = "", match = ""]) => ({ name, role, match: match || name })),
      locations: parse(places).map(([name, lat = "", lon = "", section = ""]) => ({ name, lat: num(lat), lon: num(lon), section: section || null })),
      pronunciations: parse(words).map(([word, say = ""]) => ({ word, say })),
      credits: credits.split("\n").map((x) => x.trim()).filter(Boolean),
    };
    if (track.trim()) body.music_track = track.trim();
    if (thumbText.trim()) body.thumbnail_text = thumbText.trim();
    void act(() => api.setFinishSettings(projectId, body), "Saved. They are used the next time the audio, Fusion or thumbnail step runs.");
  }

  return (
    <section className="card" aria-labelledby="settings">
      <h2 id="settings" style={{ fontWeight: 600 }}>Your choices</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        A paid AI voice is not offered here: it costs money and needs your approval first. Your own recording costs nothing.
      </p>
      <fieldset disabled={!canChange || busy} style={{ display: "grid", gap: "0.6rem", border: 0, padding: 0 }}>
        <label>Music mood{" "}
          <select value={mood} onChange={(e) => setMood(e.target.value)}>{data.choices.music_mood.map((m) => <option key={m}>{m}</option>)}</select>
        </label>
        <label>Music file (optional; a cleared file name, or “none”){" "}<input value={track} onChange={(e) => setTrack(e.target.value)} /></label>
        <label>Narration voice{" "}
          <select value={voice} onChange={(e) => setVoice(e.target.value)}>
            {data.choices.voice_provider.map((v) => <option key={v} value={v}>{VOICE_TEXT[v] || v}</option>)}
          </select>
        </label>
        <label>Narration script (a blank line between paragraphs; one paragraph per recording)
          <textarea value={script} onChange={(e) => setScript(e.target.value)} rows={4} style={{ width: "100%" }} />
        </label>
        <label>Subtitle languages (codes, e.g. ja, en){" "}<input value={languages} onChange={(e) => setLanguages(e.target.value)} /></label>
        <div role="group" aria-label="Burn subtitles into">
          Burn subtitles into:{" "}
          {data.choices.burn_subtitles.map((k) => (
            <label key={k} style={{ marginRight: "0.75rem" }}>
              <input type="checkbox" checked={burn.includes(k)} onChange={(e) => setBurn(e.target.checked ? [...burn, k] : burn.filter((x) => x !== k))} /> {CUT_NAMES[k]}
            </label>
          ))}
        </div>
        <label>People for name captions (one a line: name | role | a word from their clip or camera name)
          <textarea value={people} onChange={(e) => setPeople(e.target.value)} rows={3} style={{ width: "100%" }} />
        </label>
        <label>Places (one a line: name | latitude | longitude | section id)
          <textarea value={places} onChange={(e) => setPlaces(e.target.value)} rows={3} style={{ width: "100%" }} />
        </label>
        <label>Pronunciation list (one a line: word | how to say it)
          <textarea value={words} onChange={(e) => setWords(e.target.value)} rows={3} style={{ width: "100%" }} />
        </label>
        <label>Credits for the end card (one a line; licence attributions are added for you)
          <textarea value={credits} onChange={(e) => setCredits(e.target.value)} rows={3} style={{ width: "100%" }} />
        </label>
        <label>Thumbnail text (optional){" "}<input value={thumbText} onChange={(e) => setThumbText(e.target.value)} maxLength={60} /></label>
        <label><input type="checkbox" checked={sfx} onChange={(e) => setSfx(e.target.checked)} /> A cleared sound effect at each change of section</label>
        {canChange && <p><button className="btn btn-primary" onClick={save}>Save my choices</button></p>}
      </fieldset>
    </section>
  );
}

function Rerun({ projectId, busy, act }: { projectId: string; busy: boolean; act: Act }) {
  const steps: [number, string, string][] = [
    [AUDIO_STAGE, "Make the sound and subtitles again", "make the sound and subtitles again with my choices"],
    [FUSION_STAGE, "Draw the graphics again", "draw the graphics again with my choices"],
    [THUMBNAIL_STAGE, "Pick the thumbnails again", "pick the thumbnails again"],
  ];
  return (
    <section className="card" aria-labelledby="rerun">
      <h2 id="rerun" style={{ fontWeight: 600 }}>Run a step again</h2>
      <p className="muted" style={{ fontSize: "0.9rem" }}>
        The step runs with your saved choices; the steps after it run again and wait for your approvals as before. Earlier files are kept.
      </p>
      <p style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
        {steps.map(([stage, label, reason]) => (
          <button key={stage} className="btn" disabled={busy}
            onClick={() => void act(() => api.restartProject(projectId, stage, reason), `${label}: started. Refresh in a moment.`)}>
            {label}
          </button>
        ))}
      </p>
    </section>
  );
}
