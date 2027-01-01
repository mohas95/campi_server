// Publish plugin: destination states, viewer links, the microphone, and the music playlist in the web page.
// render() is called every few seconds with the plugin's info (GET /plugins/publish).
(function () {
    const esc = campi.escapeHtml;
    const API = "/plugins/publish/music";
    let tracks = [];            // the playlist, from GET /plugins/publish/music
    let nowPlaying = null;      // track id
    let confirmDelete = null;   // track id waiting for a second click

    function fmt(s) {
        s = Math.round(s || 0);
        const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
        return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
    }

    // a section of this panel (heading + .section-body) that folds, where the page offers it
    function foldable(box, name) {
        if (campi.foldable) campi.foldable(box.querySelector(":scope > h4"), box.querySelector(":scope > .section-body"),
                                           `publish:section:${name}`);
    }

    // ---------------------------------------------------------------- microphone
    const MIC = "/plugins/publish";
    let micTest = {};           // device -> result text of the last test

    function levelBar(db) {
        // -60 dB .. 0 dB as 0 .. 100 %; green, amber when loud, red when clipping
        const pct = db == null ? 0 : Math.max(0, Math.min(100, (db + 60) / 60 * 100));
        const color = db == null ? "#ccc" : (db > -3 ? "#c33" : (db > -12 ? "#b80" : "#2a7"));
        return `<span style="display:inline-block;width:10em;height:0.7em;background:#eee;border-radius:3px;vertical-align:middle;overflow:hidden">` +
               `<span style="display:block;height:100%;width:${pct.toFixed(0)}%;background:${color}"></span></span>`;
    }

    function buildMic(box) {
        box.innerHTML = `
            <h4 style="margin:0.8em 0 0.3em">Microphone</h4>
            <div class="section-body">
            <div class="note">Used when <b>audio</b> (under Sound below) is <b>microphone</b> or <b>microphone + music</b>.
                A USB microphone, a USB sound card, or a webcam's built-in microphone. If it's unplugged, the stream
                goes on without it and picks it up again when it's back.</div>
            <div class="mic-live plugin-state" style="display:none"></div>
            <table class="mic-list" style="border-collapse:collapse;font-size:0.9em;width:100%;margin-top:0.3em"></table>
            <div class="actions" style="margin:0.3em 0"><button class="linklike mic-rescan">look again</button>
                <span class="mic-msg" style="font-family:monospace;font-size:0.85em"></span></div>
            </div>`;
        box.querySelector(".mic-rescan").onclick = () => loadMics(box);
        foldable(box, "Microphone");
    }

    async function loadMics(box) {
        let data = {mics: []};
        try {
            const res = await fetch(`${MIC}/mics`);
            if (res.ok) data = await res.json();
        } catch (e) {}
        const table = box.querySelector(".mic-list");
        if (!data.mics.length) {
            table.innerHTML = `<tr><td class="note">No microphone found. Plug one in and press "look again".</td></tr>`;
        } else {
            table.innerHTML = data.mics.map(m => `
                <tr data-device="${esc(m.device)}" style="border-top:1px solid #eee">
                    <td style="width:1.5em">${m.device === data.selected ? "🎤" : ""}</td>
                    <td>${esc(m.name)}<br><span class="note" style="font-family:monospace">${esc(m.device)}</span></td>
                    <td style="text-align:right;white-space:nowrap">
                        <button class="mic-test">Test</button>
                        ${m.device === data.selected
                            ? `<span class="note">${data.setting === "auto" ? "in use (auto)" : "selected"}</span>`
                            : `<button class="mic-use">Use this one</button>`}
                    </td>
                </tr>
                <tr><td></td><td colspan="2" class="note mic-result">${micTest[m.device] || ""}</td></tr>`).join("");
        }
        box.querySelector(".mic-msg").textContent = data.problem && data.mics.length ? data.problem : "";
        for (const row of table.querySelectorAll("tr[data-device]")) {
            const dev = row.dataset.device;
            const use = row.querySelector(".mic-use");
            if (use) use.onclick = () => useMic(box, dev);
            row.querySelector(".mic-test").onclick = () => testMic(box, dev, row);
        }
    }

    async function useMic(box, device) {
        const msg = box.querySelector(".mic-msg");
        msg.textContent = "saving...";
        const res = await fetch("/plugins/publish", {method: "POST", headers: {"Content-Type": "application/json"},
                                                    body: JSON.stringify({settings: {mic_device: device}})});
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { msg.textContent = data.error || "failed"; return; }
        const field = document.getElementById("pl_publish_mic_device");      // keep the form in step
        if (field) field.value = device;
        msg.textContent = "saved";
        loadMics(box);
    }

    async function testMic(box, device, row) {
        const btn = row.querySelector(".mic-test");
        btn.disabled = true;
        micTest[device] = "listening for 2 seconds: say something...";
        row.nextElementSibling.querySelector(".mic-result").textContent = micTest[device];
        try {
            const res = await fetch(`${MIC}/mic/test`, {method: "POST", headers: {"Content-Type": "application/json"},
                                                        body: JSON.stringify({device})});
            const d = await res.json().catch(() => ({}));
            micTest[device] = res.ok
                ? `${levelBar(d.streamed_max_db)} peak ${d.streamed_max_db ?? "silent"} dB with mic_volume ${d.mic_volume} %: <b>${esc(d.verdict)}</b>`
                : esc(d.error || "test failed");
        } catch (e) {
            micTest[device] = "test failed: " + esc(String(e));
        }
        btn.disabled = false;
        row.nextElementSibling.querySelector(".mic-result").innerHTML = micTest[device];
    }

    function showMicLive(box, st) {
        const live = box.querySelector(".mic-live"), a = (st && st.audio) || {};
        if (!st || st.state === "stopped" || (!a.mic && !a.mic_problem)) { live.style.display = "none"; return; }
        live.style.display = "";
        live.innerHTML = a.mic
            ? `🎤 ${esc(a.mic.name)}: ${levelBar(a.mic.level_db)} ${a.mic.level_db != null ? a.mic.level_db.toFixed(0) + " dB" : "…"}`
            : `🎤 <span class="wait">${esc(a.mic_problem)}</span>`;
    }

    // ---------------------------------------------------------------- music
    function buildMusic(box) {
        box.innerHTML = `
            <h4 style="margin:0.8em 0 0.3em">Music</h4>
            <div class="section-body">
            <div class="note">Played as the stream's sound when <b>audio</b> (under Sound below) is <b>music</b>,
                or under the microphone with <b>microphone + music</b>.
                The playlist loops: after the last track it starts again from the first.
                Only use music you have the rights to stream: YouTube and Twitch detect copyrighted music and can
                mute, claim or block your stream.</div>
            <div class="actions" style="margin:0.4em 0">
                <input type="file" class="music-file" accept="audio/*,.mp3,.m4a,.aac,.flac,.wav,.ogg,.opus" multiple>
                <button class="music-upload">Upload</button>
                <span class="music-msg" style="font-family:monospace;font-size:0.85em"></span>
            </div>
            <table class="music-list" style="border-collapse:collapse;font-size:0.9em;width:100%"></table>
            <div class="note music-total"></div>
            <audio class="music-preview" controls style="display:none;width:100%;margin-top:0.3em"></audio>
            </div>`;
        box.querySelector(".music-upload").onclick = () => upload(box);
        foldable(box, "Music");
    }

    async function load(box) {
        try {
            const res = await fetch(API);
            if (res.ok) tracks = (await res.json()).tracks;
        } catch (e) {}
        drawList(box);
    }

    function drawList(box) {
        const table = box.querySelector(".music-list");
        if (!tracks.length) {
            table.innerHTML = `<tr><td class="note">No music uploaded yet.</td></tr>`;
            box.querySelector(".music-total").textContent = "";
            return;
        }
        table.innerHTML = tracks.map((t, i) => `
            <tr data-id="${esc(t.id)}" style="border-top:1px solid #eee${t.id === nowPlaying ? ";background:#eef7ee" : ""}">
                <td style="width:1.8em;color:#888">${t.id === nowPlaying ? "♪" : i + 1}</td>
                <td style="word-break:break-all">${esc(t.name)}</td>
                <td style="width:4em;text-align:right;color:#666">${fmt(t.duration)}</td>
                <td style="width:12em;text-align:right;white-space:nowrap">
                    <button class="linklike m-play" title="listen">▶</button>
                    <button class="linklike m-up" title="move up" ${i === 0 ? "disabled" : ""}>▲</button>
                    <button class="linklike m-down" title="move down" ${i === tracks.length - 1 ? "disabled" : ""}>▼</button>
                    <button class="linklike m-del" title="delete">${confirmDelete === t.id ? "delete?" : "✕"}</button>
                </td>
            </tr>`).join("");
        const total = tracks.reduce((a, t) => a + (t.duration || 0), 0);
        box.querySelector(".music-total").textContent = `${tracks.length} track${tracks.length > 1 ? "s" : ""}, ${fmt(total)} (then it starts over)`;
        for (const row of table.querySelectorAll("tr[data-id]")) {
            const id = row.dataset.id, i = tracks.findIndex(t => t.id === id);
            row.querySelector(".m-play").onclick = () => {
                const a = box.querySelector(".music-preview");
                a.style.display = ""; a.src = `${API}/${id}/audio`; a.play().catch(() => {});
            };
            row.querySelector(".m-up").onclick = () => change(box, `${API}/${id}/move`, "POST", {position: i - 1});
            row.querySelector(".m-down").onclick = () => change(box, `${API}/${id}/move`, "POST", {position: i + 1});
            row.querySelector(".m-del").onclick = () => {
                if (confirmDelete !== id) { confirmDelete = id; drawList(box); return; }
                confirmDelete = null;
                change(box, `${API}/${id}`, "DELETE");
            };
        }
    }

    async function change(box, url, method, body) {
        const msg = box.querySelector(".music-msg");
        const res = await fetch(url, {method, headers: {"Content-Type": "application/json"}, body: body ? JSON.stringify(body) : undefined});
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { msg.textContent = data.error || "failed"; return; }
        msg.textContent = "";
        tracks = data.tracks;
        drawList(box);
    }

    async function upload(box) {
        const input = box.querySelector(".music-file"), msg = box.querySelector(".music-msg");
        if (!input.files.length) { msg.textContent = "choose one or more audio files first"; return; }
        const form = new FormData();
        for (const f of input.files) form.append("file", f);
        const n = input.files.length;
        msg.textContent = `uploading and converting ${n} file${n > 1 ? "s" : ""}...`;
        box.querySelector(".music-upload").disabled = true;
        try {
            const res = await fetch(API, {method: "POST", body: form});
            const data = await res.json().catch(() => ({}));
            if (!res.ok) { msg.textContent = data.error || `failed (${res.status})`; return; }
            tracks = data.tracks;
            msg.textContent = `added ${data.added.length}` + (data.errors.length ? `; problems: ${data.errors.join("; ")}` : "");
            input.value = "";
            drawList(box);
        } catch (e) {
            msg.textContent = "upload failed: " + e;
        } finally {
            box.querySelector(".music-upload").disabled = false;
        }
    }

    campi.registerPanel("publish", {
        render(el, info) {
            const st = info.status || {};
            if (!el.querySelector(".pub-status")) {
                el.innerHTML = `<div class="pub-status"></div><div class="pub-mic"></div><div class="pub-music"></div>`;
                buildMic(el.querySelector(".pub-mic"));
                loadMics(el.querySelector(".pub-mic"));
                buildMusic(el.querySelector(".pub-music"));
                load(el.querySelector(".pub-music"));
            }
            let html = "";
            // destination states (only while running: after a stop they'd be stale)
            for (const [name, o] of Object.entries(st.state === "stopped" ? {} : (st.outputs || {}))) {
                const c = o.state === "ok" ? "ok" : (o.state === "failed" ? "bad" : "wait");
                html += `<div class="plugin-state">&nbsp;&nbsp;${esc(name)}: <span class="${c}">${esc(o.state)}</span>` +
                        `${o.error ? " (" + esc(o.error) + ")" : ""}</div>`;
            }
            const audio = st.audio || {};
            if (st.state !== "stopped" && audio.now_playing) {
                const p = audio.now_playing;
                html += `<div class="plugin-state">&nbsp;&nbsp;♪ ${esc(p.name)} (${fmt(p.position_s)} / ${fmt(p.duration)}, ` +
                        `track ${p.index + 1} of ${audio.tracks})</div>`;
            }
            // timing and the watchdog
            if (st.state !== "stopped") {
                const lag = st.lag_s, mem = st.ffmpeg_mem_mb, wd = st.watchdog || {};
                const lagTxt = lag === null || lag === undefined ? "…"
                    : (lag < 1 ? `<span class="ok">in step with real time</span>` : `<span class="wait">${lag.toFixed(0)} s behind real time</span>`);
                html += `<div class="plugin-state">&nbsp;&nbsp;timing: ${lagTxt}` +
                        (mem ? ` · ffmpeg ${mem} MB` : "") + `</div>`;
                if (st.encoder) {
                    html += `<div class="plugin-state">&nbsp;&nbsp;encoder: ${esc(st.encoder.kind)} (${esc(st.encoder.detail)})</div>`;
                }
                if (wd.restarts) {
                    const when = wd.last_time ? new Date(wd.last_time * 1000).toLocaleString() : "";
                    html += `<div class="plugin-state">&nbsp;&nbsp;watchdog restarts: ${wd.restarts} (last ${esc(when)}: ${esc(wd.last_reason || "")})</div>`;
                }
                const ov = st.overlays || {};
                if (ov.broken) {
                    html += `<div class="plugin-state">&nbsp;&nbsp;overlays: <span class="bad">off after an error (see the log); change an overlay setting to try again</span></div>`;
                } else if (ov.chat) {
                    const names = {youtube: "YouTube", twitch: "Twitch", kick: "Kick", facebook: "Facebook"};
                    for (const [platform, c] of Object.entries(ov.chat)) {
                        const what = c.state === "reading"
                            ? `<span class="ok">reading</span> ${esc(c.where || "")} (${c.messages} messages)`
                            : `<span class="wait">${esc(c.state)}</span>` + (c.error ? `: ${esc(c.error)}` : "");
                        html += `<div class="plugin-state">&nbsp;&nbsp;chat, ${esc(names[platform] || platform)}: ${what}</div>`;
                    }
                }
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
            el.querySelector(".pub-status").innerHTML = html;
            showMicLive(el.querySelector(".pub-mic"), st);
            // highlight the track that's playing
            const playing = st.state !== "stopped" && audio.now_playing ? audio.now_playing.id : null;
            if (playing !== nowPlaying) {
                nowPlaying = playing;
                drawList(el.querySelector(".pub-music"));
            }
        },
    });
})();
