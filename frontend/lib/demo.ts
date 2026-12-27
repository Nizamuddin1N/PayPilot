import type { AuditEvent } from "./api";

const products = [
  ["ele-004","Portable Power Bank",999], ["app-001","Cotton Crew T-Shirt",499],
  ["ele-001","Wireless Earbuds",1799], ["hom-001","Water Bottle",699],
  ["ele-002","USB-C Fast Charger",1299], ["hom-003","LED Desk Lamp",1099],
] as const;

// No staff cookie, production API, storage or provider is used by the demo.
export function createDemo(now: number, simulations: number) {
  const rows: Array<{id:string;session:string;created:string;provider_id:string;payment_id:string|null;
    amount:number;status:string;source:string;review:boolean;product_id:string;name:string}> = [];
  const trails = new Map<string, AuditEvent[]>();
  const day = 86400000;
  const start = Math.floor(now/day)*day;
  const low = [
    {id:"ele-006",name:"Bluetooth Speaker",available:0},
    {id:"hom-004",name:"Memory Foam Pillow",available:2},
    {id:"app-005",name:"Formal Leather Belt",available:4},
  ];
  let eventId = 0;
  for (let i=0; i<120+simulations; i++) {
    const simulated = i>=120;
    const n = 10001+i;
    const at = simulated ? now : Math.min(now,start-29*day+Math.floor(i/4)*day+(i%4*5+2)*3600000);
    const created = new Date(at).toISOString();
    const session = "D-"+n;
    const id = "demo-"+n+"-order";
    const [product_id,name,amount] = products[simulated?0:(i+Math.floor(i/5))%products.length];
    const source = simulated?"AI":["Direct","AI","Cart"][i%3];
    const status = simulated?"paid":i%11===0?"failed":i%13===0?"created":"paid";
    const provider_id = "order_demo_"+n;
    const payment_id = status==="created"?null:"pay_demo_"+n;
    rows.push({id,session,created,provider_id,payment_id,amount,status,source,
      review:!simulated && i===115,product_id,name});
    const events:AuditEvent[] = [];
    function add(event_type:string, detail:AuditEvent["detail"]) {
      events.push({id:++eventId,event_type,detail,created_at:created});
    }
    if (!simulated && i%4===3)
      add("guardrail_check",{product_id:"ele-003",amount_inr:3499,allowed:false,reason:"Above the ₹2,000 limit"});
    add("catalog_query",{result_count:1,product_id,name});
    const purchase = {product_id,amount_inr:amount,order_id:id};
    add("guardrail_check",{...purchase,allowed:amount>1000?"needs_confirmation":true});
    if (amount>1000) {
      add("confirmation_requested",purchase);
      add("approval_granted",purchase);
    }
    add("inventory_reserved",purchase);
    add("payment_initiated",{...purchase,razorpay_order_id:provider_id});
    if (status!=="created") {
      add("payment_result",{...purchase,status:status==="paid"?"captured":"failed",source:"demo"});
      add(i===115?"inventory_review_required":status==="paid"?"inventory_consumed":"inventory_released",purchase);
    }
    trails.set(session,events);
  }
  rows.reverse();
  const sessions = rows.map(row=>({session_id:row.session,last_event_at:row.created,
    event_count:trails.get(row.session)!.length}));
  function report(query:string, requested:number) {
    const params = new URLSearchParams(query);
    const from = Date.parse(params.get("start")!);
    const until = Date.parse(params.get("end")!)+day;
    const match = params.get("order_id")?.trim() || "";
    const selected = rows.filter(row=>Date.parse(row.created)>=from && Date.parse(row.created)<until);
    const filtered = selected.filter(r=>[r.id,r.provider_id,r.payment_id].some(s=>s?.includes(match)));
    const page = Math.min(requested,Math.max(1,Math.ceil(filtered.length/10)));
    const paid = selected.filter(r=>r.status==="paid");
    const revenue = paid.reduce((sum,r)=>sum+r.amount,0);
    const days = Array.from({length:(until-from)/day},(_,i)=>({
      day:new Date(from+i*day).toISOString().slice(0,10),revenue:0
    }));
    for (const row of paid) days[Math.floor((Date.parse(row.created)-from)/day)].revenue+=row.amount;
    const top = products.map(([id,name])=>({id,name,count:selected.filter(r=>r.product_id===id).length}))
      .filter(p=>p.count).sort((a,b)=>b.count-a.count).slice(0,5);
    const csv = ["Order ID,Razorpay order ID,Payment ID,Created UTC,Amount INR,Status,Source,Inventory review",
      ...filtered.map(r=>[r.id,r.provider_id,r.payment_id,r.created,r.amount,r.status,r.source,r.review].join(","))].join("\r\n");
    return {orders:selected.length,paid:paid.length,revenue,days,top,low,page,matches:filtered.length,
      transactions:filtered.slice((page-1)*10,page*10),next_expiry_ms:null,
      average:paid.length?Math.round(revenue/paid.length*100)/100:null,
      conversion:selected.length?Math.round(paid.length/selected.length*10000)/100:null,
      ai:selected.filter(r=>r.source==="AI").length,failed:selected.filter(r=>r.status==="failed").length,
      blocked:selected.filter(r=>trails.get(r.session)?.some(e=>e.detail.allowed===false)).length,
      csv:"data:text/csv;charset=utf-8,"+encodeURIComponent(csv)};
  }
  return {sessions,trails,report,simulations};
}
export type Demo = ReturnType<typeof createDemo>;
