// Monitor plugin: current values, charts over time, events, and a Wi-Fi restart button.
(function () {
    const esc = campi.escapeHtml;
    let hours = 6, lastSamples = -1, lastHours = 0, confirmWifi = false;

    const GROUPS = [
        ["Camera", [["camera_fps", "frame rate", "fps"], ["camera_status", "status", ""], ["camera_reconnects", "reconnects", ""]]],
        ["Network", [["net_tx_mbit", "sending", "Mbit/s"], ["net_rx_mbit", "receiving", "Mbit/s"],
                     ["ping_loss_pct", "large-ping loss", "%"], ["ping_ms", "large-ping time", "ms"],
                     ["wifi_signal_dbm", "Wi-Fi signal", "dBm"], ["wifi_link_mbit", "Wi-Fi link", "Mbit/s"],
                     ["wifi_tx_retries", "retried packets", "/sample"], ["wifi_tx_failed", "failed packets", "/sample"],
                     ["wifi_power_save", "power saving", ""]]],
        ["Pi", [["pi_temp_c", "temperature", "°C"], ["pi_throttled", "throttled flags", ""], ["pi_cpu_mhz", "CPU clock", "MHz"],
                ["pi_load", "load", ""], ["pi_mem_avail_mb", "free memory", "MB"], ["pi_disk_free_gb", "free disk", "GB"]]],
        ["campi", [["campi_threads", "threads", ""], ["campi_rss_mb", "memory", "MB"],
                   ["campi_fds", "open files", ""], ["campi_connections", "connections", ""],
                   ["ffmpeg_rss_mb", "ffmpeg memory", "MB"], ["mediamtx_rss_mb", "MediaMTX memory", "MB"]]],
    ];
    const CHARTS = [["camera_fps", "Camera frame rate", "fps"], ["net_tx_mbit", "Sending", "Mbit/s"],
                    ["ping_loss_pct", "Large-ping loss", "%"], ["ping_ms", "Large-ping time", "ms"],
                    ["wifi_tx_retries", "Wi-Fi retried packets", "/sample"], ["wifi_signal_dbm", "Wi-Fi signal", "dBm"],
                    ["pi_temp_c", "Temperature", "°C"], ["campi_threads", "campi threads", ""],
                    ["campi_rss_mb", "campi memory", "MB"], ["ffmpeg_rss_mb", "ffmpeg (stream) memory", "MB"],
                    ["mediamtx_rss_mb", "MediaMTX memory", "MB"], ["pi_mem_avail_mb", "Free memory", "MB"]];

    function fmtVal(v, unit) {
        if (v === null || v === undefined || v === "") return '<span class="meta">–</span>';
        return esc(typeof v === "number" ? String(Math.round(v * 100) / 100) : v) + (unit ? ` <span class="meta">${esc(unit)}</span>` : "");
    }

    function chart(times, values, title, unit, t0, t1) {
        const W = 360, H = 70, pad = 2;
        const pts = times.map((t, i) => [t, values[i]]).filter(p => p[1] !== null && p[1] !== undefined && p[1] !== "");
        if (!pts.length) return `<div class="mon-chart"><div class="mon-title">${esc(title)}</div><div class="meta" style="height:${H}px">no data</div></div>`;
        const ys = pts.map(p => +p[1]);
        let lo = Math.min(...ys), hi = Math.max(...ys);
        if (hi === lo) { hi += 1; lo -= 1; }
        const x = t => pad + (W - 2 * pad) * (t - t0) / Math.max(1, t1 - t0);
        const y = v => H - pad - (H - 2 * pad) * (v - lo) / (hi - lo);
        // break the line where samples are missing (server off, gap of more than 3 intervals)
        let d = "", prevT = null;
        const gap = 3 * (times.length > 1 ? Math.max(10, (times[times.length - 1] - times[0]) / times.length) : 60);
        for (const [t, v] of pts) {
            d += (prevT === null || t - prevT > gap ? "M" : "L") + x(t).toFixed(1) + "," + y(+v).toFixed(1) + " ";
            prevT = t;
        }
        const last = ys[ys.length - 1];
        return `<div class="mon-chart">
            <div class="mon-title">${esc(title)} <b>${fmtVal(last, unit)}</b>
                <span class="meta" style="float:right">${fmtVal(lo, "")} – ${fmtVal(hi, "")}</span></div>
            <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;height:${H}px;background:#fafafa;border:1px solid #eee">
                <path d="${d}" fill="none" stroke="#3c73e9" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg></div>`;
    }

    async function loadHistory(box) {
        let data;
        try {
            const res = await fetch(`/plugins/monitor/history?hours=${hours}`);
            if (!res.ok) return;
            data = await res.json();
        } catch (e) { return; }
        const idx = Object.fromEntries(data.fields.map((f, i) => [f, i]));
        const times = data.rows.map(r => r[idx.time]);
        const t1 = Date.now() / 1000, t0 = t1 - hours * 3600;
        box.querySelector(".mon-charts").innerHTML = data.rows.length
            ? CHARTS.map(([f, title, unit]) => chart(times, data.rows.map(r => r[idx[f]]), title, unit, t0, t1)).join("")
            : `<div class="note">No samples yet: the first comes within a minute of starting.</div>`;
    }

    function build(el) {
        el.innerHTML = `
            <style>
                .mon-groups { display:grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap:0.4em 1em; margin:0.4em 0; font-size:0.85em; }
                .mon-groups h5 { margin:0.2em 0; font-size:0.9em; }
                .mon-groups div.r { display:flex; justify-content:space-between; gap:0.5em; }
                .mon-charts { display:grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap:0.6em; margin-top:0.4em; }
                .mon-title { font-size:0.8em; margin-bottom:0.1em; }
                .mon-win button.on { font-weight:bold; text-decoration:none; }
            </style>
            <div class="mon-groups"></div>
            <div class="actions mon-win" style="margin-top:0.5em">Charts:
                ${[1, 6, 24, 48].map(h => `<button class="linklike" data-h="${h}">${h} h</button>`).join(" ")}
                <span style="margin-left:auto"></span>
                <a href="/plugins/monitor/logs" target="_blank" style="font-size:0.85em">daily logs (CSV)</a>
                <button class="mon-wifi">Restart Wi-Fi now</button>
            </div>
            <div class="confirm mon-wifi-confirm" style="display:none">Turn the Pi's Wi-Fi off and on? If you're connected
                through Wi-Fi, this page loses the connection for about 10-20 seconds.
                <div class="actions"><button class="primary mon-wifi-yes">Restart Wi-Fi</button><button class="mon-wifi-no">Cancel</button>
                <span class="mon-wifi-msg" style="font-family:monospace;font-size:0.85em"></span></div></div>
            <div class="mon-charts"></div>
            <div class="mon-events note" style="margin-top:0.4em"></div>`;
        for (const b of el.querySelectorAll(".mon-win button[data-h]")) {
            b.onclick = () => { hours = +b.dataset.h; lastHours = 0; markWindow(el); loadHistory(el); };
        }
        el.querySelector(".mon-wifi").onclick = () => { el.querySelector(".mon-wifi-confirm").style.display = ""; };
        el.querySelector(".mon-wifi-no").onclick = () => { el.querySelector(".mon-wifi-confirm").style.display = "none"; };
        el.querySelector(".mon-wifi-yes").onclick = async () => {
            const msg = el.querySelector(".mon-wifi-msg");
            msg.textContent = "...";
            try {
                const res = await fetch("/plugins/monitor/restart-wifi", {method: "POST"});
                const data = await res.json().catch(() => ({}));
                msg.textContent = res.ok ? "restarting the Wi-Fi: the page reconnects by itself" : (data.error || "failed");
            } catch (e) { msg.textContent = "restarting the Wi-Fi..."; }
            setTimeout(() => { el.querySelector(".mon-wifi-confirm").style.display = "none"; msg.textContent = ""; }, 8000);
        };
        markWindow(el);
    }

    function markWindow(el) {
        for (const b of el.querySelectorAll(".mon-win button[data-h]")) b.classList.toggle("on", +b.dataset.h === hours);
    }

    campi.registerPanel("monitor", {
        render(el, info) {
            if (!el.querySelector(".mon-groups")) build(el);
            const st = info.status || {}, latest = st.latest;
            el.querySelector(".mon-groups").innerHTML = latest ? GROUPS.map(([g, rows]) =>
                `<div><h5>${esc(g)}</h5>` + rows.map(([f, label, unit]) =>
                    `<div class="r"><span>${esc(label)}</span><span>${fmtVal(latest[f], unit)}</span></div>`).join("") + `</div>`).join("")
                : `<div class="note">${st.state === "stopped" ? "Not recording. Press Start." : "Waiting for the first sample..."}</div>`;
            const ev = st.events || [];
            el.querySelector(".mon-events").innerHTML = ev.length
                ? "Events: " + ev.slice().reverse().map(e => `${esc(new Date(e.time * 1000).toLocaleString())}: ${esc(e.text)}`).join("<br>") : "";
            // charts: when a new sample arrives, or the window changes
            if (st.samples !== lastSamples || lastHours !== hours) {
                lastSamples = st.samples; lastHours = hours;
                loadHistory(el);
            }
        },
    });
})();
