(() => {
    const control = document.getElementById("ws-use-card-location");
    const status = document.getElementById("ws-card-location-status");
    if (!control || !status) return;
    const cache = new Map();
    const selector = "[data-ws-distance-id]";
    let origin = null, running = false;
    async function lookup(node) {
        const id = node.dataset.wsDistanceId;
        const raw = node.dataset.wsDistanceKey;
        const key = raw && raw !== "|" ? "zip:" + raw : "id:" + id;
        if (!cache.has(key)) {
            cache.set(key, fetch("/vehicle/" + encodeURIComponent(id) + "/location-point")
                .then(r => { if (!r.ok) throw Error(); return r.json(); })
                .catch(() => {cache.delete(key); return null;}));
        }
        return cache.get(key);
    }
    async function scan() {
        if (!origin || running) return;
        const nodes = [...document.querySelectorAll(selector)].filter(n => !n.dataset.wsDone);
        if (!nodes.length) return;
        running = true;
        const current = origin;
        let next = 0;
        async function worker() {
            while (next < nodes.length && origin === current) {
                const node = nodes[next++];
                try {
                    const data = await lookup(node);
                    if (origin !== current) return;
                    if (!data || !Array.isArray(data.point) || data.point.length !== 2 ||
                        !data.point.every(Number.isFinite)) throw Error();
                    const rad = n => n * Math.PI / 180;
                    const a = Math.sin(rad(data.point[0]-current.latitude)/2)**2 +
                        Math.cos(rad(current.latitude))*Math.cos(rad(data.point[0]))*
                        Math.sin(rad(data.point[1]-current.longitude)/2)**2;
                    const mi = 3958.7613*2*Math.asin(Math.min(1,Math.sqrt(a)));
                    const city = node.dataset.wsCity || data.city || "";
                    const prefix = node.dataset.wsShowCity === "1" ? (city ? city+" · " : "") : (node.dataset.wsHasCity === "1" ? " · " : "");
                    node.textContent = prefix + "Est. " + (mi < 1 ? "under 1" : Math.round(mi)) + " mi away";
                } catch (_) {
                    if (origin !== current) return;
                    if (!node.textContent.includes("mi away"))
                        node.textContent = (node.dataset.wsCity ? node.dataset.wsCity + " · " : (node.dataset.wsHasCity === "1" ? " · " : "")) + "Distance unavailable";
                }
                node.dataset.wsDone = "1";
            }
        }
        await Promise.all(Array.from({length:Math.min(3,nodes.length)},worker));
        running = false;
        scan();
    }
    function locate() {
        if (control.disabled) return;
        if (!navigator.geolocation) {status.textContent="Enter your ZIP code to see distances.";return;}
        control.disabled=true;
        status.textContent="Finding your location…";
        navigator.geolocation.getCurrentPosition(({coords})=>{
            origin=coords;
            status.textContent="Estimated straight-line distances from your location.";
            document.querySelectorAll(selector).forEach(n=>delete n.dataset.wsDone);
            scan();
            control.disabled=false;
            control.textContent="Refresh distances";
        },()=>{
            control.disabled=false;
            status.textContent="Location unavailable. You can use your ZIP code instead.";
        },{timeout:10000,maximumAge:300000});
    }
    control.addEventListener("click",locate);
    new MutationObserver(records=>{
        if(records.some(r=>[...r.addedNodes].some(n=>n.nodeType===1&&(n.matches(selector)||n.querySelector(selector)))))scan();
    }).observe(document.body,{childList:true,subtree:true});
    if(!control.dataset.explicitZip && navigator.permissions)
        navigator.permissions.query({name:"geolocation"}).then(p=>{if(p.state==="granted")locate();}).catch(()=>{});
})();
