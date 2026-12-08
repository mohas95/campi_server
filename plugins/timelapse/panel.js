// Timelapse plugin: latest capture previews, disk usage and where files go.
campi.registerPanel("timelapse", {
    render(el, info) {
        const esc = campi.escapeHtml;
        const st = info.status || {};
        const disk = st.on_disk || {};
        const size = b => b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(1) + " MB";
        let html = `<div class="plugin-state">On disk: ${disk.sets || 0} captures, ${size(disk.bytes || 0)}` +
                   `${disk.oldest ? ", since " + esc(disk.oldest) : ""}; free: ${st.disk_free_gb ?? "?"} GB<br>` +
                   `Folder: ${esc(st.folder || "")}</div>`;
        const previews = st.previews || [];
        if (previews.length && st.last_capture) {
            // reload only when there's a new capture
            const stamp = st.last_capture.time;
            if (el.dataset.stamp !== String(stamp)) {
                el.dataset.stamp = String(stamp);
                html += `<div style="display:flex;gap:0.5em;flex-wrap:wrap;margin:0.4em 0">` +
                    previews.map(s => `<a href="/plugins/timelapse/latest?stream=${encodeURIComponent(s)}" target="_blank" title="${esc(s)}">` +
                        `<img src="/plugins/timelapse/latest?stream=${encodeURIComponent(s)}&t=${stamp}" style="height:90px;border:1px solid #ccc"></a>`).join("") +
                    `</div><div class="note">Latest capture. All captures: <a href="/plugins/timelapse/sets" target="_blank">/plugins/timelapse/sets</a></div>`;
                el.innerHTML = html;
            } else {
                el.querySelector(".plugin-state").outerHTML = html;
            }
            return;
        }
        el.dataset.stamp = "";
        el.innerHTML = html;
    },
});
