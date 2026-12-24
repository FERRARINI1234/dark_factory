// Lineage da spec (#/specs/SPEC-012/lineage): números, caminho da spec, tarefas ao longo do tempo e commits.
// Todo texto que vem da API (títulos e mensagens de LLM) passa por esc().

const AO_VIVO = ["commit", "tarefa", "gate", "gate_abortado", "spec", "revisao", "qa", "aprovacao"];
const MARCA = {
  criada: "criada", iniciada: "iniciada", tentativa: "tentativa", commit: "commit", gate_ok: "gate ok",
  gate_falhou: "gate falhou", gate_abortado: "gate interrompido", devolvida: "devolvida", bloqueada: "bloqueada", travada: "travada",
};
const LEGENDA = ["criada", "tentativa", "commit", "gate_ok", "gate_falhou", "devolvida"];

let pedido = 0;
let espera = null;

const data = (iso) => new Date(iso).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const hora = (iso) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
const usd = (v) => "US$ " + Number(v || 0).toFixed(2).replace(".", ",");

function duracao(s) {
  const min = Math.round(s / 60);
  const h = Math.floor(min / 60);
  if (h >= 24) return `${Math.floor(h / 24)} d ${h % 24} h`;
  return h ? `${h} h ${String(min % 60).padStart(2, "0")}` : `${min} min`;
}

function numerosHTML(d, esc) {
  const n = d.numeros;
  const maior = n.custo.maior ? `${Math.round(n.custo.maior.fracao * 100)}% em ${esc(n.custo.maior.tarefa)}` : "";
  const cartoes = [
    ["Tarefas", n.tarefas.trabalho + n.tarefas.sistema, `${n.tarefas.trabalho} de trabalho · ${n.tarefas.sistema} de sistema`],
    ["Commits", n.commits.vigentes, `+${n.commits.adicionadas} −${n.commits.removidas} linhas${n.commits.substituidos ? ` · ${n.commits.substituidos} substituído(s)` : ""}`],
    ["Devoluções", n.devolucoes.total, esc(n.devolucoes.tarefas.join(" e "))],
    ["Gates", n.gates.ok + n.gates.falhou, `${n.gates.ok} ok · ${n.gates.falhou} falhou${n.gates.abortado ? ` · ${n.gates.abortado} interrompido(s)` : ""}`],
    ["Revisões do PR", n.revisoes.total, n.revisoes.pedidos_de_mudanca ? `${n.revisoes.pedidos_de_mudanca} pedido(s) de mudança` : ""],
    ["Duração", duracao(n.duracao_s), d.encerrada ? "demanda → merge" : "até agora"],
    ["Custo", usd(n.custo.total_usd), maior],
  ];
  return `<div class="l-numeros">${cartoes.map(([r, v, nota]) => `<div><small>${r}</small><b>${v}</b><span>${nota}</span></div>`).join("")}</div>`;
}

function etapasHTML(d, esc) {
  const quando = (et) => (et.fim ? `${hora(et.inicio)} – ${hora(et.fim)}` : data(et.inicio));
  return `<div class="l-caminho">${d.etapas.map((et) => `<div class="l-etapa${et.alerta ? " alerta" : ""}">
    <b>${esc(et.nome)}</b><small>${esc(quando(et))}</small><span>${esc(et.nota)}</span></div>`).join('<i aria-hidden="true">→</i>')}</div>`;
}

function tarefasHTML(d, esc) {
  const ini = new Date(d.inicio).getTime();
  const total = Math.max(new Date(d.fim).getTime() - ini, 1);
  const x = (iso) => Math.min(100, Math.max(0, ((new Date(iso).getTime() - ini) / total) * 100));
  const linhas = d.tarefas.map((t, i) => {
    const barra = t.inicio ? `<div class="l-barra" style="left:${x(t.inicio)}%;width:${Math.max(x(t.fim) - x(t.inicio), 0.5)}%"></div>` : "";
    const marcas = t.marcas.map((m, j) => `<button class="l-marca m-${esc(m.tipo)}" style="left:${x(m.em)}%" data-marca="${i}:${j}"
      title="${esc(`${MARCA[m.tipo] || m.tipo} · ${hora(m.em)} · ${m.texto}`)}" aria-label="${esc(`${t.id} ${MARCA[m.tipo] || m.tipo} às ${hora(m.em)}`)}"></button>`).join("");
    return `<div class="l-raia"><div class="l-rotulo"><b>${esc(t.id)}</b> ${esc(t.titulo)}
      <small>${esc(t.responsavel || "sem responsável")} · ${esc(t.resumo)}${t.custo_usd ? ` · ${usd(t.custo_usd)}` : ""}</small></div>
      <div class="l-trilho">${barra}${marcas}</div></div>`;
  }).join("");
  return `<div class="l-legenda">${LEGENDA.map((m) => `<span><i class="l-marca m-${m}"></i>${MARCA[m]}</span>`).join("")}</div>
    ${linhas || `<div class="vazio">Nenhuma tarefa ainda.</div>`}`;
}

