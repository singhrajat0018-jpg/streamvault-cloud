import React, { useState } from "react";
import { Plus, Trash2, Camera, Monitor, Mic, Server, Cpu, HardDrive, Activity, KeyRound, ShieldCheck, Globe } from "lucide-react";
import { api, getBase, setBase, fmtBytes } from "../services/api";
import { Card, Btn, Field, Input, Select, Bar, Empty, Stat } from "../components/ui";

function usePollSimple(path: string, ms = 4000): any { /* tiny polling hook */
  const [data, setData] = React.useState<any>(null);
  React.useEffect(() => {
    let live = true;
    const load = () => api(path).then((d) => { if (live) setData(d); }).catch(() => {});
    load(); const t = setInterval(load, ms); return () => { live = false; clearInterval(t); };
  }, [path, ms]);
  return data;
}

/* ---------------- Live Inputs ---------------- */
export function InputsPage({ notify }: { notify: (m: string, ok?: boolean) => void }) {
  const data = usePollSimple("/inputs", 3000);
  const [name, setName] = useState(""); const [kind, setKind] = useState("local_bridge");
  const [tokenOnce, setTokenOnce] = useState("");
  const items = data?.items || [];
  return (
    <div className="space-y-4 fade-up">
      <Card>
        <h3 className="font-bold mb-1">Register a live source</h3>
        <p className="text-sm text-slate-400 mb-3">Local camera/mic/screen uses the <b>source bridge</b> on that PC (see <code>streaming/source_bridge</code>). It cannot keep sending after that PC shuts down — configure a fallback playlist on the stream for that case. External encoders push RTMP directly to the cloud input gateway.</p>
        <div className="grid md:grid-cols-4 gap-2">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Studio camera" />
          <Select value={kind} onChange={(e) => setKind(e.target.value)}><option value="local_bridge">Local bridge (camera/mic/screen)</option><option value="rtmp">External RTMP encoder</option><option value="rtmp_s">External RTMPS</option></Select>
          <Input placeholder="Ingest URL (cloud gateway)" id="ingesturl" />
          <Btn onClick={async () => { try { const ingest = (document.getElementById("ingesturl") as HTMLInputElement)?.value || "";
            const r = await api<any>("/inputs", { method: "POST", body: JSON.stringify({ name: name || "Live input", kind, ingest_url: ingest }) });
            setTokenOnce(r.bridge_token || ""); notify("Live input registered"); } catch (e: any) { notify(e.message, false); } }}><Plus size={15} /> Register</Btn>
        </div>
        {tokenOnce && <div className="mt-3 rounded-xl bg-amber-50 text-amber-800 text-xs p-3 break-all"><b>Bridge token (shown once):</b> {tokenOnce}<br />Run: <code>python -m bridge --url &lt;cloud-api&gt; --input-id &lt;id&gt; --token &lt;token&gt; --kind camera</code></div>}
      </Card>
      {items.length === 0 && <Empty title="No live inputs" sub="Register one above, then assign it in the stream wizard." />}
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
        {items.map((i: any) => (
          <Card key={i.id}>
            <div className="flex items-center gap-2">{kindIcon(i.kind)}<div className="font-semibold flex-1 truncate">{i.name}</div>
              <span className={`text-[10px] font-bold rounded-full px-2 py-0.5 ${i.status === "connected" ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500"}`}>{i.status.toUpperCase()}</span></div>
            <div className="text-xs text-slate-400 mt-2 space-y-0.5">
              <div>Kind: {i.kind}</div><div>Quality: {i.quality || "—"}</div>
              <div>Last heartbeat: {i.last_heartbeat_at ? `${Math.round(i.heartbeat_age_seconds)}s ago` : "never"}</div>
              {i.ingest_url && <div className="truncate">Push to: {i.ingest_url}</div>}
            </div>
          </Card>))}
      </div>
    </div>
  );
}
const kindIcon = (k: string) => k.includes("rtmp") ? <Monitor size={17} className="text-brand-600" /> : <><Camera size={17} className="text-brand-600" /></>;

