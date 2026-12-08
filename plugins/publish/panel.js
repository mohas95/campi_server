// Publish plugin: destination states and viewer links in the web page.
// Called every few seconds with the plugin's info (GET /plugins/publish).
campi.registerPanel("publish", {
    render(el, info) {
        const esc = campi.escapeHtml;
        const st = info.status || {};
        let html = "";
        // destination states (only while running: after a stop they'd be stale)
        for (const [name, o] of Object.entries(st.state === "stopped" ? {} : (st.outputs || {}))) {
            const c = o.state === "ok" ? "ok" : (o.state === "failed" ? "bad" : "wait");
            html += `<div class="plugin-state">&nbsp;&nbsp;${esc(name)}: <span class="${c}">${esc(o.state)}</span>` +
                    `${o.error ? " (" + esc(o.error) + ")" : ""}</div>`;
        }
        // viewer links only when the media server is there to serve them
        const server = (info.requirements.items || []).find(i => i.name === "MediaMTX");
        if (st.view && (!server || server.ok !== false)) {
            html += "<div>";
            for (const kind of ["rtsp", "webrtc", "hls"]) {
                const url = st.view[kind];
                if (!url) continue;
                html += kind === "rtsp"
                    ? `<span style="margin-right:1em;font-family:monospace;font-size:0.85em">${kind}: ${esc(url)}</span>`
                    : `<a href="${esc(url)}" target="_blank">${kind}: ${esc(url)}</a>`;
            }
            html += "</div>";
        }
        el.innerHTML = html;
    },
});
