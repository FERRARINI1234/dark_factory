// Aba Quadro: todas as tarefas das specs abertas, por status, ao vivo. Só leitura: quem move tarefa é o fluxo.
const sel = { spec: "", responsavel: "", soAndamento: false, raias: false, mostrarFeitas: false };
const FEITAS_VISIVEIS = 3;
const ATUALIZAR_MS = 60000;
let relogio = null;
let espera = null;
let pedido = 0; // só a resposta do pedido mais recente desenha o quadro

function ha(desde, agora) {
  if (!desde) return "—";
  const min = Math.max(0, Math.floor((agora - new Date(desde)) / 60000));
  if (min < 60) return `há ${min} min`;
  const h = Math.floor(min / 60);
  return h < 24 ? `há ${h} h${min % 60 ? ` ${min % 60} min` : ""}` : `há ${Math.floor(h / 24)} d ${h % 24} h`;
}

function filtrar(cartoes) {
  return cartoes.filter((c) => (!sel.spec || c.spec === sel.spec) && (!sel.responsavel || c.responsavel?.uuid === sel.responsavel));
}

function cartaoHTML(c, specs, agora, esc) {
  const quem = c.responsavel ? `${esc(c.responsavel.nome)} · ${esc(c.responsavel.provedor)}` : "sem responsável";
  const inicial = c.responsavel ? esc(c.responsavel.nome.slice(0, 1).toUpperCase()) : "?";
  const selos = [
    c.gate_rodando ? `<div class="q-selo live">gate rodando · ${esc(c.gate_rodando)}</div>` : "",
    c.persona_travada ? `<div class="q-selo err">persona travada</div>` : "",
    c.motivo_parada && !c.persona_travada ? `<div class="q-selo wait">parada: ${esc(c.motivo_parada)}</div>` : "",
    c.bloqueio ? `<div class="q-selo err">${esc(c.bloqueio)}</div>` : "",
    c.aguardando_revisao ? `<div class="q-selo">aguardando revisão</div>` : "",
  ].join("");
  return `<button class="q-cartao${c.parada ? " parada" : ""}${c.status === "block" ? " bloq" : ""}" data-spec="${esc(c.spec)}" data-tarefa="${esc(c.tarefa)}"
      title="${esc(specs[c.spec] || "")}">
    <div class="q-topo"><code>${esc(c.tarefa)}</code><span class="tag q-spec">${esc(c.spec)}</span>${c.sistema ? `<span class="tag">sistema</span>` : ""}</div>
    <div class="q-titulo">${esc(c.titulo)}</div>
    <div class="q-rodape"><span class="q-avatar" aria-hidden="true">${inicial}</span><span>${quem}</span>
      <span class="q-tempo">${esc(c.status === "done" ? "feita " + ha(c.desde, agora) : ha(c.desde, agora))}</span></div>
    ${selos}</button>`;
}

function colunaHTML(col, specs, agora, esc) {
  let cartoes = filtrar(col.cartoes);
  let recolhidas = 0;
  if (col.status === "done") {
    cartoes = [...cartoes].sort((a, b) => String(b.desde || "").localeCompare(String(a.desde || "")));
    if (!sel.mostrarFeitas && cartoes.length > FEITAS_VISIVEIS) {
      recolhidas = cartoes.length - FEITAS_VISIVEIS;
      cartoes = cartoes.slice(0, FEITAS_VISIVEIS);
    }
  }
  const apagada = sel.soAndamento && col.status !== "doing";
  return `<section class="q-col q-${col.status}${apagada ? " apagada" : ""}" aria-label="${esc(col.rotulo)}">
    <h2><i></i>${esc(col.rotulo)}<span class="q-conta">${cartoes.length + recolhidas}</span></h2>
    ${cartoes.map((c) => cartaoHTML(c, specs, agora, esc)).join("") || `<div class="q-nada">nada aqui</div>`}
    ${recolhidas ? `<button class="q-mais" data-feitas="1">+ ${recolhidas} feitas · mostrar</button>` : ""}
    ${col.status === "done" && sel.mostrarFeitas && cartoes.length > FEITAS_VISIVEIS ? `<button class="q-mais" data-feitas="0">recolher feitas</button>` : ""}
  </section>`;
}

