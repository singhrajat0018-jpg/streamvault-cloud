import React, { useCallback, useEffect, useRef, useState } from "react";
import { Play, Square, RotateCcw, Plus, Trash2, Search, UploadCloud, ListVideo, ChevronUp, ChevronDown, X, Check, Radio, Settings2, Eye } from "lucide-react";
import { api, uploadWithProgress, fmtBytes, fmtDur, fmtClock } from "../services/api";
import { Card, Btn, Field, Input, Select, StateBadge, Stat, Bar, Empty } from "../components/ui";
import type { StreamDTO, MediaDTO, PlaylistDTO } from "../types";

function usePoll<T>(fn: () => Promise<T>, ms = 4000) {
  const [data, setData] = useState<T | null>(null);
  const [err, setErr] = useState("");
  const load = useCallback(() => { fn().then(setData).catch((e) => setErr(String(e.message || e))); }, [fn]);
  useEffect(() => { load(); const t = setInterval(load, ms); return () => clearInterval(t); }, [load, ms]);
  return { data, err, reload: load };
}

/* ---------------- Overview ---------------- */
export function OverviewPage({ go }: { go: (p: any) => void }) {
  const { data } = usePoll(() => api<any>("/monitoring/overview"), 3000);
  const { data: streams } = usePoll(() => api<any>("/streams?limit=50"), 3000);
  if (!data) return <Empty title="Connecting to cloud…" sub="Make sure the API base URL in Settings is reachable." />;
  const live = (streams?.items || []).filter((s: StreamDTO) => s.state === "LIVE" || s.state === "FALLBACK");
  return (
    <div className="space-y-5 fade-up">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat label="Configured streams" value={String(data.total_streams)} sub={`${data.live_streams} live now`} accent="text-brand-700" />
        <Stat label="Live now" value={String(data.live_streams)} sub={live[0]?.name ? `e.g. ${live[0].name}` : "none broadcasting"} accent="text-emerald-600" />
        <Stat label="Offline / failed" value={`${data.offline_streams} / ${data.failed_streams}`} sub="see Live Streams" />
        <Stat label="Storage" value={fmtBytes(data.storage_used_bytes)} sub={`of ${fmtBytes(data.storage_limit_bytes)} plan`} />
        <Stat label="Output bitrate" value={data.current_bitrate_kbps ? `${Math.round(data.current_bitrate_kbps)} kbps` : "—"} sub={data.current_resolution || "no active encoder"} />
        <Stat label="FPS" value={data.current_fps ? String(data.current_fps) : "—"} sub="confirmed by encoder stats" />
        <Stat label="Cloud provider" value={data.provider} sub={data.ffmpeg} />
        <Stat label="Last reconnect" value={data.last_successful_reconnect_at ? new Date(data.last_successful_reconnect_at).toLocaleTimeString() : "—"} sub="worker-confirmed only" />
      </div>
      <div className="grid lg:grid-cols-3 gap-4">
        <Card className="lg:col-span-2">
          <div className="flex items-center justify-between mb-3"><h3 className="font-bold">Broadcasts</h3><Btn variant="soft" onClick={() => go("streams")}><Radio size={15} /> Manage streams</Btn></div>
          <div className="space-y-2">
            {(streams?.items || []).slice(0, 6).map((s: StreamDTO) => (
              <div key={s.id} className="flex items-center gap-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 px-3 py-2.5">
                <StateBadge state={s.state} />
                <div className="flex-1 min-w-0"><div className="font-medium truncate">{s.name}</div><div className="text-xs text-slate-400">{s.source_mode} · {s.profile} · {s.worker ? `${Math.round(s.worker.bitrate_kbps)} kbps` : "no worker"}</div></div>
                <span className="text-xs text-slate-400 font-mono">{s.state === "LIVE" ? fmtClock(s.uptime_seconds) : ""}</span>
              </div>))}
            {(streams?.items || []).length === 0 && <p className="text-sm text-slate-400 py-4 text-center">No streams yet — create your first 24/7 broadcast.</p>}
          </div>
        </Card>
        <Card>
          <h3 className="font-bold mb-3">Recent errors</h3>
          {data.recent_errors?.length ? data.recent_errors.map((e: any, i: number) => (
            <div key={i} className="text-xs rounded-lg bg-red-50 text-red-700 px-3 py-2 mb-2 line-clamp-2">{e.message}</div>)) :
            <p className="text-sm text-slate-400">No encoder errors recorded. Failures, restarts and fallback switches will appear here.</p>}
          <div className="mt-4 rounded-xl bg-brand-50 dark:bg-brand-600/10 p-3 text-xs text-brand-800 dark:text-brand-100">
            <b>Cloud independence:</b> closing this app or shutting down this PC does not stop pre-recorded broadcasts — cloud workers keep publishing.
          </div>
        </Card>
      </div>
    </div>
  );
}

