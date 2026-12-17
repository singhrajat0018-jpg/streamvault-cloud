import React, { useEffect, useRef, useState } from "react";
import { LayoutDashboard, Radio, FolderOpen, ListVideo, Video, CalendarClock, BarChart3, Server, Settings, LogOut, Vault, CheckCircle2, XCircle } from "lucide-react";
import { api, getToken, setToken, wsUrl } from "./services/api";
import { Btn, Input, Field } from "./components/ui";
import { OverviewPage, StreamsPage, MediaPage, PlaylistsPage } from "./pages/Core";
import { InputsPage, SchedulerPage, AnalyticsPage, CloudPage, SettingsPage } from "./pages/Ops";
import type { Page } from "./types";

const NAV: { id: Page; label: string; icon: any }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "streams", label: "Live Streams", icon: Radio },
  { id: "media", label: "Media Library", icon: FolderOpen },
  { id: "playlists", label: "Playlists", icon: ListVideo },
  { id: "inputs", label: "Live Inputs", icon: Video },
  { id: "scheduler", label: "Scheduler", icon: CalendarClock },
  { id: "analytics", label: "Analytics", icon: BarChart3 },
  { id: "cloud", label: "Cloud Infrastructure", icon: Server },
  { id: "settings", label: "Settings", icon: Settings },
];

export default function App() {
  const [token, setTokState] = useState(getToken());
  const [page, setPage] = useState<Page>("overview");
  const [toast, setToast] = useState<{ msg: string; ok: boolean } | null>(null);
  const [dark, setDark] = useState(localStorage.getItem("sv_dark") === "1");
  const [wsLive, setWsLive] = useState(false);
  const toastTimer = useRef<any>(null);

  const notify = (msg: string, ok = true) => {
    setToast({ msg, ok }); clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 4200);
  };

  useEffect(() => { document.documentElement.classList.toggle("dark", dark); localStorage.setItem("sv_dark", dark ? "1" : "0"); }, [dark]);

  // Real-time WebSocket (system channel) — reconnects automatically.
  useEffect(() => {
    if (!token) return;
    let ws: WebSocket | null = null; let closed = false; let retry: any;
    const connect = () => {
      try {
        ws = new WebSocket(wsUrl("/ws/system"));
        ws.onopen = () => setWsLive(true);
        ws.onmessage = (ev) => { try { const d = JSON.parse(ev.data); if (d.type === "metrics" || d.type === "stream_event") setWsLive(true); } catch {} };
        ws.onclose = () => { setWsLive(false); if (!closed) retry = setTimeout(connect, 3000); };
        ws.onerror = () => { try { ws?.close(); } catch {} };
      } catch { retry = setTimeout(connect, 3000); }
    };
    connect();
    return () => { closed = true; clearTimeout(retry); try { ws?.close(); } catch {} };
  }, [token]);

  if (!token) return <Login onLogin={(t) => { setToken(t); setTokState(t); }} notify={notify} toast={toast} />;

  return (
    <div className="min-h-screen flex">
      <aside className="w-64 shrink-0 bg-white dark:bg-slate-900 border-r border-slate-200 dark:border-slate-800 flex flex-col sticky top-0 h-screen">
        <div className="p-5 flex items-center gap-2.5 border-b border-slate-100 dark:border-slate-800">
          <div className="w-9 h-9 rounded-xl bg-brand-600 text-white flex items-center justify-center"><Vault size={19} /></div>
          <div><div className="font-extrabold tracking-tight leading-none">STREAMVAULT</div><div className="text-[10px] font-bold tracking-widest text-slate-400">CLOUD · 24/7</div></div>
        </div>
        <nav className="p-3 space-y-1 flex-1 overflow-auto">
          {NAV.map((n) => (
            <button key={n.id} onClick={() => setPage(n.id)} className={`w-full flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition ${page === n.id ? "bg-brand-600 text-white shadow-sm" : "text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"}`}>
              <n.icon size={17} /> {n.label}
            </button>))}
        </nav>
        <div className="p-4 border-t border-slate-100 dark:border-slate-800 text-xs text-slate-400 space-y-2">
          <div className="flex items-center gap-2"><span className={`w-2 h-2 rounded-full ${wsLive ? "bg-emerald-500" : "bg-slate-300"}`} /> {wsLive ? "Real-time updates connected" : "Real-time channel reconnecting…"}</div>
          <button onClick={async () => { try { await api("/auth/logout", { method: "POST" }); } catch {} setToken(""); setTokState(""); }} className="flex items-center gap-1.5 hover:text-red-500 font-medium"><LogOut size={14} /> Sign out</button>
        </div>
      </aside>
      <main className="flex-1 min-w-0 p-6 lg:p-8" key={`${page}-${token ? "in" : "out"}`}>
        <header className="flex items-end justify-between mb-6">
          <div><h1 className="text-2xl font-extrabold tracking-tight">{NAV.find((n) => n.id === page)?.label}</h1>
            <p className="text-sm text-slate-400">Streaming runs in the cloud — this console is control only.</p></div>
        </header>
        {page === "overview" && <OverviewPage go={setPage} />}
        {page === "streams" && <StreamsPage notify={notify} />}
        {page === "media" && <MediaPage notify={notify} />}
        {page === "playlists" && <PlaylistsPage notify={notify} />}
        {page === "inputs" && <InputsPage notify={notify} />}
        {page === "scheduler" && <SchedulerPage notify={notify} />}
        {page === "analytics" && <AnalyticsPage />}
        {page === "cloud" && <CloudPage />}
        {page === "settings" && <SettingsPage dark={dark} setDark={setDark} notify={notify} onReloadBase={() => window.location.reload()} />}
      </main>
      {toast && (
        <div className={`fixed bottom-5 right-5 z-[60] flex items-center gap-2 rounded-2xl px-4 py-3 shadow-2xl text-sm font-medium ${toast.ok ? "bg-slate-900 text-white" : "bg-red-600 text-white"} fade-up`}>
          {toast.ok ? <CheckCircle2 size={17} className="text-emerald-400" /> : <XCircle size={17} />} {toast.msg}
        </div>)}
    </div>
  );
}

