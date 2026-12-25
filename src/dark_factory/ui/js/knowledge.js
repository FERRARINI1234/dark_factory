// Knowledge tab: a browsable graph of the notes (simple force layout, no library), search, filters and reading.
const COLORS = { knowledge: "#5ec3f2", agents: "#a78bfa", repo: "#3ecf8e" };
const colorOf = (region) => COLORS[region] || "#f5a524";

function layout(nodes, edges, width, height) {
  // Fruchterman-Reingold: k²/d repulsion between all nodes, d²/k attraction along edges, gravity to the center and
  // moves capped by a cooling temperature. Deterministic (initial positions on a spiral).
  const cx = width / 2, cy = height / 2;
  const pos = new Map(nodes.map((n, i) => {
    const a = i * 2.399963, r = 18 * Math.sqrt(i + 1);
    return [n.id, { x: cx + Math.cos(a) * r, y: cy + Math.sin(a) * r, dx: 0, dy: 0 }];
  }));
  const list = [...pos.values()];
  const k = Math.sqrt((width * height) / Math.max(nodes.length, 1)) * 0.45;
  const steps = nodes.length > 300 ? 80 : 200;
  let temp = width / 8;
  for (let t = 0; t < steps; t++) {
    for (const p of list) { p.dx = 0; p.dy = 0; }
    for (let i = 0; i < list.length; i++) {
      const p = list[i];
      for (let j = i + 1; j < list.length; j++) {
        const q = list[j];
        const ex = p.x - q.x, ey = p.y - q.y, d = Math.max(Math.hypot(ex, ey), 0.5), f = (k * k) / d / d;
        p.dx += ex * f; p.dy += ey * f; q.dx -= ex * f; q.dy -= ey * f;
      }
    }
    for (const a of edges) {
      const p = pos.get(a.source), q = pos.get(a.destination);
      const ex = p.x - q.x, ey = p.y - q.y, d = Math.max(Math.hypot(ex, ey), 0.5), f = d / k;
      p.dx -= ex * f; p.dy -= ey * f; q.dx += ex * f; q.dy += ey * f;
    }
    for (const p of list) {
      const ex = p.x - cx, ey = p.y - cy, d = Math.max(Math.hypot(ex, ey), 0.5), f = (0.08 * d) / k;
      p.dx -= ex * f; p.dy -= ey * f;
      const m = Math.max(Math.hypot(p.dx, p.dy), 0.01), step = Math.min(m, temp);
      p.x += (p.dx / m) * step; p.y += (p.dy / m) * step;
    }
    temp = Math.max(temp * 0.97, 0.5);
  }
  return pos;
}

function frame(pos) {
  const ps = [...pos.values()], margin = 60;
  const xs = ps.map((p) => p.x), ys = ps.map((p) => p.y);
  const x0 = Math.min(...xs) - margin, y0 = Math.min(...ys) - margin;
  const w = Math.max(Math.max(...xs) + margin * 3 - x0, 300), h = Math.max(Math.max(...ys) + margin - y0, 220);
  return [x0, y0, w, h];
}