/* ---------------- Streams + Wizard ---------------- */
export function StreamsPage({ notify }: { notify: (m: string, ok?: boolean) => void }) {
  const { data, reload } = usePoll(() => api<any>("/streams?limit=100"), 3000);
  const [showWizard, setShowWizard] = useState(false);
  const [detail, setDetail] = useState<StreamDTO | null>(null);
  const act = async (fn: () => Promise<any>, msg: string) => { try { await fn(); notify(msg); reload(); } catch (e: any) { notify(e.message, false); } };
  const streams: StreamDTO[] = data?.items || [];
  return (
    <div className="space-y-4 fade-up">
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-500">A stream is <b>LIVE</b> only after its cloud worker confirms output frames.</p>
        <Btn onClick={() => setShowWizard(true)}><Plus size={16} /> New stream</Btn>
      </div>
      {streams.length === 0 && <Empty title="No streams configured" sub="Use the wizard: destination → source → quality → failover → start." />}
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
        {streams.map((s) => (
          <Card key={s.id}>
            <div className="flex items-start justify-between gap-2">
              <div><div className="font-bold leading-tight">{s.name}</div>
                <div className="text-xs text-slate-400 mt-0.5">{s.destination?.ingest_url || "no destination"} · {s.profile}</div></div>
              <StateBadge state={s.state} />
            </div>
            <div className="grid grid-cols-3 gap-2 text-center my-4">
              <div className="rounded-lg bg-slate-50 dark:bg-slate-800 py-2"><div className="text-[10px] uppercase text-slate-400 font-bold">Uptime</div><div className="font-mono text-sm">{fmtClock(s.uptime_seconds)}</div></div>
              <div className="rounded-lg bg-slate-50 dark:bg-slate-800 py-2"><div className="text-[10px] uppercase text-slate-400 font-bold">Bitrate</div><div className="font-mono text-sm">{s.worker ? Math.round(s.worker.bitrate_kbps) : 0}k</div></div>
              <div className="rounded-lg bg-slate-50 dark:bg-slate-800 py-2"><div className="text-[10px] uppercase text-slate-400 font-bold">Source</div><div className="text-sm font-medium">{s.current_source || s.source_mode}</div></div>
            </div>
            {s.last_error && <div className="text-xs text-red-600 bg-red-50 rounded-lg px-2.5 py-1.5 mb-3 line-clamp-2">{s.last_error}</div>}
            <div className="flex flex-wrap gap-1.5">
              {s.desired_state !== "RUNNING"
                ? <Btn onClick={() => act(() => api(`/streams/${s.id}/start`, { method: "POST" }), "Stream starting in cloud…")}><Play size={14} /> Start</Btn>
                : <><Btn variant="danger" onClick={() => act(() => api(`/streams/${s.id}/stop`, { method: "POST" }), "Stream stopped")}><Square size={14} /> Stop</Btn>
                    <Btn variant="ghost" onClick={() => act(() => api(`/streams/${s.id}/restart`, { method: "POST" }), "Worker restarted")}><RotateCcw size={14} /> Restart</Btn></>}
              <Btn variant="ghost" onClick={() => setDetail(s)}><Eye size={14} /> Details</Btn>
              <Btn variant="ghost" onClick={() => act(async () => { if (confirm(`Delete “${s.name}”?`)) await api(`/streams/${s.id}`, { method: "DELETE" }); }, "Stream deleted")}><Trash2 size={14} /></Btn>
            </div>
          </Card>))}
      </div>
      {showWizard && <Wizard close={() => setShowWizard(false)} done={() => { setShowWizard(false); reload(); notify("Stream created — starting in cloud"); }} notify={notify} />}
      {detail && <StreamDetail s={detail} close={() => setDetail(null)} />}
    </div>
  );
}

