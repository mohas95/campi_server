// Publish plugin: destination states, viewer links, and the music playlist in the web page.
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

    function buildMusic(box) {
        box.innerHTML = `
            <h4 style="margin:0.8em 0 0.3em">Music</h4>
            <div class="note">Played as the stream's sound when <b>audio</b> (under Sound below) is <b>music</b>.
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
            <audio class="music-preview" controls style="display:none;width:100%;margin-top:0.3em"></audio>`;
        box.querySelector(".music-upload").onclick = () => upload(box);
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
                el.innerHTML = `<div class="pub-status"></div><div class="pub-music"></div>`;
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
            // highlight the track that's playing
            const playing = st.state !== "stopped" && audio.now_playing ? audio.now_playing.id : null;
            if (playing !== nowPlaying) {
                nowPlaying = playing;
                drawList(el.querySelector(".pub-music"));
            }
        },
    });
})();
