// Browser signals are optional and never authoritative for cart or payment state.
const endpoint = "/api/me/activity";
const labels = {
  impression:"Seen in catalog", open:"Opened details", engagement:"Read details",
  search:"Search · top match", ai_search:"AI search · top match", add_to_cart:"Added to cart",
  update_quantity:"Changed quantity", remove_from_cart:"Removed from cart",
  clear:"Cleared cart", purchase:"Payment captured", dismiss:"Hidden from recommendations"
};

async function request(path = "", method = "GET", body) {
  const response = await fetch(endpoint + path, {method, cache:"no-store",
    ...(body && {headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)}),
    keepalive:method === "POST"});
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export function mount(bar, logout) {
  const launch = logout.cloneNode(false);
  launch.textContent = "My activity";
  bar.insertBefore(launch, logout);
  const panel = document.createElement("dialog");
  panel.id = "activity";
  panel.setAttribute("aria-labelledby", "activity-title");
  panel.innerHTML = `
    <style>
      #activity{box-sizing:border-box;width:min(570px,94vw);max-height:88vh;border:0;
        padding:22px;border-radius:18px;background:white;color:#19233a;font:14px/1.5 system-ui}
      #activity::backdrop{background:#10172988}
      #activity header,#activity section{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
      #activity h2{font-size:21px;margin:0 auto 0 0;color:inherit}
      #activity button{width:auto;margin:0;padding:9px 12px;border-radius:9px;border:0;
        background:#edf2fa;color:#253755;font:600 13px system-ui;cursor:pointer}
      #activity button[data-toggle]{background:#214ede;color:white}
      #activity button[data-clear]{color:#a32323}
      #activity button:disabled{opacity:.5;cursor:default}
      #activity article{background:#f1f5fb;padding:14px;border-radius:12px;margin:16px 0}
      #activity ol{list-style:none;padding:0;margin:0}
      #activity li{display:grid;grid-template-columns:10px 1fr;gap:12px;border-bottom:1px solid #dde3ed;padding:10px 0}
      #activity li:before{content:"";border-radius:50%;width:8px;height:8px;background:#4572df;margin-top:7px}
      #activity small{display:block;color:#536280;font-size:12px}
    </style>
    <header><h2 id="activity-title">My activity</h2><button data-close>Close</button></header>
    <p>Optional history saves products you see, details you open, reading time, top search matches,
    cart changes, paid items and hidden picks for 30 days. It personalizes store recommendations.
    Pausing stops new entries and turns off personalization.
    Clearing removes this history and profile. Orders and audit records stay intact.</p>
    <section><button data-toggle disabled>Enable history</button><button data-clear disabled>Clear history</button>
    <button data-refresh>Refresh</button></section>
    <p role="status"></p><article></article>
    <strong>Latest 50 events</strong><ol></ol>`;
  document.body.append(panel);
  const find = selector => panel.querySelector(selector);
  const toggle = find("[data-toggle]"), clear = find("[data-clear]"), status = find("[role=status]");
  let state, queue = [], timer, pending, poll, reading = false;
  const visible = new Set(), seen = new WeakSet(), active = new Map();
  const grid = document.querySelector("#grid");
  const observer = grid && window.IntersectionObserver && new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.target.isConnected) continue;
      if (entry.intersectionRatio >= .5) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    measure();
  }, {threshold:.5});

  function track(kind, product_id, seconds) {
    if (!state?.enabled || queue.length >= 120) return;
    queue.push({kind, product_id, seconds, id:crypto.randomUUID()});
    if (!timer) timer = setTimeout(flush, 900);
  }

  async function flush() {
    clearTimeout(timer);
    timer = null;
    if (pending) return pending;
    if (!queue.length || !state?.enabled) return;
    const revision = state.revision, events = queue.splice(0, 40);
    const payload = events.map(({retried, ...event}) => event);
    pending = request("/events", "POST", {revision, events:payload}).then(() => {
      if (events.some(event => event.kind !== "impression")) {
        document.dispatchEvent(new Event("picks-changed"));
      }
    }).catch(error => {
      if (revision !== state?.revision) return;
      if (["401","409"].includes(error.message)) {
        state = null;
        queue = [];
        active.clear();
      } else if (Number(error.message) >= 500 || error instanceof TypeError) {
        for (const event of events) {
          if (!event.retried) queue.push({...event, retried:true});
        }
      }
    }).finally(() => {
      pending = null;
      if (queue.length && !timer) timer = setTimeout(flush, 1500);
    });
    return pending;
  }

  function measure() {
    const eligible = state?.enabled && !document.hidden && !document.querySelector("dialog[open]");
    for (const [card, start] of active) {
      if (eligible && visible.has(card) && card.querySelector("details").open) continue;
      const seconds = Math.min(300, Math.floor((performance.now() - start) / 1000));
      if (seconds) track("engagement", card.dataset.product, seconds);
      active.delete(card);
    }
    if (!eligible) return;
    for (const card of visible) {
      if (!seen.has(card)) {
        seen.add(card);
        track("impression", card.dataset.product);
      }
      if (card.querySelector("details").open && !active.has(card)) active.set(card, performance.now());
    }
  }

  function observe() {
    observer?.disconnect();
    visible.clear();
    measure();
    grid?.querySelectorAll("[data-product]").forEach(card => observer?.observe(card));
  }
  document.addEventListener("catalog-rendered", observe);
  document.addEventListener("catalog-search", e => track("search", e.detail));
  grid?.addEventListener("toggle", e => {
    if (e.target.open) track("open", e.target.closest("[data-product]").dataset.product);
    measure();
  }, true);
  new MutationObserver(measure).observe(document.body, {subtree:true, attributes:true, attributeFilter:["open"]});
  document.addEventListener("visibilitychange", () => {
    measure();
    if (document.hidden) flush();
  });

  function render() {
    toggle.disabled = false;
    clear.disabled = !state.events.length;
    toggle.textContent = state.enabled ? "Pause history" : "Enable history";
    status.textContent = (state.enabled ? "History on" : "History off") +
      (state.pending ? " · Updating insights…" : "");
    const summary = state.summary;
    find("article").textContent = summary ?
      [`${summary.counts.open || 0} details opened`, `${summary.seconds}s of reading`,
       `${summary.counts.purchase || 0} paid items`].join(" · ") +
      (summary.categories.length ? " — Most explored: " + summary.categories.map(([name]) => name).join(", ") : "") :
      "Open product details or add an item to your cart to see your interests here.";
    const list = find("ol");
    list.replaceChildren();
    for (const event of state.events) {
      const row = document.createElement("li"), text = document.createElement("div");
      text.textContent = [labels[event.kind], event.product || (event.kind.endsWith("search") ? "No matches" : ""),
        event.seconds && event.seconds + "s"].filter(Boolean).join(" · ");
      const time = document.createElement("small");
      time.textContent = new Date(event.time).toLocaleString();
      text.append(time);
      row.append(text);
      list.append(row);
    }
    if (state.pending && panel.open) poll = setTimeout(refresh, 2500);
  }

  async function refresh() {
    if (reading) return;
    reading = true;
    clearTimeout(poll);
    toggle.disabled = clear.disabled = true;
    try {
      await flush();
      const result = await request(panel.open ? "" : "/settings");
      if (result.revision !== state?.revision) {
        document.dispatchEvent(new Event("picks-changed"));
        queue = [];
        active.clear();
      }
      state = result;
      if (result.events && panel.open) render();
      else if (panel.open) poll = setTimeout(refresh, 0);
      measure();
    } catch {
      state = null;
      queue = [];
      active.clear();
      status.textContent = "Activity unavailable. Try Refresh or sign in again.";
      find("ol").replaceChildren();
      find("article").textContent = "";
    } finally { reading = false; }
  }

  async function change(erase) {
    if (!state || reading) return;
    if (erase && !confirm("Permanently clear your activity and interest profile?")) return;
    reading = true;
    toggle.disabled = clear.disabled = true;
    try {
      await flush();
      if (erase) await request("?revision=" + state.revision, "DELETE");
      else await request("", "PUT", {enabled:!state.enabled, revision:state.revision});
    } catch { status.textContent = "Change failed. Refresh and try again."; return; }
    finally { reading = false; }
    await refresh();
  }
  toggle.onclick = () => change(false);
  clear.onclick = () => change(true);
  find("[data-close]").onclick = () => panel.close();
  find("[data-refresh]").onclick = refresh;
  launch.onclick = () => { panel.showModal(); refresh(); };
  panel.onclose = () => {
    clearTimeout(poll);
    toggle.disabled = clear.disabled = true;
    status.textContent = "";
    find("ol").replaceChildren();
    find("article").textContent = "";
    if (state) state = {enabled:state.enabled, revision:state.revision};
    measure();
  };
  observe();
  refresh();
}