function StreamDetail({ s, close }: { s: StreamDTO; close: () => void }) {
  const { data } = usePoll(() => api<any>(`/monitoring/streams/${s.id}`, ), 3000);
  return (
    <div className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-sm flex items-center justify-center p-4" onClick={close}>
      <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-2xl max-w-2xl w-full max-h-[85vh] overflow-auto p-6" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-start"><h2 className="text-xl font-bold">{s.name}</h2><button onClick={close}><X /></button></div>
        <div className="flex gap-2 mt-2"><StateBadge state={s.state} /><span className="text-sm text-slate-400">desired: {s.desired_state} · source: {s.current_source || s.source_mode}</span></div>
        <div className="grid grid-cols-2 gap-3 my-4 text-sm">
          {[["Destination", s.destination?.ingest_url || "—"], ["Stream key", s.has_stream_key ? "•••••••• (encrypted)" : "not set"],
            ["Profile", `${s.profile} · ${s.video_bitrate_kbps}k video · ${s.audio_bitrate_kbps}k audio · ${s.fps}fps`],
            ["Worker", s.worker ? `${s.worker.worker_host} pid ${s.worker.pid} · restarts ${s.worker.restart_count}` : "none"],
            ["Frames / dropped", s.worker ? `${s.worker.frames} / ${s.worker.dropped_frames}` : "—"],
            ["Last frame", s.last_frame_at ? new Date(s.last_frame_at).toLocaleString() : "—"]].map(([k, v]) => (
            <div key={k} className="rounded-xl bg-slate-50 dark:bg-slate-800 p-3"><div className="text-[10px] uppercase font-bold text-slate-400">{k}</div><div className="mt-0.5 break-words">{v}</div></div>))}
        </div>
        <h3 className="font-bold mb-2">Event log</h3>
        <div className="space-y-1.5 max-h-56 overflow-auto">
          {(data?.events || []).map((e: any, i: number) => (
            <div key={i} className="text-xs rounded-lg bg-slate-50 dark:bg-slate-800 px-3 py-1.5"><b>{e.level}</b> · {e.kind} — {e.message} <span className="text-slate-400">{new Date(e.created_at).toLocaleTimeString()}</span></div>))}
          {!(data?.events || []).length && <p className="text-sm text-slate-400">No events yet.</p>}
        </div>
      </div>
    </div>
  );
}

