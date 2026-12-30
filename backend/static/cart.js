// Both buyer pages use the same server cart. Render all catalog text as text nodes.
let dialog;
export async function showCart(productId) {
  if (dialog?.open) return;
  dialog = document.createElement("dialog");
  dialog.style.cssText = "width:min(440px,86vw);border:1px solid #ddd;border-radius:16px;padding:20px;color:#172033;background:white;font:14px/1.5 system-ui";
  dialog.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center">
    <strong style="font-size:20px">Your cart</strong><button type="button">Close</button></div>
    <div class="open-orders"></div>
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
  panel.onclose = () => panel.remove();
  panel.oncancel = event => { if (busy) event.preventDefault(); };
  function ready(order) {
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
  function draw(data) {
    cart = data;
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
      row.append(name, details, controls);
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
}
