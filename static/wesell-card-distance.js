(() => {
    const control = document.getElementById("ws-use-card-location");
    const status = document.getElementById("ws-card-location-status");
    const form = document.getElementById("ws-card-zip-form");
    const zipInput = document.getElementById("ws-card-zip");
    if (!control || !status || !form || !zipInput) return;
    const key = "wesell.distance.zip.v1";
    const selector = "[data-ws-distance-id]";
    const cache = new Map();
    const validZip = z => /^[0-9]{5}$/.test(z);
    const pointOK = p => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite) &&
        Math.abs(p[0]) <= 90 && Math.abs(p[1]) <= 180;
    let stored = "";
    try {stored = localStorage.getItem(key) || "";} catch (_) {}
    let origin = null, running = false, revision = 0, attempt = 0;
    function label(node, text, cityFallback) {
        const city = node.dataset.wsCity || cityFallback || "";
        node.textContent = text + (city ? " · " + city : "");
    }
    async function lookup(node) {
        const raw = node.dataset.wsDistanceKey;
        const id = node.dataset.wsDistanceId;
        const cacheKey = raw && raw !== "|" ? "zip:" + raw : "id:" + id;
        if (!cache.has(cacheKey)) {
            cache.set(cacheKey, fetch("/vehicle/" + encodeURIComponent(id) + "/location-point")
                .then(r => {if (!r.ok) throw Error(); return r.json();})
                .catch(() => {cache.delete(cacheKey); return null;}));
        }
        return cache.get(cacheKey);
    }
    async function scan() {
        if (!origin || running) return;
        const current = origin, version = revision;
        const nodes = [...document.querySelectorAll(selector)].filter(n => n.dataset.wsDone !== String(version));
        if (!nodes.length) return;
        running = true;
        let next = 0;
        async function worker() {
            while (next < nodes.length && version === revision) {
                const node = nodes[next++];
                try {
                    const data = await lookup(node);
                    if (version !== revision) return;
                    if (!data || !pointOK(data.point)) throw Error();
                    const rad = n => n * Math.PI / 180;
                    const a = Math.sin(rad(data.point[0]-current[0])/2)**2 +
                        Math.cos(rad(current[0]))*Math.cos(rad(data.point[0]))*
                        Math.sin(rad(data.point[1]-current[1])/2)**2;
                    const miles = 3958.7613 * 2 * Math.asin(Math.min(1,Math.sqrt(a)));
                    const distance = miles < 1 ? "Under 1 mile away" : Math.round(miles) + (Math.round(miles) === 1 ? " mile away" : " miles away");
                    label(node, distance, data.city);
                } catch (_) {
                    if (version !== revision) return;
                    label(node, "Distance unavailable");
                }
                node.dataset.wsDone = String(version);
            }
        }
        try {await Promise.all(Array.from({length:Math.min(3,nodes.length)},worker));}
        finally {running = false; scan();}
    }
    function apply(point, message) {
        origin = point; revision++;
        status.textContent = message;
        control.disabled = false;
        scan();
    }
    async function useZip(zip) {
        if (!validZip(zip)) return;
        const token = ++attempt;
        zipInput.value = zip;
        status.textContent = "Finding distances from ZIP " + zip + "…";
        try {
            const r = await fetch("/vehicle-distance/zip-point?zip=" + encodeURIComponent(zip));
            if (!r.ok) throw Error();
            const data = await r.json();
            if (!pointOK(data.point)) throw Error();
            if (token !== attempt) return;
            stored = zip;
            try {localStorage.setItem(key, zip);} catch (_) {}
            apply(data.point, "Estimated distances from ZIP " + zip + ".");
        } catch (_) {
            if (token !== attempt) return;
            control.disabled = false;
            status.textContent = "Could not locate that ZIP. Try another ZIP or use your location.";
        }
    }
    function locate() {
        const token = ++attempt;
        if (!navigator.geolocation) {
            if (validZip(stored)) useZip(stored);
            else status.textContent = "Enter your ZIP to see distances.";
            return;
        }
        control.disabled = true;
        status.textContent = "Finding your location…";
        navigator.geolocation.getCurrentPosition(({coords}) => {
            if (token !== attempt) return;
            const point = [coords.latitude,coords.longitude];
            if (!pointOK(point)) {control.disabled=false; status.textContent="Enter your ZIP to see distances.";return;}
            apply(point, "Estimated straight-line distances from your location.");
            control.textContent = "Refresh location";
        }, () => {
            if (token !== attempt) return;
            control.disabled = false;
            if (validZip(stored)) useZip(stored);
            else status.textContent = "Location unavailable. Enter your ZIP to show distances.";
        }, {timeout:10000,maximumAge:300000});
    }
    control.addEventListener("click", locate);
    form.addEventListener("submit", e => {e.preventDefault(); useZip(zipInput.value.trim());});
    new MutationObserver(records => {
        if (records.some(r => [...r.addedNodes].some(n => n.nodeType === 1 && (n.matches(selector) || n.querySelector(selector))))) scan();
    }).observe(document.body,{childList:true,subtree:true});
    const explicit = control.dataset.explicitZip || "";
    if (validZip(explicit)) useZip(explicit);
    else if (validZip(stored)) useZip(stored);
    else if (navigator.permissions) {
        const token = attempt;
        navigator.permissions.query({name:"geolocation"}).then(p => {
            if (token !== attempt) return;
            if (p.state === "denied") status.textContent = "Location blocked. Enter your ZIP to show distances.";
            else locate();
        }).catch(() => {if(token === attempt) locate();});
    } else locate();
})();
