(function () {
    "use strict";
    function estimate(price, down, equity, fees, apr, term) {
        const principal = Math.max(0, price + fees - down - equity);
        const rate = apr / 1200;
        const monthly = rate === 0 ? principal / term : principal * rate / -Math.expm1(-term * Math.log1p(rate));
        const total = monthly * term;
        return {principal, monthly, total, interest: Math.max(0, total - principal)};
    }
    if (typeof module !== "undefined") module.exports = estimate;
    if (typeof document === "undefined") return;
    const section = document.getElementById("ws-payment");
    const share = document.getElementById("ws-share");
    if (share) share.addEventListener("click", async () => {
        const url = new URL(location.pathname, location.origin).href;
        try {
            if (navigator.share) await navigator.share({title: document.title, url});
            else if (navigator.clipboard) {
                await navigator.clipboard.writeText(url);
                share.textContent = "Link copied";
            } else window.prompt("Copy this listing link:", url);
        } catch (error) {
            if (error.name !== "AbortError") window.prompt("Copy this listing link:", url);
        }
    });
    if (!section) return;
    const get = (id) => document.getElementById("ws-" + id);
    const money = (n) => new Intl.NumberFormat("en-US", {style:"currency", currency:"USD", maximumFractionDigits:2}).format(n);
    const fields = ["down","equity","fees","apr","term"].map(get);
    function update() {
        const values = fields.map(f => Number(f.value));
        if (fields.some(f => !f.value || !f.checkValidity()) || values.some(n => !Number.isFinite(n))) {
            ["monthly","principal","interest","total"].forEach(id => get(id).textContent = "—");
            document.querySelectorAll(".ws-related-estimate").forEach(el => el.textContent = "");
            if (get("use-estimate")) get("use-estimate").disabled = true;
            return null;
        }
        const result = estimate(Number(section.dataset.price), ...values);
        get("monthly").textContent = money(result.monthly) + " / mo";
        ["principal","interest","total"].forEach(id => get(id).textContent = money(result[id]));
        document.querySelectorAll("[data-related-price]").forEach(card => {
            card.querySelector(".ws-related-estimate").textContent =
                "Est. " + money(estimate(Number(card.dataset.relatedPrice), ...values).monthly) + "/mo";
        });
        if (get("use-estimate")) get("use-estimate").disabled = false;
        return {result, values};
    }
    fields.forEach(field => field.addEventListener("input", update));
    if (get("use-estimate")) get("use-estimate").addEventListener("click", () => {
        const data = update();
        const note = document.querySelector("#ws-inquiry textarea[name=note]");
        if (!note || !data) return;
        const [down, equity, fees, apr, term] = data.values;
        const summary = "Illustrative payment estimate: " + money(data.result.monthly) + "/mo, "
            + term + " months at " + apr + "% APR; down " + money(down) + ", trade equity "
            + money(equity) + ", estimated taxes/fees " + money(fees) + ".";
        if (note.value.includes(summary)) { note.focus(); return; }
        const next = (note.value.trim() ? note.value.trim() + "\n\n" : "") + summary;
        if (next.length > 1000) {
            get("estimate-status").textContent = "Your message is too long. Shorten it before adding the estimate.";
            return;
        }
        note.value = next;
        get("estimate-status").textContent = "Estimate added to your message. Review and submit when ready.";
        note.focus();
    });
    update();
})();