/* ---------------- Scheduler ---------------- */
export function SchedulerPage({ notify }: { notify: (m: string, ok?: boolean) => void }) {
  const data = usePollSimple("/schedules", 5000);
  const streams = usePollSimple("/streams?limit=100", 10000);
  const playlists = usePollSimple("/playlists", 10000);
  const [f, setF] = useState<any>({ stream_id: "", action: "start", recurrence: "once", run_at: "", time_of_day: "09:00", weekday: 0, playlist_id: "", name: "" });
  const set = (k: string, v: any) => setF((p: any) => ({ ...p, [k]: v }));
  const items = data?.items || [];
  return (
    <div className="space-y-4 fade-up">
      <Card>
        <h3 className="font-bold">New schedule</h3>
        <p className="text-sm text-slate-400 mb-3">Persisted server-side — runs even with this app closed.</p>
        <div className="grid md:grid-cols-3 gap-2">
          <Select value={f.stream_id} onChange={(e) => set("stream_id", e.target.value)}><option value="">Select stream…</option>{(streams?.items || []).map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</Select>
          <Select value={f.action} onChange={(e) => set("action", e.target.value)}><option value="start">Start stream</option><option value="stop">Stop stream</option><option value="activate_playlist">Activate playlist</option></Select>
          <Select value={f.recurrence} onChange={(e) => set("recurrence", e.target.value)}><option value="once">Once</option><option value="daily">Daily</option><option value="weekly">Weekly</option></Select>
          {f.recurrence === "once" && <Input type="datetime-local" value={f.run_at} onChange={(e) => set("run_at", e.target.value)} />}
          {f.recurrence !== "once" && <><Input type="time" value={f.time_of_day} onChange={(e) => set("time_of_day", e.target.value)} />
            {f.recurrence === "weekly" && <Select value={f.weekday} onChange={(e) => set("weekday", Number(e.target.value))}>{["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map((d, i) => <option key={d} value={i}>{d}</option>)}</Select>}</>}
          {f.action === "activate_playlist" && <Select value={f.playlist_id} onChange={(e) => set("playlist_id", e.target.value)}><option value="">Select playlist…</option>{(playlists?.items || []).map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select>}
          <Btn onClick={async () => { try { if (!f.stream_id) throw new Error("select a stream");
            await api("/schedules", { method: "POST", body: JSON.stringify({ ...f, run_at: f.run_at ? new Date(f.run_at).toISOString() : undefined }) });
            notify("Schedule saved"); } catch (e: any) { notify(e.message, false); } }}><Plus size={15} /> Add schedule</Btn>
        </div>
      </Card>
      {items.length === 0 && <Empty title="No schedules" sub="Schedule a daily start or a one-time playlist activation." />}
      <div className="space-y-2">{items.map((s: any) => (
        <Card key={s.id} className="!py-3 flex items-center gap-3">
          <div className="flex-1"><div className="font-medium">{s.name || s.action}</div>
            <div className="text-xs text-slate-400">{s.action} · {s.recurrence} · next: {s.next_run_at ? new Date(s.next_run_at).toLocaleString() : "—"} {s.enabled ? "" : "· disabled"}</div></div>
          <Btn variant="danger" onClick={async () => { await api(`/schedules/${s.id}`, { method: "DELETE" }); notify("Schedule deleted"); }}><Trash2 size={14} /></Btn>
        </Card>))}
      </div>
    </div>
  );
}

/* ---------------- Analytics ---------------- */
export function AnalyticsPage() {
  const data = usePollSimple("/monitoring/analytics", 5000);
  const logs = usePollSimple("/monitoring/logs?limit=60", 5000);
  const [lvl, setLvl] = useState("");
  if (!data) return <Empty title="Loading analytics…" sub="" />;
  const total = Math.max(1, (Object.values(data.by_state || {}) as number[]).reduce((a: number, b: number) => a + b, 0));
  return (
    <div className="space-y-4 fade-up">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat label="Streams" value={String(data.total_streams)} />
        <Stat label="Media files" value={String(data.media_count)} />
        <Stat label="Storage used" value={fmtBytes(data.storage_used_bytes)} />
        <Stat label="Error events (recent)" value={String(data.total_errors)} accent="text-red-500" />
      </div>
      <div className="grid lg:grid-cols-2 gap-4">
        <Card><h3 className="font-bold mb-3">Streams by state</h3>
          {Object.entries(data.by_state || {}).map(([k, v]: any) => (
            <div key={k} className="mb-2"><div className="flex justify-between text-xs mb-1"><span className="font-semibold">{k}</span><span>{v}</span></div><Bar pct={(v / total) * 100} /></div>))}
          {!Object.keys(data.by_state || {}).length && <p className="text-sm text-slate-400">No streams yet.</p>}
        </Card>
        <Card>
          <div className="flex items-center justify-between mb-3"><h3 className="font-bold">Operational log</h3>
            <Select value={lvl} onChange={(e) => setLvl(e.target.value)} ><option value="">All levels</option><option>info</option><option>warning</option><option>error</option><option>system</option><option>streaming</option></Select></div>
          <div className="space-y-1.5 max-h-80 overflow-auto">
            {(logs?.items || []).filter((l: any) => !lvl || l.level === lvl).map((l: any) => (
              <div key={l.id} className="text-xs rounded-lg bg-slate-50 dark:bg-slate-800 px-3 py-1.5"><b className={l.level === "error" ? "text-red-500" : ""}>{l.level}</b> · {l.kind} — {l.message}</div>))}
          </div>
        </Card>
      </div>
    </div>
  );
}

/* ---------------- Cloud Infrastructure ---------------- */
export function CloudPage() {
  const data = usePollSimple("/monitoring/workers", 3000);
  const data2 = usePollSimple("/monitoring/overview", 5000);
  if (!data) return <Empty title="Loading cloud…" sub="" />;
  return (
    <div className="space-y-4 fade-up">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat label="Provider" value={data.provider} sub={data.ffmpeg_version} />
        <Stat label="Concurrency cap" value={`${data.capacity?.max_streams ?? "—"} streams`} sub="plan-enforced server-side" />
        <Stat label="FFmpeg" value={data.fake_ffmpeg ? "stub (dev)" : data.ffmpeg_available ? "ready" : "missing"} sub={data.fake_ffmpeg ? "set STREAMVAULT_FAKE_FFMPEG=0 with real ffmpeg" : "worker image"} />
        <Stat label="Live egress now" value={data2?.current_bitrate_kbps ? `${Math.round(data2.current_bitrate_kbps)} kbps` : "0 kbps"} sub="1080p ≈ 1.95 TB/mo per stream" />
      </div>
      <Card>
        <h3 className="font-bold mb-3 flex items-center gap-2"><Server size={17} /> Workers</h3>
        <div className="space-y-2">
          {(data.items || []).map((w: any) => (
            <div key={w.id} className="flex flex-wrap items-center gap-3 rounded-xl bg-slate-50 dark:bg-slate-800 px-3 py-2.5 text-sm">
              <Activity size={15} className={w.status === "LIVE" ? "text-emerald-500" : "text-slate-400"} />
              <span className="font-medium">{w.worker_host}</span><span className="text-xs font-bold">{w.status}</span>
              <span className="text-xs text-slate-400">pid {w.pid || "—"} · {w.resolution || "—"} · {Math.round(w.bitrate_kbps)} kbps · {w.fps_actual} fps · restarts {w.restart_count}</span>
              <span className="text-xs text-slate-400 ml-auto">heartbeat {w.last_heartbeat_at ? new Date(w.last_heartbeat_at).toLocaleTimeString() : "—"}</span>
            </div>))}
          {!(data.items || []).length && <p className="text-sm text-slate-400">No workers have registered yet. Start a stream to spawn one.</p>}
        </div>
        <div className="mt-4 text-xs text-slate-400 flex gap-4"><span className="flex items-center gap-1"><Cpu size={13} /> CPU/memory are reported by the host agent in production; bitrate/fps/frames above are live from FFmpeg stats.</span><span className="flex items-center gap-1"><HardDrive size={13} /> {fmtBytes(data2?.storage_used_bytes || 0)} object storage</span></div>
      </Card>
    </div>
  );
}

/* ---------------- Settings ---------------- */
export function SettingsPage({ dark, setDark, notify, onReloadBase }: { dark: boolean; setDark: (b: boolean) => void; notify: (m: string, ok?: boolean) => void; onReloadBase: () => void }) {
  const [base, setBaseLocal] = useState(getBase());
  const yt = usePollSimple("/integrations/youtube/status", 30000);
  return (
    <div className="grid lg:grid-cols-2 gap-4 fade-up">
      <Card className="space-y-3">
        <h3 className="font-bold flex items-center gap-2"><Globe size={17} /> Cloud API</h3>
        <Field label="API base URL" hint="Local dev: http://127.0.0.1:8000 · Production: your https:// cloud host. The desktop never encodes — all streaming runs in the cloud.">
          <Input value={base} onChange={(e) => setBaseLocal(e.target.value)} /></Field>
        <Btn onClick={() => { setBase(base); onReloadBase(); notify("API URL saved — reconnecting"); }}>Save & reconnect</Btn>
        <Field label="Appearance"><Select value={dark ? "dark" : "light"} onChange={(e) => setDark(e.target.value === "dark")}><option value="light">Light</option><option value="dark">Dark</option></Select></Field>
      </Card>
      <Card className="space-y-3">
        <h3 className="font-bold flex items-center gap-2"><ShieldCheck size={17} /> Security & YouTube</h3>
        <div className="text-sm space-y-1.5 text-slate-500">
          <div className="flex gap-2"><KeyRound size={15} /> Stream keys are encrypted at rest, write-only, and never logged.</div>
          <div className="flex gap-2"><ShieldCheck size={15} /> Passwords: PBKDF2 · Sessions: JWT · WS: authenticated.</div>
        </div>
        <div className="rounded-xl bg-slate-50 dark:bg-slate-800 p-3 text-sm">
          <b>YouTube:</b> {yt?.mode === "oauth" ? "OAuth configured" : "Manual RTMPS mode"}<div className="text-xs text-slate-400 mt-1">{yt?.note}</div>
        </div>
        <div className="text-xs text-slate-400">Plan limits (concurrent streams, resolution, bitrate, storage, upload size) are enforced by the server — see <code>docs/ARCHITECTURE.md</code> for egress cost math before scaling.</div>
      </Card>
    </div>
  );
}