const STEPS = ["General", "Destination", "Source", "Quality", "Failover", "Review & Start"];
function Wizard({ close, done, notify }: { close: () => void; done: () => void; notify: (m: string, ok?: boolean) => void }) {
  const [step, setStep] = useState(0);
  const [f, setF] = useState<any>({ name: "", description: "", category: "entertainment", timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
    ingest_url: "rtmps://a.rtmp.youtube.com/live2", stream_key: "", profile: "1080p", fps: 30, encoder: "libx264",
    video_bitrate_kbps: 6000, audio_bitrate_kbps: 192, source_mode: "playlist", playlist_id: "", media_id: "",
    live_input_id: "", fallback_playlist_id: "", input_timeout_seconds: 30, auto_recover: true });
  const { data: playlists } = usePoll(() => api<any>("/playlists"), 60000);
  const { data: media } = usePoll(() => api<any>("/media?status=ready&limit=100"), 60000);
  const { data: inputs } = usePoll(() => api<any>("/inputs"), 60000);
  const set = (k: string, v: any) => setF((p: any) => ({ ...p, [k]: v }));
  const submit = async () => {
    try {
      const r = await api<any>("/streams", { method: "POST", body: JSON.stringify({
        name: f.name, description: f.description, category: f.category, timezone: f.timezone, profile: f.profile,
        fps: Number(f.fps), encoder: f.encoder, video_bitrate_kbps: Number(f.video_bitrate_kbps), audio_bitrate_kbps: Number(f.audio_bitrate_kbps),
        source_mode: f.source_mode, playlist_id: f.playlist_id || undefined, media_id: f.media_id || undefined,
        live_input_id: f.live_input_id || undefined, fallback_playlist_id: f.fallback_playlist_id || undefined,
        input_timeout_seconds: Number(f.input_timeout_seconds), auto_recover: f.auto_recover,
        destination: { kind: "youtube", ingest_url: f.ingest_url, stream_key: f.stream_key || undefined } }) });
      await api(`/streams/${r.id}/start`, { method: "POST" });
      done();
    } catch (e: any) { notify(e.message, false); }
  };
  return (
    <div className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-2xl max-w-2xl w-full max-h-[90vh] overflow-auto p-6 fade-up">
        <div className="flex justify-between"><h2 className="text-xl font-bold">Create stream</h2><button onClick={close}><X /></button></div>
        <div className="flex gap-1.5 my-4">{STEPS.map((s, i) => <div key={s} className={`flex-1 text-center text-[10px] font-bold rounded-full py-1 ${i <= step ? "bg-brand-600 text-white" : "bg-slate-100 dark:bg-slate-800 text-slate-400"}`}>{i + 1}. {s}</div>)}</div>
        {step === 0 && <div className="space-y-3">
          <Field label="Stream name"><Input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="My 24/7 channel" /></Field>
          <Field label="Description"><Input value={f.description} onChange={(e) => set("description", e.target.value)} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Category"><Select value={f.category} onChange={(e) => set("category", e.target.value)}><option>entertainment</option><option>gaming</option><option>education</option><option>music</option><option>news</option></Select></Field>
            <Field label="Time zone"><Input value={f.timezone} onChange={(e) => set("timezone", e.target.value)} /></Field>
          </div></div>}
        {step === 1 && <div className="space-y-3">
          <Field label="YouTube RTMPS ingest URL"><Input value={f.ingest_url} onChange={(e) => set("ingest_url", e.target.value)} /></Field>
          <Field label="Stream key" hint="Encrypted at rest server-side. Never shown again, never logged."><Input type="password" value={f.stream_key} onChange={(e) => set("stream_key", e.target.value)} placeholder="Paste your YouTube stream key" /></Field>
          <div className="text-xs rounded-xl bg-amber-50 text-amber-800 p-3"><b>Manual RTMPS</b> is fully supported. OAuth broadcast management is optional — see Integrations status in Settings. A successful RTMPS push ≠ the broadcast is publicly LIVE; the cloud worker verifies encoder output.</div></div>}
        {step === 2 && <div className="space-y-3">
          <Field label="Source mode"><Select value={f.source_mode} onChange={(e) => set("source_mode", e.target.value)}>
            <option value="playlist">Pre-recorded playlist (24/7 loop)</option><option value="single_video">Single video (looping)</option>
            <option value="live_input">External RTMP/SRT live input</option><option value="local_bridge">Local camera / mic / screen bridge</option></Select></Field>
          {f.source_mode === "playlist" && <Field label="Playlist"><Select value={f.playlist_id} onChange={(e) => set("playlist_id", e.target.value)}><option value="">Select playlist…</option>{(playlists?.items || []).map((p: PlaylistDTO) => <option key={p.id} value={p.id}>{p.name} ({p.items.length} videos)</option>)}</Select></Field>}
          {f.source_mode === "single_video" && <Field label="Video"><Select value={f.media_id} onChange={(e) => set("media_id", e.target.value)}><option value="">Select video…</option>{(media?.items || []).map((m: MediaDTO) => <option key={m.id} value={m.id}>{m.original_filename}</option>)}</Select></Field>}
          {(f.source_mode === "live_input" || f.source_mode === "local_bridge") && <Field label="Live input" hint="Local capture needs the source bridge running on that PC."><Select value={f.live_input_id} onChange={(e) => set("live_input_id", e.target.value)}><option value="">Select input…</option>{(inputs?.items || []).map((i: any) => <option key={i.id} value={i.id}>{i.name} — {i.status}</option>)}</Select></Field>}
        </div>}
        {step === 3 && <div className="space-y-3">
          <Field label="Quality profile"><Select value={f.profile} onChange={(e) => { set("profile", e.target.value); const map: any = { "480p": 1500, "720p": 3500, "1080p": 6000, "1080p60": 9000 }; if (map[e.target.value]) set("video_bitrate_kbps", map[e.target.value]); if (e.target.value === "1080p60") set("fps", 60); }}>
            <option>480p</option><option>720p</option><option>1080p</option><option>1080p60</option></Select></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Video bitrate (kbps)"><Input type="number" value={f.video_bitrate_kbps} onChange={(e) => set("video_bitrate_kbps", e.target.value)} /></Field>
            <Field label="Audio bitrate (kbps)"><Input type="number" value={f.audio_bitrate_kbps} onChange={(e) => set("audio_bitrate_kbps", e.target.value)} /></Field>
            <Field label="FPS"><Input type="number" value={f.fps} onChange={(e) => set("fps", e.target.value)} /></Field>
            <Field label="Encoder"><Select value={f.encoder} onChange={(e) => set("encoder", e.target.value)}><option>libx264</option><option>libx265</option><option>h264_nvenc</option></Select></Field>
          </div></div>}
        {step === 4 && <div className="space-y-3">
          <Field label="Fallback playlist (used if live input drops)"><Select value={f.fallback_playlist_id} onChange={(e) => set("fallback_playlist_id", e.target.value)}><option value="">None</option>{(playlists?.items || []).map((p: PlaylistDTO) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Input disconnect timeout (s)"><Input type="number" value={f.input_timeout_seconds} onChange={(e) => set("input_timeout_seconds", e.target.value)} /></Field>
            <Field label="Automatic recovery / restart"><Select value={String(f.auto_recover)} onChange={(e) => set("auto_recover", e.target.value === "true")}><option value="true">Enabled</option><option value="false">Disabled</option></Select></Field>
          </div>
          <div className="text-xs text-slate-400 rounded-xl bg-slate-50 dark:bg-slate-800 p-3">When the live heartbeat is missing past the timeout, the cloud switches to the fallback playlist and keeps your YouTube broadcast running, then switches back when input returns.</div></div>}
        {step === 5 && <div className="text-sm space-y-1.5">
          {[["Name", f.name], ["Destination", f.ingest_url], ["Stream key", f.stream_key ? "•••••••• (encrypted on save)" : "not provided"], ["Source", f.source_mode], ["Profile", `${f.profile} · ${f.video_bitrate_kbps}k · ${f.fps}fps · ${f.encoder}`], ["Fallback", f.fallback_playlist_id ? "configured" : "none"], ["Auto-recovery", f.auto_recover ? "on" : "off"]].map(([k, v]) => (
            <div key={k} className="flex justify-between rounded-lg bg-slate-50 dark:bg-slate-800 px-3 py-2"><span className="text-slate-400">{k}</span><b>{v}</b></div>))}
        </div>}
        <div className="flex justify-between mt-6">
          <Btn variant="ghost" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</Btn>
          {step < 5 ? <Btn disabled={step === 0 && !f.name.trim()} onClick={() => setStep(step + 1)}>Continue</Btn>
            : <Btn onClick={submit}><Play size={15} /> Start stream in cloud</Btn>}
        </div>
      </div>
    </div>
  );
}

/* ---------------- Media ---------------- */
export function MediaPage({ notify }: { notify: (m: string, ok?: boolean) => void }) {
  const { data, reload } = usePoll(() => api<any>("/media?limit=100"), 5000);
  const [q, setQ] = useState(""); const [drag, setDrag] = useState(false);
  const [progress, setProgress] = useState<Record<string, number>>({});
  const fileRef = useRef<HTMLInputElement>(null);
  const doUpload = async (files: FileList | File[]) => {
    for (const file of Array.from(files)) {
      try { setProgress((p) => ({ ...p, [file.name]: 0 }));
        const r = await uploadWithProgress(file, (pct) => setProgress((p) => ({ ...p, [file.name]: pct })));
        notify(`Uploaded ${r.original_filename} (${r.status})`); }
      catch (e: any) { notify(`${file.name}: ${e.message}`, false); }
      finally { setTimeout(() => setProgress((p) => { const n = { ...p }; delete n[file.name]; return n; }), 800); }
    }
    reload();
  };
  const items: MediaDTO[] = (data?.items || []).filter((m: MediaDTO) => m.name.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="space-y-4 fade-up">
      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[200px]"><Search size={16} className="absolute left-3 top-3 text-slate-400" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search media…" className="w-full rounded-xl border border-slate-200 dark:border-slate-700 dark:bg-slate-800 pl-9 pr-3 py-2.5 text-sm" /></div>
          <div className="text-sm text-slate-500">{fmtBytes(data?.storage_used_bytes || 0)} used</div>
          <Btn onClick={() => fileRef.current?.click()}><UploadCloud size={15} /> Upload video</Btn>
          <input ref={fileRef} type="file" accept=".mp4,.mov,.mkv,.webm,.avi,.m4v" multiple className="hidden" onChange={(e) => e.target.files && doUpload(e.target.files)} />
        </div>
        <div onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); doUpload(e.dataTransfer.files); }}
          className={`mt-4 rounded-2xl border-2 border-dashed p-8 text-center transition ${drag ? "border-brand-500 bg-brand-50" : "border-slate-200 dark:border-slate-700"}`}>
          <UploadCloud className="mx-auto text-slate-300" size={36} />
          <div className="font-semibold mt-2">Drop videos here</div>
          <div className="text-sm text-slate-400">MP4 · MOV · MKV · WebM — stored in cloud object storage, probed with FFprobe, ready for playlists.</div>
        </div>
        {Object.entries(progress).map(([n, p]) => <div key={n} className="mt-2"><div className="text-xs mb-1">{n} — {p}%</div><Bar pct={p} /></div>)}
      </Card>
      {items.length === 0 && <Empty title="No media yet" sub="Upload your first video above." />}
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
        {items.map((m) => (
          <Card key={m.id}>
            <div className="flex items-start justify-between">
              <div className="font-semibold truncate pr-2">{m.name}</div>
              <span className={`text-[10px] font-bold rounded-full px-2 py-0.5 ${m.status === "ready" ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-600"}`}>{m.status.toUpperCase()}</span>
            </div>
            <div className="text-xs text-slate-400 mt-1">{fmtBytes(m.size_bytes)} · {m.duration_seconds ? fmtDur(m.duration_seconds) : "—"} {m.width ? `· ${m.width}×${m.height}` : ""} {m.video_codec ? `· ${m.video_codec}` : ""}</div>
            {m.probe_error && <div className="text-xs text-red-500 mt-1 line-clamp-2">{m.probe_error}</div>}
            <div className="flex gap-1.5 mt-3">
              <Btn variant="ghost" onClick={async () => { try { await api(`/media/${m.id}`, { method: "DELETE" }); notify("Deleted"); reload(); } catch (e: any) { notify(e.message, false); } }}><Trash2 size={14} /> Delete</Btn>
            </div>
          </Card>))}
      </div>
    </div>
  );
}

