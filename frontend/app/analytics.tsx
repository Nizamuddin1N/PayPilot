"use client";

import { useEffect, useState } from "react";
import type { Demo } from "@/lib/demo";
import { API_BASE } from "@/lib/api";

type Day = {day:string; revenue:number};
type Transaction = {
  id:string; provider_id:string|null; payment_id:string|null; created:string;
  amount:number; status:string; source:string; review:boolean; session:string;
};
type Report = {
  orders:number; revenue:number; paid:number; failed:number; ai:number; blocked:number;
  average:number|null; conversion:number|null; days:Day[];
  top:{id:string; name:string; count:number}[];
  low:{id:string; name:string; available:number}[];
  transactions:Transaction[]; matches:number; page:number; next_expiry_ms:number|null;
};
function money(n:number) {
  return "₹" + n.toLocaleString("en-IN",{maximumFractionDigits:2});
}
function dateLabel(day:string) {
  return new Date(day).toLocaleDateString("en-GB",{day:"numeric",month:"short",timeZone:"UTC"});
}
function range(n:number) {
  const end=new Date();
  const start=new Date(end.getTime()-(n-1)*86400000);
  return {start:start.toISOString().slice(0,10),end:end.toISOString().slice(0,10)};
}

function Chart({days}:{days:Day[]}) {
  const [index,focus]=useState<number|null>(null);
  const max=Math.max(...days.map(d=>d.revenue));
  const ceiling=Math.ceil(max/4)*4 || 4;
  const active=index===null?null:days[index];
  const labels=Array.from({length:Math.min(days.length,5)},(_,i)=>
    Math.round(i*(days.length-1)/Math.max(1,Math.min(4,days.length-1))));
  return <section className="panel trend">
    <div className="line"><h2>Paid revenue</h2><span className="caption" aria-live="polite">
      {active ? dateLabel(active.day)+" · "+money(active.revenue) : "Daily · INR"}</span></div>
    <div className="plot" onPointerLeave={()=>focus(null)} onBlur={()=>focus(null)}>
      {[0,1,2,3,4].map(i=><div key={i} className="gridline" style={{bottom:i*25+"%"}}>
        <span>{(ceiling*i/4).toLocaleString("en-IN",{notation:"compact"})}</span></div>)}
      {days.map((d,i)=><button key={d.day} className="bar" onPointerEnter={()=>focus(i)}
        onFocus={()=>focus(i)} onClick={()=>focus(i)}
        aria-label={d.day+" · "+money(d.revenue)}
        tabIndex={i===(index??0)?0:-1}
        onKeyDown={e=>{
          if (e.key==="ArrowRight") (e.currentTarget.nextElementSibling as HTMLElement)?.focus();
          if (e.key==="ArrowLeft") (e.currentTarget.previousElementSibling as HTMLElement)?.focus();
        }}>
          <span style={{height:(d.revenue/ceiling)*100+"%"}}/>
      </button>)}
      {!max && <div className="blank">No paid orders in this period</div>}
    </div>
    <div className="axis">{labels.map(i=><span key={i}>{dateLabel(days[i].day)}</span>)}</div>
  </section>;
}

