"use client";

import { useEffect, useState } from "react";
import { API_BASE } from "@/lib/api";

type Alert = {
  reference: string; buyer: string; time: string; channel: string;
  score: number; verified: boolean; verification_required: boolean;
  amount_inr: number | null; reasons: string[]; status: string | null;
  paid_samples?: number; median_inr?: number; attempts_2m?: number; failed_payments_10m?: number;
};

const sample: Alert[] = [{
  reference:"Example checkout",buyer:"Example buyer",time:"Demo",channel:"manual",score:65,
  verified:false,verification_required:true,amount_inr:3499,median_inr:799,paid_samples:6,
  attempts_2m:1,failed_payments_10m:0,status:"pending",reasons:["Amount above the usual purchase range"]
}];

export default function Security({demo,revision,signOut,openAudit}: {
  demo:boolean;revision:number;signOut:()=>void;openAudit:(id:string)=>void;
}) {
  const [events,setEvents] = useState<Alert[]|null>(demo ? sample : null);
  const [error,setError] = useState(false);
  const [onlyChecks,setOnlyChecks] = useState(false);
  const [attempt,retry] = useState(0);
  useEffect(()=>{
    if (demo) return;
    const controller = new AbortController();
    fetch(API_BASE+"/api/analytics/security", {credentials:"include",cache:"no-store",signal:controller.signal})
      .then(async response=>{
        if (response.status===401 || response.status===403) return signOut();
        if (!response.ok) throw Error();
        const data = await response.json();
        if (!controller.signal.aborted) { setEvents(data); setError(false); }
      }).catch(()=>{ if (!controller.signal.aborted) setError(true); });
    return ()=>controller.abort();
  },[demo,revision,signOut,attempt]);
  const rows = events?.filter(row=>!onlyChecks || row.verification_required);
  return <section className="frame py-6">
    <h1 className="text-2xl font-semibold">Security alerts</h1>
    <p className="caption mt-2">{demo ? "Example only. No buyer records are loaded." :
      "Latest 50 alerts from the past 30 days. Scores indicate review priority, not fraud probability."}</p>
    <div className="controls my-4">
      <label className="flex items-center gap-2"><input style={{minHeight:0}} type="checkbox" checked={onlyChecks} onChange={e=>setOnlyChecks(e.target.checked)}/> Verification requested</label>
      {!demo && <button onClick={()=>retry(n=>n+1)}>Refresh alerts</button>}
    </div>
    {error ? <p role="alert">Could not refresh alerts. Try again.</p> : !rows ? <p>Loading alerts…</p> :
    !rows.length ? <p>No matching alerts.</p> : rows.map(row=>
      <article key={row.reference} className="panel mb-3">
        <div className="flex flex-wrap justify-between gap-3">
          <h2>{row.reasons.join(" · ")}</h2>
          <strong>{row.verified ? "Verified" : row.verification_required ? "Verification requested" : "Notice"}</strong>
        </div>
        <p className="mt-2">{row.channel.toUpperCase()} {row.amount_inr != null && " · ₹"+row.amount_inr.toLocaleString("en-IN")}
          {row.score>0 && " · Score "+row.score+"/100"} {row.status && " · "+row.status}</p>
        {row.paid_samples != null && <p className="caption mt-2">
          {row.paid_samples} paid orders sampled {row.median_inr != null && " · Median ₹"+row.median_inr}
          {" · "}{row.attempts_2m} {row.attempts_2m===1 ? "attempt" : "attempts"} in 2 min · {row.failed_payments_10m} failed payments in 10 min
        </p>}
        <p className="caption mt-2 break-all">{demo ? "Demo" : new Date(row.time).toLocaleString()} · {row.reference}</p>
        {!demo && <div className="controls mt-3"><button onClick={()=>openAudit(row.buyer)}>Inspect buyer audit trail</button></div>}
      </article>)}
  </section>;
}
