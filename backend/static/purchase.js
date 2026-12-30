// Both buyer pages share the same approval and capture behavior.
async function sendPurchase(path, body) {
  const headers = {"Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID()};
  const options = {method: "POST", headers, body: JSON.stringify(body)};
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    if (body.password) throw new Error("Verification response lost. Check open orders before retrying.");
    // Replay only the same purchase key when the response was lost.
    response = await fetch(path, options);
  }
  if (response.status === 401) location.reload();
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.detail || "Purchase request failed"), {status:response.status});
  return data;
}

function reviewPurchase(approval, onApproved, notify, ai = false) {
  const dialog = document.createElement("dialog");
  dialog.style.cssText = "max-width:min(360px,80vw);padding:24px;border:1px solid #ddd;border-radius:16px;color:#172033";
  const title = document.createElement("strong");
  title.textContent = "Approve this order?";
  const description = document.createElement("p");
  description.textContent = approval.product_name + " · ₹" + approval.amount_inr;
  const hint = document.createElement("p");
  hint.textContent = "Approval expires at " + new Date(approval.expires_at).toLocaleTimeString() +
    ". You’ll still complete payment in Razorpay Checkout.";
  const approve = document.createElement("button");
  const reject = document.createElement("button");
  approve.textContent = "Approve ₹" + approval.amount_inr;
  reject.textContent = "Reject";
  reject.style.cssText = "background:#e5e7eb;color:#172033";
  const actions = document.createElement("div");
  actions.style.cssText = "display:flex;gap:12px";
  for (const button of [approve, reject]) {
    button.style.cssText += ";padding:10px 14px;cursor:pointer;border:0;border-radius:8px";
    actions.append(button);
  }
  approve.style.background = "#2563eb";
  approve.style.color = "white";
  dialog.append(title, description, hint, actions);
  const challenge = document.createElement("label");
  const explanation = document.createElement("p");
  explanation.textContent = (approval.security_reasons || []).join(". ") || "Activity changed during checkout.";
  const password = document.createElement("input");
  password.type = "password";
  password.autocomplete = "current-password";
  password.maxLength = 128;
  password.style.cssText = "display:block;width:100%;padding:10px;margin:6px 0 14px;border:1px solid #a7b5ce;border-radius:8px";
  const warning = document.createElement("p");
  warning.setAttribute("role","alert");
  warning.style.color = "#a32824";
  challenge.append(explanation, "Verify with your PayPilot password", password);
  challenge.hidden = !approval.verification_required;
  dialog.insertBefore(challenge,actions);
  dialog.insertBefore(warning,actions);
  if (ai) {
    const stop = document.createElement("button");
    stop.textContent = "Disable AI purchasing";
    stop.style.cssText = "margin-top:16px;padding:10px;color:#991b1b;background:#fee2e2;border:0;border-radius:8px;cursor:pointer";
    stop.onclick = async () => {
      if (approve.disabled) return;
      approve.disabled = reject.disabled = stop.disabled = true;
      try {
        const controls = await import("/test/ai-control.js");
        await controls.stopPurchases();
        dialog.close();
        dialog.remove();
        notify("AI purchasing disabled. Review existing orders in AI security.");
      } catch (error) {
        hint.textContent = error.message;
        approve.disabled = reject.disabled = stop.disabled = false;
      }
    };
    dialog.append(stop);
  }
  document.body.append(dialog);
  dialog.showModal();

  async function decide(action) {
    if (approve.disabled) return;
    const verify = action === "approve" && !challenge.hidden;
    if (verify && !password.value) {
      warning.textContent = "Enter your password or reject this purchase.";
      password.focus();
      return;
    }
    approve.disabled = reject.disabled = true;
    let result;
    try {
      const payload = verify ? {password:password.value} : {};
      password.value = "";
      result = await sendPurchase("/api/approvals/" + approval.approval_id + "/" + action, payload);
    } catch (error) {
      if (action === "approve" && error.status === 403 && /password/i.test(error.message)) {
        challenge.hidden = false;
        warning.textContent = error.message;
        approve.disabled = reject.disabled = false;
        password.focus();
        return;
      }
      dialog.close();
      dialog.remove();
      notify(error.message);
      return;
    }
    dialog.close();
    dialog.remove();
    if (action === "approve") onApproved(result);
    else notify("Purchase rejected. No order was created.");
  }
  approve.onclick = () => decide("approve");
  reject.onclick = () => decide("reject");
  dialog.oncancel = event => { event.preventDefault(); decide("reject"); };
}

async function confirmCapture(order, response, notify) {
  const path = "/api/orders/" + order.order_id;
  function resolved(status, reservation) {
    if (status === "paid" && reservation === "review") {
      notify("Payment received. Inventory needs merchant review. Do not pay again.", "err");
      return false;
    }
    if (status === "paid") return true;
    if (status === "failed") {
      notify("Payment failed. Please try a different payment method.", "err");
      return false;
    }
    return null;
  }
  notify("Checking payment status…");
  try {
    const res = await fetch(path + "/verify", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...response, order_id: order.order_id})
    });
    const data = await res.json();
    const result = res.ok ? resolved(data.status, data.reservation_status) : null;
    if (result !== null) return result;
    if (!res.ok && res.status < 500) {
      notify(data.detail || "Could not verify this payment. Check the order before retrying.");
      return false;
    }
  } catch {
    // The signed webhook may still confirm this order.
  }
  for (let i = 0; i < 10; i++) {
    await new Promise(resolve => setTimeout(resolve, 3000));
    try {
      const res = await fetch(path, {cache: "no-store"});
      const data = res.ok ? await res.json() : null;
      const result = data ? resolved(data.status, data.reservation_status) : null;
      if (result !== null) return result;
    } catch { /* retry this read only */ }
  }
  notify("Payment confirmation pending for " + order.order_id + ". Check with the merchant before paying again.");
  return false;
}
