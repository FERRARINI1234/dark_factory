// Aba Cérebro: grafo navegável das notas (layout de forças simples, sem biblioteca), busca, filtros e leitura.
const CORES = { cerebro: "#5ec3f2", personas: "#a78bfa", repo: "#3ecf8e" };
const corDe = (regiao) => CORES[regiao] || "#f5a524";

function layout(nos, arestas, largura, altura) {
  // Fruchterman-Reingold: repulsão k²/d entre todos, atração d²/k nas arestas, gravidade ao centro e
  // deslocamento limitado por uma temperatura que esfria. Determinístico (posições iniciais em espiral).
  const cx = largura / 2, cy = altura / 2;
  const pos = new Map(nos.map((n, i) => {
    const a = i * 2.399963, r = 18 * Math.sqrt(i + 1);
    return [n.id, { x: cx + Math.cos(a) * r, y: cy + Math.sin(a) * r, dx: 0, dy: 0 }];
  }));
  const lista = [...pos.values()];
  const k = Math.sqrt((largura * altura) / Math.max(nos.length, 1)) * 0.45;
  const passos = nos.length > 300 ? 80 : 200;
  let temp = largura / 8;
  for (let t = 0; t < passos; t++) {
    for (const p of lista) { p.dx = 0; p.dy = 0; }
    for (let i = 0; i < lista.length; i++) {
      const p = lista[i];
      for (let j = i + 1; j < lista.length; j++) {
        const q = lista[j];
        const ex = p.x - q.x, ey = p.y - q.y, d = Math.max(Math.hypot(ex, ey), 0.5), f = (k * k) / d / d;
        p.dx += ex * f; p.dy += ey * f; q.dx -= ex * f; q.dy -= ey * f;
      }
    }
    for (const a of arestas) {
      const p = pos.get(a.origem), q = pos.get(a.destino);
      const ex = p.x - q.x, ey = p.y - q.y, d = Math.max(Math.hypot(ex, ey), 0.5), f = d / k;
      p.dx -= ex * f; p.dy -= ey * f; q.dx += ex * f; q.dy += ey * f;
    }
    for (const p of lista) {
      const ex = p.x - cx, ey = p.y - cy, d = Math.max(Math.hypot(ex, ey), 0.5), f = (0.08 * d) / k;
      p.dx -= ex * f; p.dy -= ey * f;
      const m = Math.max(Math.hypot(p.dx, p.dy), 0.01), passo = Math.min(m, temp);
      p.x += (p.dx / m) * passo; p.y += (p.dy / m) * passo;
    }
    temp = Math.max(temp * 0.97, 0.5);
  }
  return pos;
}

function enquadrar(pos) {
  const ps = [...pos.values()], margem = 60;
  const xs = ps.map((p) => p.x), ys = ps.map((p) => p.y);
  const x0 = Math.min(...xs) - margem, y0 = Math.min(...ys) - margem;
  const w = Math.max(Math.max(...xs) + margem * 3 - x0, 300), h = Math.max(Math.max(...ys) + margem - y0, 220);
  return [x0, y0, w, h];
}

