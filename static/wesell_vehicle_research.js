(() => {
  const root = document.getElementById("ws-research");
  if (!root) return;
  const buttons = Array.from(root.querySelectorAll("[data-research]"));
  const selects = Array.from(root.querySelectorAll("[data-select]"));
  let busy = false;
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
        output.textContent = data.options.length ? "Match the drivetrain, engine and body style to this listing." : "No matching configurations returned. Check the official source.";
      } else if (kind === "safety") {
        output.textContent = data.label + " — Overall: " + stars(data.overall) + "; Frontal: " + stars(data.front) + "; Side: " + stars(data.side) + "; Rollover: " + stars(data.rollover) + ".";
      } else if (kind === "fuel") {
        output.textContent = data.label + " — " + data.fuel + ". City: " + num(data.city) + "; Highway: " + num(data.highway) + "; Combined: " + num(data.combined) + " (" + data.unit + "). Actual efficiency varies.";
      } else {
        output.textContent = data.count + " model-level recall campaign(s) returned. This does not identify open recalls on this VIN.";
      }
    } catch (_) {
      output.textContent = "Official research temporarily unavailable. Try again or open the source website.";
    } finally {
      busy = false;
      buttons.forEach(b => b.disabled = false);
      selects.forEach(s => s.disabled = false);
    }
  }
  buttons.forEach(b => b.addEventListener("click",() => load(b.dataset.research)));
  selects.forEach(s => s.addEventListener("change",() => {if(s.value) load(s.dataset.select,s.value);}));
})();
