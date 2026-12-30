"use client";

import { useCallback, useEffect, useState } from "react";
import { createDemo, type Demo } from "@/lib/demo";
import Analytics from "./analytics";
import Security from "./security";
import { API_BASE, fetchAuditTrail, fetchSessions, SignedOut, staffAccount, type AuditEvent, type SessionSummary } from "@/lib/api";
import { describeEvent, type Tone } from "@/lib/auditLabels";

function toDate(iso: string): Date {
  // SQLite timestamps come back without a timezone suffix but are UTC.
  const hasTz = /Z|[+-]\d\d:\d\d$/.test(iso);
  return new Date(hasTz ? iso : `${iso}Z`);
}

function formatTime(iso: string): string {
  return toDate(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatRelative(iso: string): string {
  const seconds = Math.max(0, Math.floor((Date.now() - toDate(iso).getTime()) / 1000));
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ago`;
}

const toneClasses: Record<Tone, { dot: string; bg: string; border: string; text: string }> = {
  neutral: { dot: "bg-muted", bg: "bg-card", border: "border-border", text: "text-muted" },
  info: { dot: "bg-info", bg: "bg-info-bg", border: "border-info-border", text: "text-info" },
  success: { dot: "bg-success", bg: "bg-success-bg", border: "border-success-border", text: "text-success" },
  warning: { dot: "bg-warning", bg: "bg-warning-bg", border: "border-warning-border", text: "text-warning" },
  danger: { dot: "bg-danger", bg: "bg-danger-bg", border: "border-danger-border", text: "text-danger" },
};

function TimelineRow({ event }: { event: AuditEvent }) {
  const [showRaw, setShowRaw] = useState(false);
  const { title, tone } = describeEvent(event);
  const c = toneClasses[tone];

  return (
    <li className="relative pl-8">
      <span className={`absolute left-0 top-1.5 h-3 w-3 rounded-full ring-4 ring-background ${c.dot}`} />
      <div className={`rounded-lg border ${c.border} ${c.bg} px-3.5 py-2.5`}>
        <div className="flex items-start justify-between gap-3">
          <p className={`text-sm ${c.text} font-medium leading-snug`}>{title}</p>
          <time className="shrink-0 text-xs text-muted tabular-nums">{formatTime(event.created_at)}</time>
        </div>
        <button
          onClick={() => setShowRaw((v) => !v)}
          className="mt-1 text-xs text-muted hover:text-foreground underline decoration-dotted underline-offset-2 cursor-pointer"
        >
          {showRaw ? "hide raw event" : "view raw event"}
        </button>
        {showRaw && (
          <pre className="mt-2 overflow-x-auto rounded-md bg-black/5 dark:bg-white/5 p-2 text-[11px] leading-relaxed text-muted">
            {JSON.stringify({ event_type: event.event_type, detail: event.detail }, null, 2)}
          </pre>
        )}
      </div>
    </li>
  );
}

export default function DashboardPage() {
  const [demo,setDemo] = useState<Demo|null>(null);
  const [email, setEmail] = useState<string | null>(null);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");
  const signOut = useCallback(() => setEmail(null), []);
  useEffect(() => {
    let active = true;
    if (new URLSearchParams(window.location.search).get("demo")==="1") {
      Promise.resolve().then(()=>{if(active) setDemo(createDemo(Date.now(),0));});
      return ()=>{active=false;};
    }
    staffAccount("me").then(data => { if (active) setEmail(data.email); })
      .catch(() => {}).finally(() => { if (active) setPending(false); });
    return () => { active = false; };
  }, []);
  if (demo) return <Dashboard email="Sample data" demo={demo} signOut={signOut}
    simulate={()=>setDemo(createDemo(Date.now(),demo.simulations+1))}/>;
  if (email) return <Dashboard email={email} signOut={signOut} />;
  return <main className="grid min-h-screen place-items-center p-6">
    <form className="w-full max-w-sm space-y-5 rounded-xl border border-border bg-card p-7" onSubmit={async event => {
      event.preventDefault();
      const fields = Object.fromEntries(new FormData(event.currentTarget));
      setPending(true);
      setError("");
      try { setEmail((await staffAccount("login", fields)).email); }
      catch (e) { setError(e instanceof Error ? e.message : "Sign-in failed."); }
      finally { setPending(false); }
    }}>
      <a href={API_BASE ? API_BASE + "/test/home.html" : "/"} className="block text-sm underline">← PayPilot home</a>
      <h1 className="text-xl font-semibold">Merchant sign in</h1>
      <label className="block">Email<input className="mt-1 w-full rounded border p-2" type="email" name="email" autoComplete="email" required /></label>
      <label className="block">Password<input className="mt-1 w-full rounded border p-2" type="password" name="password" autoComplete="current-password" required /></label>
      {error && <p role="alert" className="text-danger">{error}</p>}
      <button disabled={pending} className="w-full rounded bg-blue-700 py-2 text-white disabled:opacity-50">Sign in</button>
      <a className="block rounded border border-border p-2 text-center font-medium" href="?demo=1">Explore demo without signing in →</a>
    </form>
  </main>;
}

function Dashboard({email, signOut, demo, simulate}: {email: string; demo?:Demo; simulate?:()=>void; signOut: () => void}) {
  const [mode,setMode] = useState("Overview");
  const [selected,setSelected] = useState<string | null>(null);
  const [connection,setConnection] = useState("Connecting");
  const [revision,refresh] = useState(0);
  const [error,setError] = useState("");
  useEffect(() => {
    if (demo) return;
    const source = new EventSource(API_BASE + "/api/analytics/stream", {withCredentials:true});
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    source.addEventListener("refresh", () => {
      setConnection("Live");
      if (!timer) timer = setTimeout(() => {
        timer = undefined;
        refresh(n => n+1);
      },180);
    });
    source.addEventListener("signed-out", () => { source.close(); signOut(); });
    source.onerror = () => {
      if (!active) return;
      setConnection("Reconnecting");
      // EventSource hides HTTP status codes. Revalidate the staff session separately.
      fetch(API_BASE+"/api/auth/staff/me", {credentials:"include",cache:"no-store"}).then(r => {
        if (!active) return;
        if (r.status === 401 || r.status === 403) signOut();
        else if (source.readyState === EventSource.CLOSED) setConnection("Offline");
      }).catch(() => {});
    };
    return () => { active=false; source.close(); clearTimeout(timer); };
  }, [signOut,demo]);
  return <div className="merchant">
    <header className="mast"><div className="frame">
      <a href={API_BASE ? API_BASE + "/test/home.html" : "/"} aria-label="PayPilot home" className="brand"><svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true">
        <path fill="#89e2ce" d="M2 5h28l-3 6H0zm5 9h16l-3 6H4zm5 9h6l-3 6H9z"/>
      </svg>PayPilot</a>
      <nav>{["Overview","Audit trail","Security"].map(m=><button key={m} aria-pressed={mode===m} onClick={()=>setMode(m)}>{m}</button>)}</nav>
      <span className={connection==="Live"?"signal online":"signal"} role="status">{demo?"Demo":connection}</span>
      <span className="mail">{email}</span>
      {demo?<a className="exit" href={API_BASE ? API_BASE + "/test/home.html" : "/"}>Exit demo</a>:<button className="exit" onClick={async () => {
        try { await staffAccount("logout"); signOut(); }
        catch { setError("Sign out failed. Please try again."); }
      }}>Sign out</button>}
    </div></header>
    {demo && <div className="frame demo-tools">
      <span aria-live="polite">{demo.simulations ?
        "Simulated sales today · "+demo.simulations+" × ₹999" : "Explore sample orders and audit events."} No real payments.</span>
      <div className="controls"><button onClick={()=>{simulate?.();setMode("Overview");setSelected(null);}}>Simulate ₹999 sale</button>
      <a href={API_BASE ? "/" : "/merchant"}>Staff sign in</a></div>
    </div>}
    {error && <p role="alert">{error}</p>}
    {connection!=="Live" && connection!=="Connecting" && <p className="frame notice">Updates paused. Displayed data may be stale. <button onClick={()=>location.reload()}>Reconnect</button></p>}
    <div className="frame" hidden={mode!=="Overview"}>
      <Analytics key={demo?.simulations} demo={demo} revision={revision} signOut={signOut} openAudit={id=>{setSelected(id);setMode("Audit trail");}}/>
    </div>
    {mode==="Audit trail" && <Audit demo={demo} revision={revision} selected={selected} setSelected={setSelected} signOut={signOut}/>}
    {mode==="Security" && <Security demo={!!demo} revision={revision} signOut={signOut}
      openAudit={id=>{setSelected(id);setMode("Audit trail");}}/>}
  </div>;
}

function Audit({revision, selected, setSelected, signOut, demo}: {
  demo?:Demo;
  revision:number; selected:string|null; setSelected:(id:string)=>void; signOut:()=>void;
}) {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [showAll, setShowAll] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active=true;
    (demo?Promise.resolve(demo.sessions):fetchSessions()).then(data=>{
      if (!active) return;
      setSessions(data);
      if (!selected && data.length) setSelected(data[0].session_id);
    }).catch(e=>{
      if (!active) return;
      if (e instanceof SignedOut) signOut();
      else setError("Could not load sessions.");
    });
    return ()=>{active=false;};
  }, [revision, selected, setSelected, signOut, demo]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    const load = async () => {
      try {
        const data = demo ? {events:demo.trails.get(selected) ?? []} : await fetchAuditTrail(selected);
        if (!cancelled) { setEvents(data.events); setError(null); }
      } catch (e) {
        if (!cancelled && e instanceof SignedOut) signOut();
        else if (!cancelled) setError("Could not refresh the audit trail.");
      }
    };
    load();
    return () => { cancelled = true; };
  }, [revision, selected, signOut, demo]);

  const visibleEvents = showAll ? events : events.filter((e) => describeEvent(e).curated);

  return (
    <div className="frame report">
      <h1>Audit trail</h1>
      <p className="caption">All recorded activity by buyer session · Local time</p>

      {error && (
        <div className="mx-6 mt-4 rounded-lg border border-danger-border bg-danger-bg px-4 py-2.5 text-sm text-danger">
          {error}
        </div>
      )}

      <div className="panel audit flex overflow-hidden">
        <aside className="w-72 shrink-0 border-r border-border overflow-y-auto">
          {sessions.length === 0 && !error && (
            <p className="px-4 py-6 text-sm text-muted">No sessions yet — start a conversation with the buyer agent.</p>
          )}
          <ul>
            {sessions.map((s) => (
              <li key={s.session_id}>
                <button
                  onClick={() => {if(selected!==s.session_id){setSelected(s.session_id);setEvents([]);}}}
                  className={`w-full text-left px-4 py-3 border-b border-border transition-colors cursor-pointer ${
                    selected === s.session_id ? "bg-accent/10" : "hover:bg-black/2 dark:hover:bg-white/3"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-medium font-mono">{s.session_id.slice(0, 8)}</span>
                    <span className="text-xs text-muted">{s.event_count} events</span>
                  </div>
                  <span className="text-xs text-muted">{formatRelative(s.last_event_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        </aside>

        <main className="flex-1 overflow-y-auto px-6 py-5">
          {selected ? (
            <>
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-sm font-medium text-muted font-mono">session {selected.slice(0, 8)}</h2>
                <label className="flex items-center gap-1.5 text-xs text-muted cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={showAll}
                    onChange={(e) => setShowAll(e.target.checked)}
                    className="accent-accent"
                  />
                  show all raw events
                </label>
              </div>
              {visibleEvents.length === 0 ? (
                <p className="text-sm text-muted">No events yet.</p>
              ) : (
                <ul className="relative space-y-3 border-l border-border ml-1.5">
                  {visibleEvents.map((e) => (
                    <TimelineRow key={e.id} event={e} />
                  ))}
                </ul>
              )}
            </>
          ) : (
            <p className="text-sm text-muted">Select a session to view its audit trail.</p>
          )}
        </main>
      </div>
    </div>
  );
}
