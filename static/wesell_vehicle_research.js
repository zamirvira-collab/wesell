(() => {
  const root = document.getElementById("ws-research");
  if (!root) return;
  const buttons = Array.from(root.querySelectorAll("[data-research]"));
  const selects = Array.from(root.querySelectorAll("[data-select]"));
  let busy = false;
  function updateCategory(kind, label, score = null) {
    const status = root.querySelector('[data-category-status="'+kind+'"]');
    const meter = root.querySelector('[data-category-meter="'+kind+'"]');
    if (status) status.textContent = label;
    if (meter) meter.style.width = Number.isInteger(score) && score >= 1 && score <= 5 ? (score * 20) + "%" : "0%";
  }
  const stars = x => x === null || x === undefined ? "Not rated" : x + "/5";
  const num = x => x === null || x === undefined ? "Not available" : String(x);
  async function load(kind, id = "") {
    if (busy) return;
    const output = root.querySelector('[data-result="'+kind+'"]');
    const select = root.querySelector('[data-select="'+kind+'"]');
    busy = true;
    buttons.forEach(b => b.disabled = true);
    selects.forEach(s => s.disabled = true);
    output.textContent = "Loading official research…";
    updateCategory(kind, "Loading…");
    try {
      const url = new URL(root.dataset.url, location.origin);
      url.searchParams.set("kind",kind);
      if (id) url.searchParams.set("variant",id);
      const response = await fetch(url, {headers:{"Accept":"application/json"}, cache:"no-store"});
      if (!response.ok) throw Error("Research unavailable");
      const data = await response.json();
      if (Array.isArray(data.options)) {
        select.replaceChildren(new Option("Choose your tested configuration", ""));
        data.options.forEach(o => select.add(new Option(o.label, o.id)));
        select.hidden = !data.options.length;
        updateCategory(kind, data.options.length ? "Choose configuration" : "No match");
        output.textContent = data.options.length ? "Match the drivetrain, engine and body style to this listing." : "No matching configurations returned. Check the official source.";
      } else if (kind === "safety") {
        updateCategory(kind, stars(data.overall), data.overall);
        output.textContent = data.label + " — Overall: " + stars(data.overall) + "; Frontal: " + stars(data.front) + "; Side: " + stars(data.side) + "; Rollover: " + stars(data.rollover) + ".";
      } else if (kind === "fuel") {
        updateCategory(kind, data.combined ? num(data.combined) + " " + data.unit + " combined" : "No combined rating");
        output.textContent = data.label + " — " + data.fuel + ". City: " + num(data.city) + "; Highway: " + num(data.highway) + "; Combined: " + num(data.combined) + " (" + data.unit + "). Actual efficiency varies.";
      } else {
        updateCategory(kind, data.count + " model campaigns");
        output.textContent = data.count + " model-level recall campaign(s) returned. This does not identify open recalls on this VIN.";
      }
    } catch (_) {
      updateCategory(kind, "Temporarily unavailable");
      output.textContent = "Official research temporarily unavailable. Try again or open the source website.";
    } finally {
      busy = false;
      buttons.forEach(b => b.disabled = false);
      selects.forEach(s => s.disabled = false);
    }
  }
  buttons.forEach(b => b.addEventListener("click",() => load(b.dataset.research)));
  selects.forEach(s => s.addEventListener("change",() => {
    if(s.value) load(s.dataset.select,s.value);
    else {
      updateCategory(s.dataset.select, "Choose configuration");
      root.querySelector('[data-result="'+s.dataset.select+'"]').textContent = "Match the configuration to this listing.";
    }
  }));
})();