function Login({ onLogin, notify, toast }: { onLogin: (t: string) => void; notify: (m: string, ok?: boolean) => void; toast: any }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState(""); const [pw, setPw] = useState(""); const [name, setName] = useState("");
  const submit = async () => {
    try {
      const path = mode === "login" ? "/auth/login" : "/auth/register";
      const body = mode === "login" ? { email, password: pw } : { email, password: pw, display_name: name };
      const r = await api<any>(path, { method: "POST", body: JSON.stringify(body) });
      onLogin(r.access_token);
    } catch (e: any) { notify(e.message || "Could not reach the cloud API — check Settings/API URL after login, or start the backend.", false); }
  };
  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-50 via-brand-50 to-slate-100 dark:from-slate-950 dark:to-slate-900 p-4">
      <div className="w-full max-w-md fade-up">
        <div className="flex items-center gap-3 justify-center mb-6">
          <div className="w-11 h-11 rounded-2xl bg-brand-600 text-white flex items-center justify-center shadow-lg"><Vault size={22} /></div>
          <div><div className="text-xl font-extrabold tracking-tight">STREAMVAULT CLOUD</div><div className="text-xs text-slate-400">24/7 automated live streaming</div></div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-3xl shadow-card border border-slate-200/70 dark:border-slate-800 p-6 space-y-3">
          <div className="grid grid-cols-2 gap-1 rounded-xl bg-slate-100 dark:bg-slate-800 p-1">
            {(["login", "register"] as const).map((m) => <button key={m} onClick={() => setMode(m)} className={`rounded-lg py-2 text-sm font-semibold capitalize ${mode === m ? "bg-white dark:bg-slate-900 shadow" : "text-slate-400"}`}>{m === "login" ? "Sign in" : "Create account"}</button>)}
          </div>
          {mode === "register" && <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Your name" /></Field>}
          <Field label="Email"><Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" /></Field>
          <Field label="Password" hint="Minimum 8 characters."><Input type="password" value={pw} onChange={(e) => setPw(e.target.value)} onKeyDown={(e) => e.key === "Enter" && submit()} placeholder="••••••••" /></Field>
          <Btn onClick={submit}>{mode === "login" ? "Sign in" : "Create account"}</Btn>
          <p className="text-xs text-slate-400 text-center">Broadcasts run on cloud workers — closing this app never stops a stream.</p>
        </div>
        {toast && <div className="mt-3 rounded-xl bg-red-50 text-red-700 text-sm px-4 py-2.5 text-center">{toast.msg}</div>}
      </div>
    </div>
  );
}
