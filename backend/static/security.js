export async function showSecurity() {
  const response = await fetch("/api/me/security", {cache:"no-store"});
  if (!response.ok) throw new Error();
  const alerts = await response.json();
  const dialog = document.createElement("dialog");
  dialog.setAttribute("aria-label","Security alerts");
  dialog.style.cssText = "width:min(530px,92vw);max-height:85vh;box-sizing:border-box;border:0;border-radius:16px;color:#182338;background:#fff;padding:22px;font:14px/1.5 system-ui";
  dialog.innerHTML = `<button style="float:right;color:#2040ad;background:#eef3ff;padding:8px 12px;border:0;border-radius:8px;cursor:pointer">Close</button>
    <strong style="font-size:19px">Security alerts</strong>
    <p>Latest 50 alerts in the past 30 days. A flag asks you to check an action. It does not confirm fraud or a payment.</p>
    <p>If something looks unfamiliar, reject pending purchases, check spending limits and pause AI purchases in AI security.</p>`;
  dialog.querySelector("button").onclick = () => dialog.close();
  dialog.onclose = () => dialog.remove();
  if (!alerts.length) dialog.append("No alerts in the last 30 days.");
  for (const event of alerts) {
    const block = document.createElement("section");
    block.style.cssText = "padding:14px 0;border-top:1px solid #d6deec";
    const heading = document.createElement("strong");
    heading.textContent = event.reasons.join(" · ");
    const details = document.createElement("div");
    details.textContent = [event.channel.toUpperCase(), event.amount_inr && "₹"+event.amount_inr,
      event.verified ? "Identity verified" : event.verification_required ? "Verification requested" : "",
      event.status, new Date(event.time).toLocaleString()].filter(Boolean).join(" · ");
    block.append(heading, details);
    dialog.append(block);
  }
  document.body.append(dialog);
  dialog.showModal();
}