function wipHTML(colunas, esc) {
  const doing = filtrar(colunas.find((c) => c.status === "doing")?.cartoes || []);
  const por = new Map();
  doing.forEach((c) => c.responsavel && por.set(c.responsavel.nome, (por.get(c.responsavel.nome) || 0) + 1));
  if (!por.size) return "";
  return `<div class="q-wip"><span class="mut">Em andamento por persona:</span>${[...por].map(([n, k]) => `<span class="pill">${esc(n)} <b>${k}</b></span>`).join("")}</div>`;
}

function gradeHTML(colunas, specs, agora, esc) {
  return `<div class="q-grade">${colunas.map((col) => colunaHTML(col, specs, agora, esc)).join("")}</div>`;
}

function raiasHTML(q, specs, agora, esc) {
  const ids = q.specs.map((s) => s.id).filter((id) => !sel.spec || id === sel.spec);
  return ids.map((id) => {
    const colunas = q.colunas.map((col) => ({ ...col, cartoes: col.cartoes.filter((c) => c.spec === id) }));
    return `<div class="q-raia"><h3>${esc(id)} · ${esc(specs[id])}</h3>${gradeHTML(colunas, specs, agora, esc)}</div>`;
  }).join("");
}

const ROTULO_STATUS = { todo: "A fazer", doing: "Em andamento", block: "Bloqueada", done: "Feita" };

async function abrirTarefa({ api, esc, abrirLinhaDoTempo }, spec, tarefa) {
  const t = await api(`/specs/${encodeURIComponent(spec)}/tarefas/${encodeURIComponent(tarefa)}`);
  const d = document.querySelector("#drawer");
  const r = t.responsavel;
  d.innerHTML = `<button class="btn" style="float:right" id="fechar" aria-label="Fechar">✕</button>
    <h2>${esc(t.spec)} / ${esc(t.tarefa)}</h2><div class="q-titulo">${esc(t.titulo)}</div>
    <div class="toolbar">
      ${r ? `<button class="btn pri" id="q-chat">Conversar com ${esc(r.nome)}</button>` : ""}
      <button class="btn" id="q-linha">Linha do tempo da spec</button>
      <a class="btn" href="#/specs/${encodeURIComponent(t.spec)}/lineage">Lineage da spec</a>
    </div>
    <div class="kv"><span>Status</span><span>${esc(ROTULO_STATUS[t.status] || t.status)}${t.desde ? ` · ${esc(ha(t.desde, new Date()))}` : ""}</span>
      <span>Responsável</span><span>${r ? `${esc(r.nome)} · ${esc(r.provedor)} · ${esc(r.modelo)}` : "—"}</span>
      ${t.sistema ? `<span>Sistema</span><span>${esc(t.sistema)}</span>` : ""}
      ${t.depende_de.length ? `<span>Depende de</span><span>${esc(t.depende_de.join(", "))}</span>` : ""}
      ${t.commit ? `<span>Commit</span><span><code>${esc(t.commit.slice(0, 12))}</code></span>` : ""}
      ${t.gate_rodando ? `<span>Gate</span><span class="st live">rodando · ${esc(t.gate_rodando)}</span>` : ""}
      ${t.motivo_parada ? `<span>Parada</span><span class="st wait">${esc(t.motivo_parada)}</span>` : ""}
      ${t.bloqueio ? `<span>Bloqueio</span><span class="st err">${esc(t.bloqueio)}</span>` : ""}</div>
    <h3>Histórico</h3>
    ${t.eventos.length ? `<ol class="linha">${t.eventos.map((ev) => `<li><small>${esc(ev.em.slice(5, 16).replace("T", " "))}</small>
      <span class="tag">${esc(ev.tipo)}</span> ${esc(ev.texto)}</li>`).join("")}</ol>`
      : `<div class="vazio">Sem eventos gravados para esta tarefa.</div>`}
    <h3>Descrição</h3><pre class="md">${esc(t.corpo || "—")}</pre>`;
  d.classList.add("open");
  d.querySelector("#fechar").onclick = () => d.classList.remove("open");
  d.querySelector("#q-linha").onclick = () => abrirLinhaDoTempo(t.spec);
  if (r) d.querySelector("#q-chat").onclick = () => window.open(location.pathname + "#/chat/" + r.uuid, "_blank");
  d.querySelector("#fechar").focus();
}

