// A separate shelf keeps exact searches, filters and the checkout path unchanged.
export function mount() {
  const shelf = document.getElementById("picks");
  const endpoint = "/api/me/recommendations";
  let filtered = shelf.dataset.filtered === "true", tab = "picks", source = null, generation = 0, timer;
  shelf.innerHTML = `
    <header><h2>Discover</h2><div class="controls"></div></header>
    <p role="status"></p>
    <div class="suggestions"></div>
    <div class="hidden-items"></div>`;
  const find = selector => shelf.querySelector(selector);
  const heading = find("h2"), controls = find(".controls"), list = find(".suggestions");
  const message = find("[role=status]"), hidden = find(".hidden-items");

  function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function button(name, action) {
    const node = element("button", name);
    node.type = "button";
    node.onclick = action;
    return node;
  }

  function view(id) {
    const card = [...document.querySelectorAll("#grid [data-product]")].find(c => c.dataset.product === id);
    if (!card) {
      message.textContent = "Catalog changed. Refresh the store to see this product.";
      return;
    }
    card.querySelector("details").open = true;
    card.querySelector("summary").focus({preventScroll:true});
    card.scrollIntoView({block:"center"});
  }

  async function feedback(product, revision, hide, node) {
    node.disabled = true;
    try {
      const result = await fetch(endpoint + "/feedback", {
        method:"PUT", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({revision, product_id:product.id, hidden:hide})
      });
      if (!result.ok) throw new Error();
      await refresh();
      message.textContent = hide ? "Hidden from picks. You can restore it below." : "Product restored.";
    } catch {
      node.disabled = false;
      message.textContent = "Could not save that preference. Refresh the store and try again.";
    }
  }

  function choose(next, product) {
    tab = next;
    source = product;
    return refresh();
  }

  function draw(data) {
    if (tab === "recent" && !data.revision) tab = "picks";
    heading.textContent = tab === "similar" ? "More like " + source.name :
      tab === "recent" ? "Recently viewed" : data.mode === "personalized" ? "For you" : "Discover";
    controls.replaceChildren();
    if (tab !== "picks") controls.append(button("Back to picks", () => choose("picks")));
    if (tab !== "recent" && data.recent.length) {
      controls.append(button("Recently viewed", () => choose("recent")));
    }
    controls.append(button("Refresh picks", refresh));
    const items = tab === "recent" ? data.recent : data.items;
    message.textContent = !items.length ? (tab === "similar" ? "No similar items fit your limits right now." :
      tab === "recent" ? "No recent items available." : "No suggestions fit your current limits and stock.") :
      !data.revision ? "For personalized picks, enable history in My activity." :
      tab === "recent" ? "Products you opened in the last 30 days." :
      tab === "similar" ? "Related products within your current limits." :
      "Based on your activity and store limits. Each price is checked separately.";
    if (items.length && data.revision && tab === "picks" && data.mode === "discover") {
      message.textContent = "Explore product details to personalize these picks.";
    }
    list.replaceChildren();
    for (const product of items) {
      const card = document.createElement("article");
      const title = button(product.name, () => view(product.id));
      title.className = "pick-title";
      const price = element("strong", "₹" + product.price_inr.toLocaleString("en-IN"));
      card.append(element("small", product.category), title, price);
      if (product.confirmation) card.append(element("small", "Approval required"));
      card.append(element("p", product.reason));
      const actions = document.createElement("div");
      actions.append(button("View", () => view(product.id)));
      actions.append(button("Similar", () => choose("similar", product)));
      if (data.revision) actions.append(button("Not interested", e => feedback(product, data.revision, true, e.currentTarget)));
      card.append(actions);
      list.append(card);
    }
    hidden.replaceChildren();
    if (data.hidden.length) {
      const group = document.createElement("details");
      group.append(element("summary", `Hidden picks (${data.hidden.length})`));
      for (const product of data.hidden) {
        group.append(button("Restore " + product.name, e => feedback(product, data.revision, false, e.currentTarget)));
      }
      hidden.append(group);
    }
    shelf.hidden = false;
  }

  async function refresh() {
    clearTimeout(timer);
    const current = ++generation;
    if (filtered) return;
    const query = tab === "similar" ? "?similar_to=" + encodeURIComponent(source.id) : "";
    try {
      const response = await fetch(endpoint + query, {cache:"no-store"});
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (current === generation) draw(data);
    } catch {
      if (current === generation) shelf.hidden = true;
    }
  }

  document.addEventListener("catalog-filter", event => {
    filtered = event.detail;
    tab = "picks";
    shelf.hidden = true;
    generation++;
  });
  document.addEventListener("catalog-rendered", refresh);
  document.addEventListener("show-similar", async event => {
    await choose("similar", event.detail);
    if (!shelf.hidden) {
      heading.tabIndex = -1;
      heading.focus({preventScroll:true});
      shelf.scrollIntoView({block:"start"});
    }
  });
  document.addEventListener("picks-changed", () => {
    clearTimeout(timer);
    timer = setTimeout(refresh, 150);
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
  refresh();
}