export default function Analytics({revision,signOut,openAudit,demo}:{
  demo?:Demo;
  revision:number; signOut:()=>void; openAudit:(id:string)=>void;
}) {
  const [dates,setDates]=useState(()=>range(30));
  const [filter,setFilter]=useState({order_id:"",page:1});
  const [report,setReport]=useState<Report|null>(null);
  const [error,setError]=useState("");
  const [tick,bump]=useState(0);
  const query=new URLSearchParams({...dates,order_id:filter.order_id}).toString();
  const valid=!!dates.start && !!dates.end && dates.start<=dates.end &&
    Date.parse(dates.end)-Date.parse(dates.start)<366*86400000;
  useEffect(()=>{
    if (!valid || demo) return;
    const controller=new AbortController();
    const timer=setTimeout(async()=>{
      try {
        const res=await fetch(API_BASE+"/api/analytics?"+query+"&page="+filter.page,
          {credentials:"include",cache:"no-store",signal:controller.signal});
        if (res.status===401 || res.status===403) return signOut();
        if (!res.ok) throw new Error();
        const data:Report=await res.json();
        if (!controller.signal.aborted) { setReport(data); setError(""); }
      } catch {
        if (!controller.signal.aborted) setError("Could not refresh analytics.");
      }
    },100);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[query,filter.page,revision,signOut,valid,tick,demo]);
  useEffect(()=>{
    if (report?.next_expiry_ms==null) return;
    const timer=setTimeout(()=>bump(n=>n+1),report.next_expiry_ms+150);
    return ()=>clearTimeout(timer);
  },[report]);
  function changeDates(next:typeof dates) {
    setDates(next);setFilter({...filter,page:1});setReport(null);
  }
  const example=demo && valid ? demo.report(query,filter.page) : null;
  const d=example ?? report;
  return <main className="report">
    <div className="line heading">
      <div><h1>Sales overview</h1><p className="caption">Order creation dates · UTC</p></div>
      <div className="controls">
        <button onClick={()=>changeDates(range(7))}>7 days</button>
        <button onClick={()=>changeDates(range(30))}>30 days</button>
        <input type="date" aria-label="From" value={dates.start} onChange={e=>changeDates({...dates,start:e.target.value})}/>
        <span>–</span>
        <input type="date" aria-label="Through" value={dates.end} onChange={e=>changeDates({...dates,end:e.target.value})}/>
      </div>
    </div>
    {!valid?<p role="alert">Select a valid range of 1 to 366 days.</p>:
      error?<p role="alert">{error} <button onClick={()=>bump(n=>n+1)}>Retry</button></p>:
      !d?<p role="status">Loading sales…</p>:<>
      <div className="metrics">
        {[
          ["Total revenue",money(d.revenue),d.paid+" paid orders"],
          ["Orders",d.orders,d.ai+" initiated by AI"],
          ["Conversion",d.conversion==null?"—":d.conversion+"%","Paid ÷ all orders"],
          ["Average order",d.average==null?"—":money(d.average),"Per paid order"]
        ].map(([title,value,note])=><section key={title} className="panel metric">
          <h2>{title}</h2><strong>{value}</strong><span className="caption">{note}</span>
        </section>)}
      </div>
      <div className="split">
        <Chart days={d.days}/>
        <section className="panel outcomes">
          <h2>Payment status</h2>
          <div className="track">
            <span style={{width:100*d.paid/(d.orders||1)+"%"}}/>
            <span style={{width:100*d.failed/(d.orders||1)+"%"}}/>
          </div>
          {[["Paid",d.paid],["Failed",d.failed],["Open or uncertain",d.orders-d.paid-d.failed]].map(([name,n])=>
            <div className="line outcome" key={name}><span>{name}</span><b>{n}</b></div>)}
          <div className="line rejected"><span>Blocked guardrail checks</span><b>{d.blocked}</b></div>
        </section>
      </div>
      <div className="insights">
        <section className="panel"><div className="line"><h2>Top search matches</h2><small>First results</small></div>
          {!d.top.length && <p className="empty">No text searches with a match yet.</p>}
          {d.top.map(p=><div className="line entry" key={p.id}><span>{p.name}</span>
            <div className="mini"><div style={{width:100*p.count/d.top[0].count+"%"}}/></div><b>{p.count}</b></div>)}
        </section>
        <section className="panel"><div className="line"><h2>Inventory alerts</h2><small>Now · 5 or fewer</small></div>
          {!d.low.length && <p className="empty">All products have more than five available.</p>}
          <div className="stock">{d.low.map(p=><div className="line entry" key={p.id}><span>{p.name}</span>
            <span className={"badge "+(p.available?"warning":"failed")}>{p.available?p.available+" left":"Out of stock"}</span></div>)}</div>
        </section>
      </div>
      </>}
    <section className="panel ledger" hidden={!valid || !!error}>
      <div className="line">
        <h2>Transactions</h2>
        <div className="controls">
          <input type="search" aria-label="Search by order or payment ID" placeholder="Order or payment ID" maxLength={128}
            value={filter.order_id} onChange={e=>setFilter({order_id:e.target.value,page:1})}/>
          <a href={demo?example?.csv:API_BASE+"/api/analytics/export?"+query} download={demo?"paypilot-demo.csv":true}>Export CSV ↓</a>
        </div>
      </div>
      {d && (d.matches===0?<p className="empty">No matching orders.</p>:<>
        <div className="scroll"><table>
          <thead><tr>{["Order ID","Created · UTC","Source","Status","Amount","Activity"].map(t=><th key={t}>{t}</th>)}</tr></thead>
          <tbody>{d.transactions.map(row=><tr key={row.id}>
            <td><details><summary title={row.id}>{row.id.slice(0,12)}…</summary>
              <div>{row.id}<br/>{row.provider_id}<br/>{row.payment_id}</div></details></td>
            <td>{row.created.slice(0,16).replace("T"," ")}</td><td>{row.source}</td>
            <td><span className={"badge "+row.status}>{row.status}</span>{row.review && " · Review stock"}</td>
            <td>{money(row.amount)}</td><td><button onClick={()=>openAudit(row.session)}>View audit →</button></td>
          </tr>)}</tbody>
        </table></div>
        <div className="line pager"><span>{d.matches} orders · Page {d.page} of {Math.ceil(d.matches/10)}</span>
          <div className="controls">
            <button disabled={d.page===1} onClick={()=>setFilter({...filter,page:d.page-1})}>Previous</button>
            <button disabled={d.page*10>=d.matches} onClick={()=>setFilter({...filter,page:d.page+1})}>Next</button>
          </div>
        </div></>)}
    </section>
  </main>;
}
