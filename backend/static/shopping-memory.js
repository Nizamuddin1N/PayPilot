const endpoint = "/api/me/shopping-memory";

export async function showMemory(draft = "") {
  const response = await fetch(endpoint, {cache:"no-store"});
  if (!response.ok) throw new Error("Could not load your preferences. Please sign in again.");
  const {preferences:p, revision, categories, tags, inferred} = await response.json();
  const panel = document.createElement("dialog");
  panel.id = "shopping-memory";
  panel.setAttribute("aria-labelledby", "memory-title");
  panel.innerHTML = `<style>
    #shopping-memory{width:min(480px,94vw);max-height:90vh;padding:22px;border:0;border-radius:18px;
      box-sizing:border-box;background:white;color:#172033;font:14px/1.5 system-ui}
    #shopping-memory::backdrop{background:#10172988}
    #shopping-memory h2{margin:0;font-size:21px}
    #shopping-memory label{display:block;margin:12px 0}
    #shopping-memory select,#shopping-memory input[type=number]{box-sizing:border-box;padding:8px;
      font:inherit;color:inherit;background:white;border:1px solid #bbc6d5;border-radius:7px;display:block;width:100%}
    #shopping-memory input[type=checkbox]{width:auto}
    #shopping-memory button{background:#214ede;border:none;color:white;width:auto;cursor:pointer;
      padding:9px 14px;border-radius:9px;margin:4px;font:600 14px system-ui}
    #shopping-memory button[type=button]{background:#edf2fa;color:#24406f}
    #shopping-memory small{color:#536280;display:block}
    #shopping-memory [role=alert]{color:#a12828}
    #shopping-memory .features{display:flex;flex-wrap:wrap;gap:6px}
    #shopping-memory .features label{margin:0;padding:3px 7px;background:#edf2fa;border-radius:6px}
  </style>
  <form>
    <h2 id="memory-title">Shopping memory</h2>
    <p>Save preferences across visits. When enabled, PayPilot shares these hints with Gemini in chat.
    Your current request takes priority. Spending limits and approval rules stay in effect.</p>
    <small data-draft></small>
    <label><input type="checkbox" name="enabled"> Use saved preferences in chat</label>
    <label>Usual budget per item (₹)<input type="number" name="budget" min="1" max="2147483647" placeholder="No preferred budget"></label>
    <label>Preferred category<select name="category"><option value="">Any category</option></select></label>
    <details><summary>Features I prefer</summary><div class="features" data-prefer></div></details>
    <details><summary>Features to avoid</summary><div class="features" data-avoid></div></details>
    <p data-summary></p>
    <label><input type="checkbox" name="activity"> Include my top categories from My activity</label>
    <small data-inferred></small>
    <p>Uncheck a feature or clear a field to forget it. Saving or deleting starts a fresh chat context. Orders and browsing history are unchanged.</p>
    <div role="alert"></div>
    <button type="submit">Save preferences</button><button type="button" data-delete>Forget all</button>
    <button type="button" data-close>Cancel</button>
  </form>`;
  const find = selector => panel.querySelector(selector);
  const form = find("form"), fields = form.elements;
  fields.enabled.checked = p.enabled;
  fields.activity.checked = p.use_activity;
  fields.budget.value = p.budget_inr ?? "";
  for (const category of categories) fields.category.add(new Option(category, category));
  fields.category.value = p.category || "";
  find("[data-inferred]").textContent = inferred.length ? "Current hints: " + inferred.join(", ") :
    "Requires enabled activity history. Only category names are shared.";
  if (draft) {
    find("[data-draft]").textContent = "Review the suggested settings below. Only selected fields will be saved.";
    const budget = draft.match(/(?:under|below|budget(?: of| is)?|up to|maximum)\s*(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*)/i);
    if (budget) fields.budget.value = budget[1].replaceAll(",", "");
    const category = categories.find(name => draft.toLowerCase().includes(name.toLowerCase()));
    if (category) fields.category.value = category;
  }
  const selected = name => Array.from(form.querySelectorAll("input[name="+name+"]:checked"), e=>e.value);
  function summarize() {
    find("[data-summary]").textContent = "Prefer · " + (selected("prefer").join(", ") || "None") +
      "   /   Avoid · " + (selected("avoid").join(", ") || "None");
  }
  const words = draft.toLowerCase().replace(/(?:don't|do not|never) (?:like|prefer|want)/g,"avoid").split(/[^a-z0-9]+/);
  for (const name of ["prefer", "avoid"]) {
    for (const tag of tags) {
      const label = document.createElement("label"), input = document.createElement("input");
      input.type = "checkbox";
      input.name = name;
      input.value = tag;
      input.checked = p[name].includes(tag);
      const index = words.indexOf(tag.toLowerCase());
      if (index > 0) {
        const cue = words[index-1];
        if (["prefer","like","avoid","no","without"].includes(cue)) {
          input.checked = (name === "prefer") === ["prefer","like"].includes(cue);
        }
      }
      input.onchange = summarize;
      label.append(input, " " + tag);
      find("[data-"+name+"]").append(label);
    }
  }
  summarize();
  find("[data-delete]").hidden = !revision;
  find("[data-close]").onclick = () => panel.close();
  panel.onclose = () => panel.remove();
  let saving = false;
  panel.oncancel = e => { if (saving) e.preventDefault(); };
  async function save(erase) {
    if (saving) return;
    const prefer = selected("prefer"), avoid = selected("avoid");
    if (!erase && (prefer.length > 8 || avoid.length > 8 || prefer.some(t=>avoid.includes(t)))) {
      find("[role=alert]").textContent = "Choose up to eight features per list with no overlap.";
      return;
    }
    if (erase && !confirm("Forget all saved shopping preferences and reset chat context?")) return;
    saving = true;
    const data = {enabled:fields.enabled.checked, use_activity:fields.activity.checked, revision,
      category:fields.category.value || null, budget_inr:fields.budget.value ? Number(fields.budget.value) : null,
      prefer, avoid};
    try {
      const res = await fetch(endpoint + (erase ? "?revision="+revision : ""), erase ?
        {method:"DELETE"} : {method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
      if (!res.ok) {
        const error = await res.json();
        throw new Error(typeof error.detail === "string" ? error.detail : "Review the selected values.");
      }
      panel.close();
      const message = erase ? "Shopping preferences deleted." : data.enabled ?
        "Shopping memory saved and enabled." : "Preferences saved. Shopping memory is off.";
      document.dispatchEvent(new CustomEvent("memory-updated", {detail:message}));
      if (!document.querySelector("#log")) window.alert(message);
    } catch (error) { find("[role=alert]").textContent = error.message; }
    finally { saving = false; }
  }
  form.onsubmit = e => {e.preventDefault(); save(false);};
  find("[data-delete]").onclick = () => save(true);
  document.body.append(panel);
  panel.showModal();
}
