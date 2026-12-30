// Both buyer pages use the same server cart. Render all catalog text as text nodes.
let dialog;
export async function showCart(productId) {
  if (dialog?.open) return;
  dialog = document.createElement("dialog");
  dialog.style.cssText = "width:min(440px,86vw);border:1px solid #ddd;border-radius:16px;padding:20px;color:#172033;background:white;font:14px/1.5 system-ui";
  dialog.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center">
    <strong style="font-size:20px">Your cart</strong><button type="button">Close</button></div>
    <div class="open-orders"></div>
    <div class="recovery"></div>
    <div class="lines"></div>
    <p class="total" style="font-weight:600;font-size:17px"></p>
    <p>Stock is held for 10 minutes once checkout is approved. The items then move from your cart to the order.</p>
    <div role="alert" style="color:#b91c1c"></div>
    <div style="display:flex;gap:12px"><button>Clear cart</button><button>Checkout</button></div>`;
  const panel = dialog;
  document.body.append(panel);
  const [close, clear, checkout] = panel.querySelectorAll("button");
  const area = panel.querySelector(".lines");
  const alert = panel.querySelector("[role=alert]");
  let busy = false;
  let cart;
  function style(button) {
    button.style.cssText = "background:#eff6ff;color:#1d4ed8;width:auto;padding:7px 11px;border-radius:8px;border:none;margin:0;cursor:pointer";
  }
  [close, clear, checkout].forEach(style);
  checkout.style.background = "#1d4ed8";
  checkout.style.color = "white";
  close.onclick = () => panel.close();
  panel.onclose = () => {
    panel.remove();
    document.dispatchEvent(new Event("cart-changed"));
  };
  panel.oncancel = event => { if (busy) event.preventDefault(); };
  function ready(order) {
    document.dispatchEvent(new Event("cart-changed"));
    if (typeof openCheckout === "function") openCheckout(order);
    else addOrderCard(order);
  }
  async function loadOrders() {
    const response = await fetch("/api/cart/open-checkouts");
    if (!response.ok) throw new Error("Could not check open orders.");
    const orders = await response.json();
    const box = panel.querySelector(".open-orders");
    box.replaceChildren();
    for (const order of orders) {
      const label = document.createElement("p");
      label.textContent = order.product_name + " · Held until " + new Date(order.reserved_until).toLocaleTimeString();
      const button = document.createElement("button");
      style(button);
      button.textContent = "Resume payment · ₹" + order.amount_inr;
      button.onclick = async () => {
        loading(true);
        try {
          const fresh = await loadOrders();
          const active = fresh.find(o => o.order_id === order.order_id);
          if (!active) throw new Error("This checkout is no longer active. Check your payment status.");
          panel.close();
          ready(active);
        } catch (error) { alert.textContent = error.message; }
        finally { loading(false); }
      };
      box.append(label, button);
    }
    return orders;
  }
  function notice(row, item) {
    const delta = item.price_inr - item.saved_price_inr;
    const shortage = item.available < item.quantity;
    if (item.saved_price_inr != null && delta) {
      const label = document.createElement("div");
      label.style.color = delta > 0 ? "#a32824" : "#047857";
      label.textContent = (delta > 0 ? "Price increased" : "Price dropped") +
        " by ₹" + Math.abs(delta) + " each since ₹" + item.saved_price_inr;
      row.append(label);
    }
    if (shortage) {
      const label = document.createElement("div");
      label.style.color = "#a32824";
      label.textContent = item.available ? "Only " + item.available + " available. Reduce the quantity." : "Currently unavailable";
      row.append(label);
    }
    const more = document.createElement("button");
    style(more);
    more.textContent = "Find alternatives";
    const choices = document.createElement("div");
    more.onclick = async () => {
      more.disabled = true;
      choices.textContent = "Looking for alternatives…";
      try {
        const response = await fetch("/api/me/recommendations?similar_to=" + encodeURIComponent(item.product_id));
        if (!response.ok) throw new Error();
        const {items} = await response.json();
        choices.textContent = items.length ? "Adds one item. Remove the original separately." : "No matching alternatives available.";
        for (const pick of items) {
          const add = document.createElement("button");
          style(add);
          add.style.display = "block";
          add.style.marginTop = "6px";
          add.textContent = "Add " + pick.name + " · ₹" + pick.price_inr + (pick.confirmation ? " · Approval required" : "");
          add.onclick = () => update("/items", "POST", {product_id:pick.id, quantity:1});
          choices.append(add);
        }
      } catch { choices.textContent = "Alternatives unavailable. Try again."; }
      finally { more.disabled = false; }
    };
    row.append(more, choices);
  }

  let expired = [];
  function showExpired() {
    const box = panel.querySelector(".recovery");
    box.replaceChildren();
    for (const order of expired) {
      const block = document.createElement("section");
      block.style.cssText = "padding:12px;background:#f5f7fb;border-radius:12px;margin-top:12px";
      const title = document.createElement("strong");
      title.textContent = "Stock hold expired";
      block.append(title);
      for (const item of order.items) {
        const line = document.createElement("p");
        line.textContent = item.quantity + " × " + item.name + " · ₹" + item.price_inr + " each";
        block.append(line);
        notice(block, item);
      }
      const note = document.createElement("p");
      note.textContent = !order.available ? "Some items are unavailable." : cart?.items.length ?
        "Your current cart will not be overwritten." :
        "Check your last payment first. Restoring adds items only. Review before paying again.";
      block.append(note);
      for (const action of ["restore", "dismiss"]) {
        if (action === "restore" && (!order.available || !cart || cart.items.length)) continue;
        const button = document.createElement("button");
        style(button);
        button.textContent = action === "restore" ? "Restore to cart" : "Dismiss";
        button.onclick = async () => {
          if (busy) return;
          loading(true);
          alert.textContent = "";
          try {
            const res = await fetch("/api/cart/recovery/" + encodeURIComponent(order.order_id), {
              method:"POST", headers:{"Content-Type":"application/json"},
              body:JSON.stringify({action, version:order.version})
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail);
            expired = expired.filter(o => o.order_id !== order.order_id);
            draw(data);
            document.dispatchEvent(new Event("picks-changed"));
          } catch (error) { alert.textContent = error.message; }
          finally { loading(false); }
        };
        block.append(button);
      }
      box.append(block);
    }
  }
  function draw(data) {
    cart = data;
    showExpired();
    area.replaceChildren();
    for (const item of data.items) {
      const row = document.createElement("div");
      row.style.cssText = "border-bottom:1px solid #eee;padding:14px 0";
      const name = document.createElement("strong");
      name.textContent = item.name + " · ₹" + item.subtotal_inr;
      const details = document.createElement("div");
      details.textContent = "₹" + item.price_inr + " each · " + item.available + " available";
      const controls = document.createElement("div");
      controls.style.cssText = "display:flex;align-items:center;gap:10px;margin-top:8px";
      const path = "/items/" + encodeURIComponent(item.product_id);
      function action(label, qty) {
        const button = document.createElement("button");
        style(button);
        button.textContent = label;
        button.onclick = () => update(path, qty ? "PATCH" : "DELETE", qty ? {quantity:qty} : undefined);
        return button;
      }
      controls.append(action("−", item.quantity - 1), String(item.quantity),
                      action("+", item.quantity + 1), action("Remove", 0));
      if (item.available && item.available < item.quantity) controls.append(action("Use " + item.available, item.available));
      controls.style.flexWrap = "wrap";
      row.append(name, details, controls);
      notice(row, item);
      area.append(row);
    }
    panel.querySelector(".total").textContent = data.items.length ? "Total · ₹" + data.total_inr : "Your cart is empty.";
  }
  function loading(value) {
    busy = value;
    for (const button of panel.querySelectorAll("button")) button.disabled = value;
    clear.disabled = value || !cart?.items.length;
    checkout.disabled = clear.disabled || cart.items.some(i => i.available < i.quantity);
    checkout.style.opacity = checkout.disabled ? ".5" : "1";
  }
  async function update(path, method, body) {
    loading(true);
    alert.textContent = "";
    try {
      const res = await fetch("/api/cart"+path, {method, headers:{"Content-Type":"application/json",
        "Idempotency-Key":crypto.randomUUID()}, body:JSON.stringify(body)});
      if (res.status === 401) return location.reload();
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail);
      draw(data);
      if (method !== "GET") document.dispatchEvent(new Event("picks-changed"));
    } catch (error) {
      alert.textContent = error.message;
      if (method !== "GET") {
        const fresh = await fetch("/api/cart").catch(() => null);
        if (fresh?.ok) draw(await fresh.json());
      }
    } finally { loading(false); }
  }
  clear.onclick = () => update("", "DELETE");
  checkout.onclick = async () => {
    loading(true);
    try {
      const result = await sendPurchase("/api/cart/checkout", {version:cart.version});
      panel.close();
      const notify = text => {
        if (typeof setStatus === "function") setStatus("err", text);
        else addMsg("system", text);
      };
      if (result.approval_id) reviewPurchase(result, ready, notify);
      else ready(result);
    } catch (error) {
      if (panel.open) {
        await update("", "GET");
        alert.textContent = error.message;
      } else window.alert(error.message);
    } finally { loading(false); }
  };
  panel.showModal();
  if (productId) await update("/items", "POST", {product_id:productId, quantity:1});
  else await update("", "GET");
  try { await loadOrders(); }
  catch (error) { alert.textContent = error.message; }
  try {
    const res = await fetch("/api/cart/recovery");
    if (!res.ok) throw new Error();
    expired = (await res.json()).expired;
    showExpired();
  } catch { panel.querySelector(".recovery").textContent = "Could not check expired carts."; }
}