export async function telaCerebro({ app, api, esc, arg }) {
  const estado = { regiao: "", selecionado: arg ? decodeURIComponent(arg) : null, grafo: null, pos: null, vista: null };
  app.innerHTML = `<h1>Cérebro</h1><div class="cerebro">
    <aside class="cb-lado">
      <input type="text" id="cb-q" placeholder="Buscar: regra, módulo, decisão…">
      <select id="cb-regiao"><option value="">Todas as regiões</option><option value="cerebro">cérebro</option>
        <option value="personas">personas</option><option value="repo">repositório</option><option value="kb">KBs externas</option></select>
      <div id="cb-res" class="cb-res"></div>
      <div id="cb-lacunas" class="cb-lacunas mut"></div>
    </aside>
    <div class="cb-tela"><svg id="cb-svg"></svg><div id="cb-info" class="mut"></div></div>
    <article id="cb-nota" class="cb-nota"><div class="vazio">Clique num nó ou busque um assunto.</div></article>
  </div>`;
  const svg = document.querySelector("#cb-svg");

  const desenhar = () => {
    const { nos, arestas } = estado.grafo;
    const vizinhos = new Set();
    if (estado.selecionado) arestas.forEach((a) => {
      if (a.origem === estado.selecionado) vizinhos.add(a.destino);
      if (a.destino === estado.selecionado) vizinhos.add(a.origem);
    });
    const foco = (id) => !estado.selecionado || id === estado.selecionado || vizinhos.has(id);
    const linhas = arestas.map((a) => {
      const p = estado.pos.get(a.origem), q = estado.pos.get(a.destino);
      const ativa = estado.selecionado && (a.origem === estado.selecionado || a.destino === estado.selecionado);
      return `<line x1="${p.x}" y1="${p.y}" x2="${q.x}" y2="${q.y}" class="${ativa ? "on" : foco(a.origem) && foco(a.destino) ? "" : "apagada"}"><title>${esc(a.tipo)}</title></line>`;
    }).join("");
    const circulos = nos.map((n) => {
      const p = estado.pos.get(n.id), r = 4 + Math.min(10, Math.sqrt(n.grau) * 2);
      const sel = n.id === estado.selecionado;
      const rotulo = sel || vizinhos.has(n.id) || n.grau >= 4 || n.tipo === "mapa";
      return `<g class="cb-no ${foco(n.id) ? "" : "apagada"} ${sel ? "sel" : ""}" data-id="${esc(n.id)}">
        <circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${corDe(n.regiao.split(":")[0])}"><title>${esc(n.titulo)} (${esc(n.tipo)})</title></circle>
        ${rotulo ? `<text x="${p.x + r + 3}" y="${p.y + 4}">${esc(n.titulo.slice(0, 40))}</text>` : ""}</g>`;
    }).join("");
    svg.innerHTML = `<g id="cb-mundo">${linhas}${circulos}</g>`;
    aplicarVista();
    svg.querySelectorAll(".cb-no").forEach((g) => (g.onclick = () => abrir(g.dataset.id)));
  };

  const aplicarVista = () => {
    svg.setAttribute("viewBox", estado.vista.join(" "));
    svg.style.setProperty("--cb-fonte", (estado.vista[2] / Math.max(svg.clientWidth, 1)) * 12 + "px");
  };

  const carregarGrafo = async () => {
    estado.grafo = await api("/cerebro/grafo" + (estado.regiao ? "?regiao=" + encodeURIComponent(estado.regiao) : ""));
    const { nos, arestas, total, cortado, quebrados } = estado.grafo;
    estado.pos = layout(nos, arestas, 1000, 700);
    estado.vista = nos.length ? enquadrar(estado.pos) : [0, 0, 1000, 700];
    document.querySelector("#cb-info").textContent = `${nos.length} nós${cortado ? ` (dos ${total}, os mais ligados)` : ""} · ${arestas.length} ligações` + (quebrados ? ` · ${quebrados} link(s) quebrado(s)` : "");
    if (!nos.length) { svg.innerHTML = ""; return; }
    desenhar();
  };

  const linkar = (texto) => esc(texto).replace(/\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g, (_, alvo, rotulo) =>
    `<a href="#" class="cb-link" data-id="${alvo.trim()}">${rotulo || alvo}</a>`);

  const abrir = async (id) => {
    let n;
    try { n = await api("/cerebro/no?id=" + encodeURIComponent(id)); }
    catch (e) { document.querySelector("#cb-nota").innerHTML = `<div class="st err">${esc(e.message)}</div>`; return; }
    estado.selecionado = n.id;
    history.replaceState(null, "", "#/cerebro/" + encodeURIComponent(n.id));
    const rel = (lista, seta) => lista.map((r) => `<li><span class="tag">${esc(r.tipo)}</span> ${seta} <a href="#" class="cb-link" data-id="${esc(r.id)}">${esc(r.titulo)}</a></li>`).join("");
    document.querySelector("#cb-nota").innerHTML = `<h2>${esc(n.titulo)}</h2>
      <div><span class="tag">${esc(n.tipo)}</span><span class="tag" style="color:${corDe(n.regiao.split(":")[0])}">${esc(n.regiao)}</span>
      <span class="tag">${esc(n.confianca)}</span>${n.somente_leitura ? '<span class="tag">só leitura</span>' : ""}</div>
      <div class="mut"><code>${esc(n.id)}</code>${n.atualizado_em ? " · " + esc(n.atualizado_em) : ""}${n.autor ? " · " + esc(n.autor) : ""}</div>
      ${n.descricao ? `<p><b>${esc(n.descricao)}</b></p>` : ""}
      ${n.fontes.length ? `<div class="mut">Fontes: ${n.fontes.map((f) => `<code>${esc(f)}</code>`).join(" ")}</div>` : ""}
      <pre class="cb-corpo">${linkar(n.corpo)}</pre>
      ${n.saida.length ? `<h4>Liga a</h4><ul class="cb-rel">${rel(n.saida, "→")}</ul>` : ""}
      ${n.entrada.length ? `<h4>Ligado por</h4><ul class="cb-rel">${rel(n.entrada, "←")}</ul>` : ""}`;
    document.querySelectorAll("#cb-nota .cb-link").forEach((a) => (a.onclick = (e) => { e.preventDefault(); abrir(a.dataset.id); }));
    if (estado.grafo?.nos.some((x) => x.id === n.id)) desenhar();
  };

  const buscar = async () => {
    const q = document.querySelector("#cb-q").value.trim();
    const res = document.querySelector("#cb-res");
    if (!q) { res.innerHTML = ""; return; }
    const achados = await api("/cerebro/busca?q=" + encodeURIComponent(q) + (estado.regiao && estado.regiao !== "kb" ? "&regiao=" + encodeURIComponent(estado.regiao) : ""));
    res.innerHTML = achados.length ? achados.map((a) => `<div class="cb-achado" data-id="${esc(a.id)}"><b>${esc(a.titulo)}</b> <span class="tag">${esc(a.tipo)}</span>
      <div class="mut">${esc(a.descricao)}</div></div>`).join("") : `<div class="mut">Nada sobre “${esc(q)}”.</div>`;
    res.querySelectorAll(".cb-achado").forEach((d) => (d.onclick = () => abrir(d.dataset.id)));
  };

  let atraso = null;
  document.querySelector("#cb-q").oninput = () => { clearTimeout(atraso); atraso = setTimeout(buscar, 250); };
  document.querySelector("#cb-regiao").onchange = async (e) => { estado.regiao = e.target.value; await carregarGrafo(); buscar(); };

  // arrastar para mover, roda para aproximar
  let arrasto = null;
  svg.onpointerdown = (e) => { if (e.target.closest(".cb-no")) return; arrasto = { x: e.clientX, y: e.clientY, vista: [...estado.vista] }; svg.setPointerCapture(e.pointerId); };
  svg.onpointermove = (e) => {
    if (!arrasto) return;
    const escala = estado.vista[2] / svg.clientWidth;
    estado.vista[0] = arrasto.vista[0] - (e.clientX - arrasto.x) * escala;
    estado.vista[1] = arrasto.vista[1] - (e.clientY - arrasto.y) * escala;
    aplicarVista();
  };
  svg.onpointerup = () => (arrasto = null);
  svg.onwheel = (e) => {
    e.preventDefault();
    const f = e.deltaY > 0 ? 1.15 : 1 / 1.15, [x, y, w, h] = estado.vista;
    const r = svg.getBoundingClientRect(), px = x + ((e.clientX - r.left) / r.width) * w, py = y + ((e.clientY - r.top) / r.height) * h;
    estado.vista = [px - (px - x) * f, py - (py - y) * f, w * f, h * f];
    aplicarVista();
  };

  await carregarGrafo();
  const l = await api("/cerebro/lacunas");
  const n = l.erros.length + l.contradicoes.length + l.vencidas.length + l.a_confirmar.length + l.orfaos.length + l.sem_descricao.length;
  document.querySelector("#cb-lacunas").innerHTML = n ? `<details><summary>${l.erros.length ? `<span class="st err">${l.erros.length} erro(s)</span> · ` : ""}${n} pendência(s) de curadoria</summary><pre>${esc(l.texto)}</pre></details>` : "Cérebro limpo.";
  if (estado.selecionado) abrir(estado.selecionado);
}