function commitsHTML(d, esc) {
  if (!d.commits.length) return `<div class="vazio">${d.aviso ? esc(d.aviso) : "Nenhum commit ainda."}</div>`;
  const onde = d.spec.status === "mergeada" || d.spec.status === "arquivada" ? "na main" : "na integração";
  return d.commits.map((c, i) => {
    const sha = c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer"><code>${esc(c.curto)}</code></a>` : `<code>${esc(c.curto)}</code>`;
    const situacao = c.situacao === "vigente" ? `<span class="tag ok">${onde}</span>`
      : c.situacao === "pendente" ? `<span class="tag">em revisão</span>`
      : `<span class="tag sub">substituído · ${esc(c.motivo || "")}</span>`;
    return `<div class="l-commit${c.situacao === "substituido" ? " sub" : ""}">${sha}
      <button class="l-msg" data-commit="${i}">${esc(c.mensagem)}</button>${situacao}
      <small>${esc(c.autor)} · ${esc(hora(c.em))} · +${c.adicionadas} −${c.removidas}${c.tarefa ? ` · ${esc(c.tarefa)}` : ""}</small></div>`;
  }).join("");
}

// A visão macro: a spec virou estas tarefas, cada uma implementada neste commit, dentro deste PR.
function rastroHTML(d, esc) {
  const r = d.rastro;
  const pr = r.pr;
  const indice = new Map(d.commits.map((c, i) => [c.sha, i]));
  const SITUACAO = { aberto: "aberto", mergeado: "mergeado", fechado: "fechado sem merge" };
  const nome = pr.numero ? `PR #${esc(pr.numero)}` : "PR";
  const prHTML = !pr.url ? `<span class="mut">PR ainda não aberto</span>`
    : (/^https?:/.test(pr.url) ? `<a href="${esc(pr.url)}" target="_blank" rel="noopener noreferrer">${nome}</a>` : `<b>${nome}</b>`)
      + (pr.status ? ` <span class="tag${pr.status === "mergeado" ? " ok" : ""}">${esc(SITUACAO[pr.status] || pr.status)}</span>` : "")
      + (r.merge_sha ? ` <span class="mut">merge <code>${esc(r.merge_sha.slice(0, 7))}</code></span>` : "");
  const tarefas = r.tarefas.map((t) => {
    const shas = t.commits.map((c) => `<button class="l-sha" data-commit="${indice.get(c.sha)}" title="Detalhes do commit"><code>${esc(c.curto)}</code></button>`
      + (c.url ? ` <a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer" aria-label="Abrir ${esc(c.curto)} no host">↗</a>` : "")
      + (c.situacao === "pendente" ? ` <span class="tag">em revisão</span>` : "")).join(" ");
    return `<li><span class="l-tid">${esc(t.id)}</span> <span class="l-ttit">${esc(t.titulo)}</span>
      <span class="l-pontos" aria-hidden="true"></span><span class="l-shas">${shas || `<span class="mut">${t.status === "done" ? "sem commit registrado" : "sem commit ainda"}</span>`}</span>
      ${t.devolucoes ? `<small class="mut">${t.devolucoes} devolução(ões)</small>` : ""}</li>`;
  }).join("");
  return `<div class="l-rastro"><div><b>${esc(d.spec.id)}</b> · ${esc(d.spec.titulo)}</div>
    <div class="l-pr">${prHTML}</div>
    <ul>${tarefas || `<li class="mut">Nenhuma tarefa ainda.</li>`}</ul></div>`;
}

function abrirMarca(t, m, esc) {
  const d = document.querySelector("#drawer");
  d.innerHTML = `<button class="btn" style="float:right" id="fechar" aria-label="Fechar">✕</button>
    <h2>${esc(t.id)} · ${esc(MARCA[m.tipo] || m.tipo)}</h2><div class="mut">${esc(t.titulo)}</div>
    <div class="kv"><span>Quando</span><span>${esc(data(m.em))}</span><span>O que houve</span><span>${esc(m.texto)}</span>
    ${m.sha ? `<span>Commit</span><span><code>${esc(m.sha)}</code></span>` : ""}</div>`;
  d.classList.add("open");
  d.querySelector("#fechar").onclick = () => d.classList.remove("open");
  d.querySelector("#fechar").focus();
}