/* ---------------- Playlists ---------------- */
export function PlaylistsPage({ notify }: { notify: (m: string, ok?: boolean) => void }) {
  const { data, reload } = usePoll(() => api<any>("/playlists"), 5000);
  const { data: media } = usePoll(() => api<any>("/media?status=ready&limit=200"), 10000);
  const [name, setName] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const [order, setOrder] = useState<string[]>([]);
  const playlists: PlaylistDTO[] = data?.items || [];
  const current = playlists.find((p) => p.id === sel) || null;
  useEffect(() => { if (current && !sel) setSel(current.id); }, [playlists.length]);
  useEffect(() => { if (current) setOrder(current.items.map((i) => i.media_id)); }, [sel]);
  const saveOrder = async () => {
    if (!current) return;
    try { await api(`/playlists/${current.id}/items`, { method: "PUT", body: JSON.stringify({ items: order.map((media_id) => ({ media_id })) }) });
      notify("Playlist saved — running streams hot-reload"); reload(); }
    catch (e: any) { notify(e.message, false); }
  };
  const move = (i: number, d: number) => { const n = [...order]; const j = i + d; if (j < 0 || j >= n.length) return; [n[i], n[j]] = [n[j], n[i]]; setOrder(n); };
  return (
    <div className="space-y-4 fade-up">
      <Card>
        <div className="flex gap-2"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="New playlist name (loops forever by default)" />
          <Btn onClick={async () => { if (!name.trim()) return; await api("/playlists", { method: "POST", body: JSON.stringify({ name, loop: true }) }); setName(""); reload(); notify("Playlist created"); }}><Plus size={15} /> Create</Btn></div>
      </Card>
      {playlists.length === 0 && <Empty title="No playlists" sub="Create one, add videos, and it will loop on air indefinitely." />}
      <div className="grid lg:grid-cols-5 gap-4">
        <div className="lg:col-span-2 space-y-2">
          {playlists.map((p) => (
            <button key={p.id} onClick={() => setSel(p.id)} className={`w-full text-left rounded-2xl border p-4 transition ${sel === p.id ? "border-brand-500 bg-brand-50 dark:bg-brand-600/10" : "border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900"}`}>
              <div className="flex items-center gap-2 font-semibold"><ListVideo size={16} className="text-brand-600" />{p.name}</div>
              <div className="text-xs text-slate-400 mt-1">{p.items.length} videos · {fmtDur(p.total_duration_seconds)} per loop · {p.loop ? "∞ loop" : "no loop"}{p.shuffle ? " · shuffle" : ""}</div>
            </button>))}
        </div>
        <Card className="lg:col-span-3">
          {!current ? <p className="text-sm text-slate-400">Select a playlist.</p> : <>
            <div className="flex items-center justify-between"><h3 className="font-bold">{current.name}</h3>
              <div className="flex gap-1.5"><Btn onClick={saveOrder}><Check size={14} /> Save order</Btn>
              <Btn variant="danger" onClick={async () => { await api(`/playlists/${current.id}`, { method: "DELETE" }); setSel(null); reload(); notify("Playlist deleted"); }}><Trash2 size={14} /></Btn></div></div>
            <div className="space-y-1.5 mt-4 max-h-80 overflow-auto">
              {order.map((mid, i) => { const m = (media?.items || []).find((x: MediaDTO) => x.id === mid); return (
                <div key={i} className="flex items-center gap-2 rounded-xl bg-slate-50 dark:bg-slate-800 px-3 py-2 text-sm">
                  <span className="font-mono text-slate-400 w-6">{i + 1}</span><span className="flex-1 truncate">{m?.original_filename || mid}</span>
                  <button onClick={() => move(i, -1)} className="p-1 hover:text-brand-600"><ChevronUp size={15} /></button>
                  <button onClick={() => move(i, 1)} className="p-1 hover:text-brand-600"><ChevronDown size={15} /></button>
                  <button onClick={() => setOrder(order.filter((_, j) => j !== i))} className="p-1 hover:text-red-500"><X size={15} /></button>
                </div>); })}
              {order.length === 0 && <p className="text-sm text-slate-400">Empty — add videos below.</p>}
            </div>
            <div className="mt-4">
              <div className="text-xs font-bold uppercase text-slate-400 mb-2">Add ready media</div>
              <div className="flex flex-wrap gap-1.5">{(media?.items || []).map((m: MediaDTO) => (
                <button key={m.id} onClick={() => setOrder([...order, m.id])} className="text-xs rounded-full bg-slate-100 dark:bg-slate-800 hover:bg-brand-100 px-2.5 py-1.5">+ {m.original_filename}</button>))}</div>
            </div>
          </>}
        </Card>
      </div>
    </div>
  );
}
