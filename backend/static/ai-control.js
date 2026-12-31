const base = "/api/me/limits/ai";
const local = timestamp => new Date(timestamp).toLocaleString();
const updates = typeof BroadcastChannel === "function" ? new BroadcastChannel("trustrail-ai") : null;

async function api(path, body) {
  const response = await fetch(base + path, body ? {
    method: path ? "POST" : "PATCH",
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  } : {cache:"no-store"});
  if (response.status === 401) { location.reload(); throw Error("Please sign in."); }
  const result = await response.json();
  if (!response.ok) throw Error(result.detail || "Could not confirm the change. Check AI security.");
  return result;
}

export async function stopPurchases(duration = "indefinite") {
  const data = await api("/stop", {duration});
  window.dispatchEvent(new Event("ai-control-change"));
  return data;
}

function line(container, text) {
  const row = document.createElement("p");
  row.textContent = text;
  container.append(row);
}

export function mount(bar) {
  const panel = document.createElement("section");
  panel.id = "ai-safety";
  panel.innerHTML = `
    <style>
      #ai-safety {padding:12px 14px;margin:0 0 18px;border:1px solid #dbe3ef;border-radius:12px;
        color:#172033;background:white;font:14px/1.45 system-ui}
      #ai-safety .controls {display:flex;align-items:center;gap:8px;flex-wrap:wrap}
      #ai-safety strong {margin-right:auto}
      #ai-safety button,#ai-safety select,#ai-safety input {box-sizing:border-box;width:auto;margin:0;
        font:inherit;font-weight:500;border:1px solid #d4dce9;border-radius:8px;background:#f8fafc;
        color:#1e3a8a;padding:8px 10px;max-width:100%;cursor:pointer}
      #ai-safety [hidden] {display:none}
      #ai-safety [data-stop] {background:#b42318;color:white;border-color:#b42318}
      #ai-safety button:disabled {opacity:.55}
      #ai-safety p {font-size:13px;color:#475569;margin:8px 0 0;overflow-wrap:anywhere}
      #ai-safety dialog {box-sizing:border-box;width:min(94vw,510px);max-height:86vh;padding:18px;
        color:#172033;background:white;border:1px solid #dbe3ef;border-radius:16px}
      #ai-safety dialog::backdrop {background:#0f172a77}
      #ai-safety h3 {margin:18px 0 4px;font-size:15px}
      #ai-safety form {margin-top:12px;display:grid;gap:8px}
      #ai-safety input {width:100%;cursor:text;color:#172033}
      #ai-safety [role=alert] {color:#b42318}
      #ai-safety [data-monitor] {max-height:23vh;overflow:auto}
      #ai-safety [data-monitor] p {padding:7px 0;margin:0;border-bottom:1px solid #e2e8f0}
      #ai-safety [data-monitor] p[data-paused] {color:#9a3412;font-weight:600}
    </style>
    <div class="controls">
      <strong aria-live="polite">Checking AI purchasing…</strong>
      <button type="button" data-review>AI security</button>
      <select aria-label="Stop duration">
        <option value="indefinite">Until I re-enable</option>
        <option value="1h">1 hour</option><option value="24h">24 hours</option>
      </select>
      <button type="button" data-stop>Disable AI purchasing</button>
    </div>
    <p role="status"></p>
    <dialog aria-label="AI purchasing security">
      <div class="controls"><strong>AI purchasing security</strong><button type="button" data-close>Close</button></div>
      <p>A pause blocks AI cart edits and new AI purchases. It cancels pending AI approvals. Existing Razorpay orders may still be payable.</p>
      <form hidden>
        <label>Current password<input type="password" required autocomplete="current-password" maxlength="128"></label>
        <button type="submit">Re-enable AI purchasing</button>
      </form>
      <p role="alert"></p>
      <h3>Agent monitor</h3>
      <p data-rule></p>
      <div data-monitor tabindex="0" role="region" aria-label="Recent agent activity"></div>
      <h3>Outstanding AI checkouts</h3><div data-orders></div>
      <h3>Recent security activity</h3><div data-events></div>
    </dialog>`;
  bar.after(panel);
  const find = selector => panel.querySelector(selector);
  const stop = find("[data-stop]"), duration = find("select"), review = find("[data-review]");
  const notice = find("[role=status]"), dialog = find("dialog"), form = find("form");
  const pass = find("input"), error = find("[role=alert]");
  let generation = 0, timer, saving = false;
  function render(data) {
    clearTimeout(timer);
    const label = find("strong");
    label.textContent = data.enabled ? "AI purchasing on" :
      data.until ? "AI paused until " + local(data.until) : "AI purchasing off";
    label.style.color = data.enabled ? "#166534" : "#9a3412";
    review.textContent = data.enabled ? "AI security" : "AI security & re-enable";
    stop.hidden = !data.enabled && !data.until;
    duration.hidden = !data.enabled;
    if (!data.enabled) duration.value = "indefinite";
    stop.textContent = data.until ? "Disable indefinitely" :
      duration.value === "indefinite" ? "Disable AI purchasing" : "Pause AI purchasing";
    notice.textContent = data.enabled ? "Stopping cancels pending AI approvals. Existing orders may still be payable." :
      "Search and manual shopping remain available. Review outstanding orders in AI security.";
    if (data.until) timer = setTimeout(refresh, Math.max(1500, Date.parse(data.until) - Date.now() + 500));
    form.hidden = data.enabled;
    if (data.enabled) pass.value = "";
    if (!data.checkouts) return;
    const monitor = find("[data-monitor]"), stats = data.monitor;
    monitor.replaceChildren();
    if (stats) {
      find("[data-rule]").textContent = data.enabled ?
        stats.violations + " of " + stats.threshold + " violations in " + stats.minutes +
        " minutes. Reaching the limit or attempting multiple checkouts at once pauses AI for an hour." :
        "You can still search and shop manually. Review recent activity before resuming.";
      if (!stats.events.length) line(monitor, "No agent activity yet.");
      for (const event of stats.events) {
        if (event.event === "agent_suspended") {
          line(monitor, local(event.at) + " · Automatic pause · " + event.reason +
            " · Approvals canceled " + event.revoked);
          monitor.lastElementChild.dataset.paused = "";
        } else {
          line(monitor, local(event.at) + " · " + event.outcome +
            " · Tool rounds " + event.rounds + " · Calls run " + event.calls);
        }
      }
    }
    const orders = find("[data-orders]"), events = find("[data-events]");
    orders.replaceChildren();
    events.replaceChildren();
    if (!data.checkouts.length) line(orders, "No outstanding AI checkouts.");
    for (const item of data.checkouts) {
      line(orders, item.items.join(", ") + " · ₹" + item.amount_inr + " · " + item.status +
        " · " + (item.reservation || "no hold") + " · " + local(item.created_at) + " · " + item.order_id);
    }
    if (!data.history.length) line(events, "No recent changes.");
    for (const event of data.history) {
      const action = event.event === "ai_enabled" ? "Re-enabled" :
        event.event === "ai_enable_denied" ? "Re-enable failed" :
        (event.until ? "Paused until " + local(event.until) : "Disabled") +
        " · Approvals revoked " + event.revoked;
      line(events, local(event.at) + " · " + action);
    }
  }
  async function refresh() {
    const id = ++generation;
    try {
      const data = await api(dialog.open ? "/security" : "/status");
      if (id === generation) render(data);
    } catch {
      if (id !== generation) return;
      find("strong").textContent = "AI status unavailable";
      notice.textContent = "Unable to verify AI purchasing. Retry or check spending limits.";
      stop.hidden = false;
      if (dialog.open) error.textContent = notice.textContent;
    }
  }
  duration.onchange = () => {
    stop.textContent = duration.value === "indefinite" ? "Disable AI purchasing" : "Pause AI purchasing";
  };
  stop.onclick = async () => {
    stop.disabled = duration.disabled = true;
    try {
      const result = await stopPurchases(duration.value);
      render(result);
    } catch (e) { notice.textContent = e.message; }
    finally { stop.disabled = duration.disabled = false; }
  };
  review.onclick = () => {
    error.textContent = "";
    find("[data-orders]").replaceChildren();
    find("[data-events]").replaceChildren();
    find("[data-monitor]").replaceChildren();
    find("[data-rule]").textContent = "";
    dialog.showModal();
    refresh();
  };
  find("[data-close]").onclick = () => dialog.close();
  dialog.onclose = () => { pass.value = ""; };
  form.onsubmit = async event => {
    event.preventDefault();
    if (saving) return;
    saving = true;
    find("button[type=submit]").disabled = true;
    error.textContent = "";
    try {
      await api("", {enabled:true, password:pass.value});
      window.dispatchEvent(new Event("ai-control-change"));
      dialog.close();
    } catch (e) { error.textContent = e.message; refresh(); }
    finally { saving = false; pass.value = ""; find("button[type=submit]").disabled = false; }
  };
  window.addEventListener("ai-control-change", () => { updates?.postMessage("refresh"); refresh(); });
  updates?.addEventListener("message", refresh);
  window.addEventListener("focus", refresh);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  refresh();
}