function abrirCommit(c, esc) {
  const d = document.querySelector("#drawer");
  d.innerHTML = `<button class="btn" style="float:right" id="fechar" aria-label="Fechar">✕</button>
    <h2><code>${esc(c.curto)}</code> ${esc(c.mensagem)}</h2>
    <div class="kv"><span>SHA</span><span><code>${esc(c.sha)}</code></span><span>Tarefa</span><span>${esc(c.tarefa || "—")}</span>
    <span>Autor</span><span>${esc(c.autor)}</span><span>Quando</span><span>${esc(data(c.em))}</span>
    <span>Linhas</span><span>+${c.adicionadas} −${c.removidas}</span>
    <span>Situação</span><span>${c.situacao === "substituido" ? `substituído · ${esc(c.motivo || "")}` : c.situacao === "pendente" ? "em revisão" : "vigente"}</span>
    ${c.url ? `<span>No host</span><span><a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">abrir o commit</a></span>` : ""}</div>
    <h3>Arquivos (${c.arquivos.length})</h3><pre class="md">${esc(c.arquivos.join("\n") || "—")}</pre>`;
  d.classList.add("open");
  d.querySelector("#fechar").onclick = () => d.classList.remove("open");
  d.querySelector("#fechar").focus();
}

export async function telaLineage(ctx) {
  const { app, api, esc, estado, specId } = ctx;
  const n = ++pedido;
  const rota = ctx.rota || (ctx.rota = location.hash); // a rota desta tela, guardada na 1ª vez
  const d = await api(`/specs/${encodeURIComponent(specId)}/lineage`);
  if (n !== pedido || location.hash !== rota) return;
  const s = d.spec;
  const merge = d.etapas.find((et) => et.nome === "Merge");
  app.innerHTML = `<div class="mut l-trilha"><a href="#/specs">Specs</a> › ${esc(s.id)} › Lineage</div>
    <h1>${esc(s.id)} · ${esc(s.titulo)}</h1>
    <div class="mut">${esc(s.status.replaceAll("_", " "))} · demanda de ${esc(data(d.inicio))}${merge ? ` · merge em ${esc(data(merge.inicio))}` : d.encerrada ? "" : " · em andamento"}
      ${s.pr && /^https?:/.test(s.pr) ? ` · <a href="${esc(s.pr)}" target="_blank" rel="noopener noreferrer">PR</a>` : ""}</div>
    ${d.aviso ? `<div class="l-aviso">${esc(d.aviso)}</div>` : ""}
    <section class="card l-sec"><h2>Rastro <small class="mut">spec → PR → tarefas → commit de cada tarefa</small></h2>${rastroHTML(d, esc)}</section>
    ${numerosHTML(d, esc)}
    <section class="card l-sec"><h2>Caminho da spec</h2>${etapasHTML(d, esc)}</section>
    <section class="card l-sec"><h2>Tarefas ao longo do tempo <small class="mut">${esc(hora(d.inicio))} → ${esc(hora(d.fim))}</small></h2>${tarefasHTML(d, esc)}</section>
    <details class="card l-sec l-hist"><summary><h2>Todos os commits <small class="mut">${d.numeros.commits.vigentes} vigente(s)${d.numeros.commits.substituidos ? `, ${d.numeros.commits.substituidos} substituído(s)` : ""}</small></h2></summary>
      ${commitsHTML(d, esc)}</details>`;
  app.querySelectorAll("[data-marca]").forEach((b) => (b.onclick = () => {
    const [i, j] = b.dataset.marca.split(":").map(Number);
    abrirMarca(d.tarefas[i], d.tarefas[i].marcas[j], esc);
  }));
  app.querySelectorAll("[data-commit]").forEach((b) => (b.onclick = () => abrirCommit(d.commits[Number(b.dataset.commit)], esc)));
  clearTimeout(espera);
  if (d.encerrada) { estado.aoEvento = null; return; }
  estado.aoEvento = (tipo, dados) => {
    if (!AO_VIVO.includes(tipo) || String(dados?.spec || "").toUpperCase() !== s.id) return;
    clearTimeout(espera);
    espera = setTimeout(() => {
      if (location.hash === rota) telaLineage(ctx).catch((e) => console.error("lineage:", e));
    }, 300);
  };
}