export async function knowledgeScreen({ app, api, esc, arg }) {
  const state = { region: "", selected: arg ? decodeURIComponent(arg) : null, graph: null, pos: null, view: null };
  app.innerHTML = `<h1>Knowledge</h1><div class="knowledge">
    <aside class="kn-side">
      <input type="text" id="kn-q" placeholder="Search: rule, module, decision…">
      <select id="kn-region"><option value="">All regions</option><option value="knowledge">knowledge</option>
        <option value="agents">agents</option><option value="repo">repository</option><option value="kb">external KBs</option></select>
      <div id="kn-results" class="kn-results"></div>
      <div id="kn-gaps" class="kn-gaps mut"></div>
    </aside>
    <div class="kn-canvas"><svg id="kn-svg"></svg><div id="kn-info" class="mut"></div></div>
    <article id="kn-note" class="kn-note"><div class="empty">Click a node or search for a topic.</div></article>
  </div>`;
  const svg = document.querySelector("#kn-svg");

  const draw = () => {
    const { nodes, edges } = state.graph;
    const neighbors = new Set();
    if (state.selected) edges.forEach((a) => {
      if (a.source === state.selected) neighbors.add(a.destination);
      if (a.destination === state.selected) neighbors.add(a.source);
    });
    const inFocus = (id) => !state.selected || id === state.selected || neighbors.has(id);
    const lines = edges.map((a) => {
      const p = state.pos.get(a.source), q = state.pos.get(a.destination);
      const active = state.selected && (a.source === state.selected || a.destination === state.selected);
      return `<line x1="${p.x}" y1="${p.y}" x2="${q.x}" y2="${q.y}" class="${active ? "on" : inFocus(a.source) && inFocus(a.destination) ? "" : "faded"}"><title>${esc(a.kind)}</title></line>`;
    }).join("");
    const circles = nodes.map((n) => {
      const p = state.pos.get(n.id), r = 4 + Math.min(10, Math.sqrt(n.degree) * 2);
      const sel = n.id === state.selected;
      const label = sel || neighbors.has(n.id) || n.degree >= 4 || n.kind === "map";
      return `<g class="kn-node ${inFocus(n.id) ? "" : "faded"} ${sel ? "sel" : ""}" data-id="${esc(n.id)}">
        <circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${colorOf(n.region.split(":")[0])}"><title>${esc(n.title)} (${esc(n.kind)})</title></circle>
        ${label ? `<text x="${p.x + r + 3}" y="${p.y + 4}">${esc(n.title.slice(0, 40))}</text>` : ""}</g>`;
    }).join("");
    svg.innerHTML = `<g id="kn-world">${lines}${circles}</g>`;
    applyView();
    svg.querySelectorAll(".kn-node").forEach((g) => (g.onclick = () => open(g.dataset.id)));
  };

  const applyView = () => {
    svg.setAttribute("viewBox", state.view.join(" "));
    svg.style.setProperty("--kn-font", (state.view[2] / Math.max(svg.clientWidth, 1)) * 12 + "px");
  };

  const loadGraph = async () => {
    state.graph = await api("/knowledge/graph" + (state.region ? "?region=" + encodeURIComponent(state.region) : ""));
    const { nodes, edges, total, cut, broken_links: broken } = state.graph;
    state.pos = layout(nodes, edges, 1000, 700);
    state.view = nodes.length ? frame(state.pos) : [0, 0, 1000, 700];
    document.querySelector("#kn-info").textContent = `${nodes.length} nodes${cut ? ` (the most linked of ${total})` : ""} · ${edges.length} links` + (broken ? ` · ${broken} broken link(s)` : "");
    if (!nodes.length) { svg.innerHTML = ""; return; }
    draw();
  };

  const linkify = (text) => esc(text).replace(/\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g, (_, target, label) =>
    `<a href="#" class="kn-link" data-id="${target.trim()}">${label || target}</a>`);

  const open = async (id) => {
    let n;
    try { n = await api("/knowledge/node?id=" + encodeURIComponent(id)); }
    catch (e) { document.querySelector("#kn-note").innerHTML = `<div class="st err">${esc(e.message)}</div>`; return; }
    state.selected = n.id;
    history.replaceState(null, "", "#/knowledge/" + encodeURIComponent(n.id));
    const rel = (list, arrow) => list.map((r) => `<li><span class="tag">${esc(r.kind)}</span> ${arrow} <a href="#" class="kn-link" data-id="${esc(r.id)}">${esc(r.title)}</a></li>`).join("");
    document.querySelector("#kn-note").innerHTML = `<h2>${esc(n.title)}</h2>
      <div><span class="tag">${esc(n.kind)}</span><span class="tag" style="color:${colorOf(n.region.split(":")[0])}">${esc(n.region)}</span>
      <span class="tag">${esc(n.confidence)}</span>${n.read_only ? '<span class="tag">read only</span>' : ""}</div>
      <div class="mut"><code>${esc(n.id)}</code>${n.updated_at ? " · " + esc(n.updated_at) : ""}${n.author ? " · " + esc(n.author) : ""}</div>
      ${n.description ? `<p><b>${esc(n.description)}</b></p>` : ""}
      ${n.sources.length ? `<div class="mut">Sources: ${n.sources.map((f) => `<code>${esc(f)}</code>`).join(" ")}</div>` : ""}
      <pre class="kn-body">${linkify(n.body)}</pre>
      ${n.outgoing.length ? `<h4>Links to</h4><ul class="kn-rel">${rel(n.outgoing, "→")}</ul>` : ""}
      ${n.incoming.length ? `<h4>Linked from</h4><ul class="kn-rel">${rel(n.incoming, "←")}</ul>` : ""}`;
    document.querySelectorAll("#kn-note .kn-link").forEach((a) => (a.onclick = (e) => { e.preventDefault(); open(a.dataset.id); }));
    if (state.graph?.nodes.some((x) => x.id === n.id)) draw();
  };

  const search = async () => {
    const q = document.querySelector("#kn-q").value.trim();
    const results = document.querySelector("#kn-results");
    if (!q) { results.innerHTML = ""; return; }
    const hits = await api("/knowledge/search?q=" + encodeURIComponent(q) + (state.region && state.region !== "kb" ? "&region=" + encodeURIComponent(state.region) : ""));
    results.innerHTML = hits.length ? hits.map((a) => `<div class="kn-hit" data-id="${esc(a.id)}"><b>${esc(a.title)}</b> <span class="tag">${esc(a.kind)}</span>
      <div class="mut">${esc(a.description)}</div></div>`).join("") : `<div class="mut">Nothing about “${esc(q)}”.</div>`;
    results.querySelectorAll(".kn-hit").forEach((d) => (d.onclick = () => open(d.dataset.id)));
  };

  let delay = null;
  document.querySelector("#kn-q").oninput = () => { clearTimeout(delay); delay = setTimeout(search, 250); };
  document.querySelector("#kn-region").onchange = async (e) => { state.region = e.target.value; await loadGraph(); search(); };

  // drag to pan, wheel to zoom
  let drag = null;
  svg.onpointerdown = (e) => { if (e.target.closest(".kn-node")) return; drag = { x: e.clientX, y: e.clientY, view: [...state.view] }; svg.setPointerCapture(e.pointerId); };
  svg.onpointermove = (e) => {
    if (!drag) return;
    const scale = state.view[2] / svg.clientWidth;
    state.view[0] = drag.view[0] - (e.clientX - drag.x) * scale;
    state.view[1] = drag.view[1] - (e.clientY - drag.y) * scale;
    applyView();
  };
  svg.onpointerup = () => (drag = null);
  svg.onwheel = (e) => {
    e.preventDefault();
    const f = e.deltaY > 0 ? 1.15 : 1 / 1.15, [x, y, w, h] = state.view;
    const r = svg.getBoundingClientRect(), px = x + ((e.clientX - r.left) / r.width) * w, py = y + ((e.clientY - r.top) / r.height) * h;
    state.view = [px - (px - x) * f, py - (py - y) * f, w * f, h * f];
    applyView();
  };

  await loadGraph();
  const g = await api("/knowledge/gaps");
  const n = g.errors.length + g.contradictions.length + g.expired.length + g.unconfirmed.length + g.orphans.length + g.no_description.length;
  document.querySelector("#kn-gaps").innerHTML = n ? `<details><summary>${g.errors.length ? `<span class="st err">${g.errors.length} error(s)</span> · ` : ""}${n} curation item(s)</summary><pre>${esc(g.text)}</pre></details>` : "Knowledge is clean.";
  if (state.selected) open(state.selected);
}
