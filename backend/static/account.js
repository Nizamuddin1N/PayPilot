// A shared buyer login for chat and direct checkout. The cookie stays HttpOnly.
(async function account() {
  const panel = document.createElement("dialog");
  panel.style.cssText = "width:min(340px,80vw);border:1px solid #ddd;border-radius:16px;color:#172033;padding:24px";
  panel.innerHTML = `<a href="/" style="display:block;color:#244bb5;margin-bottom:18px;font-size:14px">← PayPilot home</a>
    <strong>PayPilot · Buyer account</strong>
    <form style="display:grid;gap:12px;margin-top:18px">
      <label>Email<input name="email" type="email" required autocomplete="email"></label>
      <label>Password<input name="password" type="password" required minlength="12" maxlength="128" autocomplete="current-password" placeholder="12–128 characters"></label>
      <p role="alert" style="margin:0;color:#b91c1c"></p>
      <button type="submit">Sign in</button>
      <button type="button" style="background:#eff6ff;color:#1d4ed8">Create a new account</button>
    </form>`;
  document.body.append(panel);
  panel.oncancel = event => event.preventDefault();
  const form = panel.querySelector("form");
  const alert = form.querySelector("p");
  const [submit, toggle] = form.querySelectorAll("button");
  for (const input of form.querySelectorAll("input,button")) {
    input.style.cssText += ";box-sizing:border-box;display:block;width:100%;border:1px solid #cbd5e1;border-radius:8px;padding:10px;margin-top:4px;font-size:15px";
  }
  submit.style.background = "#2563eb";
  submit.style.color = "white";
  let registering = false;
  toggle.onclick = () => {
    registering = !registering;
    submit.textContent = registering ? "Create account" : "Sign in";
    toggle.textContent = registering ? "Use an existing account" : "Create a new account";
    form.elements.password.autocomplete = registering ? "new-password" : "current-password";
    alert.textContent = "";
  };

  async function auth(action, body) {
    const response = await fetch("/api/auth/" + action, body ? {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
    } : {cache: "no-store"});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail);
    return result;
  }

  function showUser(user) {
    panel.close();
    form.reset();
    const bar = document.createElement("div");
    bar.style.cssText = "display:flex;align-items:center;justify-content:space-between;font-size:14px;margin-bottom:16px;gap:12px";
    bar.textContent = user.email;
    const logout = document.createElement("button");
    logout.textContent = "Sign out";
    logout.style.cssText = "width:auto;margin:0;padding:6px 12px;background:#eff6ff;color:#1d4ed8;border:0;border-radius:6px;cursor:pointer";
    logout.onclick = async () => {
      try { await auth("logout", {}); location.reload(); }
      catch { logout.textContent = "Retry sign out"; }
    };
    bar.style.flexWrap = "wrap";
    const limits = logout.cloneNode(false);
    limits.textContent = "Spending limits";
    limits.onclick = async () => {
      try {
        const module = await import("/test/limits.js");
        await module.showLimits();
      } catch (error) { window.alert(error.message); }
    };
    const cart = logout.cloneNode(false);
    cart.textContent = "View cart";
    cart.onclick = async () => (await import("/test/cart.js")).showCart();
    const memory = logout.cloneNode(false);
    memory.textContent = "Shopping memory";
    memory.onclick = async () => {
      try { await (await import("/test/shopping-memory.js")).showMemory(); }
      catch (error) { window.alert(error.message); }
    };
    const alerts = logout.cloneNode(false);
    alerts.textContent = "Security alerts";
    alerts.onclick = async () => {
      try { await (await import("/test/security.js")).showSecurity(); }
      catch { window.alert("Could not load security alerts. Please try again."); }
    };
    bar.append(cart, limits, memory, alerts, logout);
    async function reminder() {
      try {
        const res = await fetch("/api/cart/recovery", {cache:"no-store"});
        if (!res.ok) return;
        const data = await res.json();
        cart.textContent = data.count ? "Continue cart (" + data.count + ")" :
          data.expired.length ? "Review expired cart" : "View cart";
      } catch { cart.textContent = "View cart"; }
    }
    reminder();
    document.addEventListener("cart-changed", reminder);
    if (document.querySelector("#picks")) {
      import("/test/recommendations.js").then(module => module.mount())
        .catch(() => console.warn("Recommendations unavailable"));
    }
    import("/test/activity.js").then(module => module.mount(bar, logout))
      .catch(() => console.warn("Activity controls unavailable"));
    const nav = document.createElement("nav");
    nav.style.cssText = "display:flex;gap:20px;align-items:center;font-size:14px;margin-bottom:20px";
    const chat = location.pathname.endsWith("agent-chat.html");
    nav.innerHTML = `<a href="/">← PayPilot home</a><a href="${chat ? '/test/checkout.html' : '/test/agent-chat.html'}">${chat ? 'Shop the catalog' : 'AI shopping assistant'} →</a>`;
    document.querySelector("h1").before(nav, bar);
    import("/test/ai-control.js").then(module => module.mount(bar)).catch(() => {
      bar.append("AI controls unavailable. Use Spending limits to disable AI purchases.");
    });
  }

  form.onsubmit = async event => {
    event.preventDefault();
    submit.disabled = toggle.disabled = true;
    try {
      showUser(await auth(registering ? "register" : "login", Object.fromEntries(new FormData(form))));
    } catch (error) {
      alert.textContent = error.message;
    } finally {
      submit.disabled = toggle.disabled = false;
    }
  };
  panel.showModal();
  submit.disabled = toggle.disabled = true;
  try { showUser(await auth("me")); }
  catch { form.elements.email.focus(); }
  finally { submit.disabled = toggle.disabled = false; }
})();
