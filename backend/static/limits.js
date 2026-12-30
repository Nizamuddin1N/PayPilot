const fields = {
  max_txn_inr: "Single purchase (₹)",
  max_daily_spend_inr: "Daily budget (₹)",
  max_monthly_spend_inr: "Monthly budget (₹)",
  max_daily_orders: "Orders per day",
  confirm_above_inr: "Ask me above (₹)",
};

async function request(changes, scope = "overall") {
  const response = await fetch("/api/me/limits" + (scope === "overall" ? "" : "/" + scope), changes ? {
    method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify(changes)
  } : {});
  if (response.status === 401) { location.reload(); throw new Error("Please sign in."); }
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(typeof data.detail === "string" ? data.detail : "Check your spending limits."), {status: response.status});
  return data;
}

const money = n => "₹" + n.toLocaleString("en-IN");
const titles = {overall:"Overall", manual:"Manual", ai:"AI agent"};

export async function showLimits() {
  let data = await request();
  let scope = "overall", original, dirty = false, busy = false;
  const dialog = document.createElement("dialog");
  dialog.id = "spending";
  dialog.setAttribute("aria-labelledby", "spending-title");
  dialog.innerHTML = `
    <style>
      #spending {width:min(500px,94vw);max-height:88vh;box-sizing:border-box;border:1px solid #dbe2ed;
        border-radius:18px;color:#172033;background:white;font:14px/1.45 system-ui;padding:0}
      #spending::backdrop {background:#0f172a66}
      #spending form {display:block;margin:0}
      #spending header,#spending footer {display:flex;align-items:center;justify-content:space-between;gap:10px;
        background:white;position:sticky;z-index:1;padding:13px 18px}
      #spending header {top:0;border-bottom:1px solid #e2e8f0}
      #spending footer {bottom:0;border-top:1px solid #e2e8f0}
      #spending button {font:600 14px system-ui;padding:9px 12px;border:0;border-radius:8px;margin:0;
        background:#eef2f7;color:#334155;width:auto;cursor:pointer}
      #spending button[aria-pressed=true],#spending button[type=submit] {background:#1d4ed8;color:white}
      #spending button:disabled {opacity:.6}
      #spending section {padding:14px 18px}
      #spending nav {display:grid;grid-template-columns:repeat(3,1fr);gap:5px}
      #spending nav button {padding:10px 3px}
      #spending p,#spending small {color:#475569;font-size:13px;display:block;margin:6px 0}
      #spending article {margin:12px 0;background:#eff6ff;border-radius:10px;padding:12px}
      #spending progress {width:100%;height:8px;accent-color:#2563eb}
      #spending .cap {display:grid;grid-template-columns:1fr 38%;gap:8px;align-items:center;margin:9px 0}
      #spending input {box-sizing:border-box;width:100%;min-width:0;padding:8px;margin:0;border:1px solid #94a3b8;
        border-radius:7px;font:inherit;color:#172033;background:white}
      #spending input[type=checkbox] {width:auto;margin-right:7px}
      #spending fieldset {margin:14px 0 0;border:1px solid #cbd5e1;border-radius:10px}
      #spending fieldset label {display:block;padding:3px}
      #spending footer button {flex:none}
    </style>
    <header><strong id="spending-title" style="font-size:19px">Spending limits</strong>
      <button type="button">Close</button></header>
    <form><section>
      <nav aria-label="Spending settings"></nav>
      <article></article>
      <label id="toggle"><input type="checkbox" name="enabled"><b></b></label>
      <p id="help"></p>
      <div id="caps"></div>
      <fieldset><legend>Block categories</legend></fieldset>
      <label id="verify" hidden>Confirm your password to increase AI permissions
        <input type="password" name="password" autocomplete="current-password" maxlength="128"></label>
    </section>
    <footer><span role="status"></span><button type="submit">Save limits</button></footer></form>`;
  const find = selector => dialog.querySelector(selector);
  const form = find("form"), status = find("[role=status]"), verify = find("#verify");
  const enabled = form.elements.enabled, password = form.elements.password;
  const save = find("button[type=submit]");
  function notify(message, error = false) {
    status.textContent = message;
    status.style.color = error ? "#b91c1c" : "#166534";
  }
  function discard() {
    return !busy && (!dirty || window.confirm("Discard unsaved changes?"));
  }
  for (const [key, title] of Object.entries(titles)) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = title;
    button.onclick = () => {
      if (scope !== key && discard()) { scope = key; render(); dialog.scrollTop = 0; }
    };
    button.dataset.scope = key;
    find("nav").append(button);
  }
  function render() {
    dirty = false;
    notify("");
    password.value = "";
    verify.hidden = true;
    const overall = scope === "overall";
    const {personal, effective, usage} = overall ? data : data.channels[scope];
    original = personal;
    for (const button of find("nav").children)
      button.setAttribute("aria-pressed", String(button.dataset.scope === scope));
    find("#toggle").hidden = overall;
    enabled.checked = !!personal.enabled;
    find("#toggle b").textContent = "Enable " + titles[scope] + " purchases";
    const box = find("article");
    box.replaceChildren();
    const summary = document.createElement("strong");
    summary.textContent = "Today " + money(usage.daily_inr) + " · " + usage.daily_orders +
      " orders · Month " + money(usage.monthly_inr);
    box.append(summary);
    if (overall) {
      const split = document.createElement("p");
      split.textContent = "Today by checkout · Manual " + money(data.channels.manual.usage.daily_inr) +
        " · AI " + money(data.channels.ai.usage.daily_inr);
      box.append(split);
    }
    for (const period of ["daily","monthly"]) {
      const remaining = view => {
        const cap = view.personal["max_" + period + "_spend_inr"];
        return cap == null ? Infinity : Math.max(0, cap - view.usage[period + "_inr"]);
      };
      const left = Math.min(remaining(data), remaining({personal, usage}));
      if (Number.isFinite(left)) {
        const note = document.createElement("p");
        note.textContent = money(left) + " remaining in " + period + " budget";
        box.append(note);
      }
    }
    if (personal.max_daily_spend_inr > 0) {
      const meter = document.createElement("progress");
      meter.max = personal.max_daily_spend_inr;
      meter.value = usage.daily_inr;
      meter.setAttribute("aria-label","Daily budget used");
      box.append(meter);
    }
    const info = document.createElement("p");
    info.textContent = "Includes open and retryable orders. Days and months reset at midnight UTC.";
    box.append(info);
    find("#help").textContent = (overall ? "Optional limits shared by both checkout methods. " :
      "Overall limits also apply. ") + "Blank removes a limit. Zero blocks spending or asks every time." +
      (scope === "ai" ? " A blank approval threshold restores the AI default." : "");
    const caps = find("#caps");
    caps.replaceChildren();
    for (const [key,title] of Object.entries(fields)) {
      const label = document.createElement("label");
      label.className = "cap";
      const text = document.createElement("span");
      text.textContent = title;
      if (!overall && data.personal[key] != null) {
        const hint = document.createElement("small");
        hint.textContent = "Overall · " + data.personal[key];
        text.append(hint);
      }
      const input = document.createElement("input");
      Object.assign(input,{type:"number",min:"0",max:"2147483647",step:"1",name:key,
        value:personal[key] ?? "",placeholder:scope==="ai" && key==="confirm_above_inr" ? "Default" : "No limit"});
      label.append(text,input);
      caps.append(label);
    }
    const categories = find("fieldset");
    categories.replaceChildren(categories.querySelector("legend"));
    for (const name of data.categories) {
      const label = document.createElement("label"), input = document.createElement("input");
      const source = data.store_categories.includes(name) ? "store" :
        !overall && data.personal.blocked_categories.includes(name) ? "overall" : "";
      Object.assign(input,{type:"checkbox",value:name,name:"category",
        checked:effective.blocked_categories.includes(name),disabled:!!source});
      label.append(input, name + (source ? " (" + source + ")" : ""));
      categories.append(label);
    }
  }
  form.oninput = () => { dirty = true; notify(""); };
  form.onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const changes = {};
    for (const key of Object.keys(fields)) {
      const raw = form.elements[key].value;
      const value = raw === "" ? null : Number(raw);
      if (value !== original[key]) changes[key] = value;
    }
    if (scope !== "overall" && enabled.checked !== original.enabled) changes.enabled = enabled.checked;
    const blocked = new Set(original.blocked_categories);
    for (const input of form.querySelectorAll("[name=category]:enabled")) {
      if (input.checked) blocked.add(input.value);
      else blocked.delete(input.value);
    }
    if (JSON.stringify([...blocked].sort()) !== JSON.stringify(original.blocked_categories))
      changes.blocked_categories = [...blocked];
    if (!Object.keys(changes).length) { dirty = false; return notify("No changes."); }
    if (!verify.hidden) changes.password = password.value;
    busy = save.disabled = true;
    const controls = [...form.querySelectorAll("input:enabled,nav button")];
    for (const control of controls) control.disabled = true;
    try {
      data = await request(changes,scope);
      if (scope === "ai") window.dispatchEvent(new Event("ai-control-change"));
      render();
      document.dispatchEvent(new Event("picks-changed"));
      notify(titles[scope] + " limits saved.");
    } catch (error) {
      notify(error.message,true);
      if (error.status === 403 && scope === "ai") {
        verify.hidden = false;
        password.value = "";
        password.disabled = false;
        password.focus();
      }
    } finally {
      for (const control of controls) control.disabled = false;
      busy = save.disabled = false;
    }
  };
  find("header button").onclick = () => { if (discard()) dialog.close(); };
  dialog.oncancel = event => { if (!discard()) event.preventDefault(); };
  dialog.onclose = () => dialog.remove();
  render();
  document.body.append(dialog);
  dialog.showModal();
}