function opcoes(lista, atual, esc) {
  return lista.map(([v, r]) => `<option value="${esc(v)}"${v === atual ? " selected" : ""}>${esc(r)}</option>`).join("");
}

export async function telaQuadro(ctx) {
  const { app, api, esc, estado } = ctx;
  const n = ++pedido;
  const q = await api("/quadro");
  if (n !== pedido || !location.hash.startsWith("#/quadro")) return;
  const agora = new Date();
  const specs = Object.fromEntries(q.specs.map((s) => [s.id, s.titulo]));
  const total = q.colunas.reduce((n, c) => n + c.cartoes.length, 0);
  const responsaveis = new Map();
  q.colunas.forEach((col) => col.cartoes.forEach((c) => c.responsavel && responsaveis.set(c.responsavel.uuid, c.responsavel.nome)));
  if (sel.spec && !specs[sel.spec]) sel.spec = "";
  if (sel.responsavel && !responsaveis.has(sel.responsavel)) sel.responsavel = "";
  const horas = (s) => (s == null ? "desligado" : `${Math.round(s / 360) / 10} h`);
  const botao = (chave, rotulo) => `<button class="btn${sel[chave] ? " on" : ""}" data-alterna="${chave}" aria-pressed="${sel[chave]}">${rotulo}</button>`;

  app.innerHTML = `<div class="q-cabeca"><div><h1>Quadro</h1>
      <div class="mut">${q.specs.length} specs abertas · ${total} tarefas · atualizado ${agora.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}</div></div>
    <div class="sp"></div>
    <div class="q-filtros">
      <label>Spec<select id="q-spec">${opcoes([["", "Todas"], ...q.specs.map((s) => [s.id, `${s.id} · ${s.titulo}`])], sel.spec, esc)}</select></label>
      <label>Responsável<select id="q-resp">${opcoes([["", "Todos"], ...responsaveis], sel.responsavel, esc)}</select></label>
      ${botao("soAndamento", "Só em andamento")}${botao("raias", "Raias por spec")}
    </div></div>
    ${q.specs.length ? wipHTML(q.colunas, esc) + (sel.raias ? raiasHTML(q, specs, agora, esc) : gradeHTML(q.colunas, specs, agora, esc))
      : `<div class="vazio">Nenhuma spec aberta. Mande uma demanda: o Supervisor transforma em spec e tarefas, e elas aparecem aqui.</div>`}
    <p class="mut q-nota">Parada: em andamento sem atividade (da tarefa ou da persona dona) há mais de ${horas(q.limites.andamento_s)}, bloqueada há mais de ${horas(q.limites.bloqueada_s)},
      ou responsável travado. O quadro não move tarefas: quem muda o status é o fluxo. Clique num cartão para ver o histórico e falar com o responsável.</p>`;

  const redesenhar = () => telaQuadro(ctx).catch((e) => console.error("quadro:", e));
  // não redesenha sozinho com um filtro aberto: trocar o HTML fecharia a lista no meio da escolha
  const sozinho = () => { if (!document.activeElement?.closest(".q-filtros")) redesenhar(); };
  app.querySelector("#q-spec").onchange = (e) => { sel.spec = e.target.value; redesenhar(); };
  app.querySelector("#q-resp").onchange = (e) => { sel.responsavel = e.target.value; redesenhar(); };
  app.querySelectorAll("[data-alterna]").forEach((b) => (b.onclick = () => { sel[b.dataset.alterna] = !sel[b.dataset.alterna]; redesenhar(); }));
  app.querySelectorAll("[data-feitas]").forEach((b) => (b.onclick = () => { sel.mostrarFeitas = b.dataset.feitas === "1"; redesenhar(); }));
  app.querySelectorAll(".q-cartao").forEach((b) => (b.onclick = () => abrirTarefa(ctx, b.dataset.spec, b.dataset.tarefa).catch((e) => console.error("tarefa:", e))));

  estado.aoEvento = (tipo) => {
    if (!["tarefa", "gate", "gate_inicio", "gate_abortado", "persona", "spec"].includes(tipo)) return;
    clearTimeout(espera);
    espera = setTimeout(sozinho, 300);
  };
  clearInterval(relogio);
  relogio = setInterval(() => {
    if (location.hash.startsWith("#/quadro")) sozinho();
    else clearInterval(relogio);
  }, ATUALIZAR_MS);
}
