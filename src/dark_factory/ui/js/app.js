// dark_factory UI — telas do mock validado, com dados de /api e eventos ao vivo de /api/events.
import { telaCerebro } from "./cerebro.js";
import { telaMetricas } from "./metricas.js";
import { telaLineage } from "./lineage.js";
import { telaQuadro } from "./quadro.js";
import { telaRelatorio } from "./relatorio.js";

const $ = (sel) => document.querySelector(sel);
const app = $("#app");
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const usd = (v) => "US$ " + Number(v || 0).toFixed(2);
const kt = (v) => Number(v || 0).toLocaleString("pt-BR");
const STATUS = ["todo", "doing", "block", "done"];

const rotuloStatus = (st) => (st || "ociosa").replaceAll("_", " ");
const classeStatus = (st) => ({ trabalhando: "live", travada: "err", retomando: "wait", alertada: "wait" })[st] || "idle";

async function api(caminho, opcoes = {}) {
  const r = await fetch("/api" + caminho, {
    headers: { "Content-Type": "application/json" },
    ...opcoes,
    body: opcoes.body ? JSON.stringify(opcoes.body) : undefined,
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

const estado = { fabrica: null, personas: [], feed: [] };
const nomeDe = (uuid) => estado.personas.find((p) => p.uuid === uuid)?.nome || uuid || "—";

async function recarregar() {
  [estado.fabrica, estado.personas] = await Promise.all([api("/fabrica"), api("/personas")]);
  $("#titulo").textContent = "dark_factory · " + estado.fabrica.nome;
  $("#bt-pausa").textContent = estado.fabrica.pausada ? "Retomar fábrica" : "Pausar fábrica";
}

// ---------- telas ----------
const telas = {
  async metricas(arg) {
    await telaMetricas({ app, api, esc, arg });
  },
  async relatorio() {
    await telaRelatorio({ app, api, esc });
  },

  async cerebro(arg) {
    await telaCerebro({ app, api, esc, arg });
  },

  async quadro() {
    await telaQuadro({ app, api, esc, estado, abrirLinhaDoTempo });
  },

  async fabrica() {
    const f = estado.fabrica;
    const specs = await api("/specs");
    const ativas = estado.personas.filter((p) => p.estado?.status === "trabalhando").length;
    app.innerHTML = `<h1>${esc(f.nome)}</h1><div class="mut">${esc(f.descricao || "")}</div>
      <div class="kpis"><div><small>Personas</small><span>${estado.personas.length}</span></div>
      <div><small>Trabalhando agora</small><span>${ativas}</span></div>
      <div><small>Specs</small><span>${specs.length}</span></div>
      <div><small>Gasto total</small><span>${usd(f.custo_total_usd)}</span></div>
      <div><small>Teto</small><span>${f.teto_gasto_usd ? usd(f.teto_gasto_usd) : "—"}</span></div></div>
      <div class="kv"><span>Repositório alvo</span><span><code>${esc(f.repo_alvo)}</code> · base <code>${esc(f.branch_base)}</code></span>
      <span>Supervisor</span><span>${esc(nomeDe(f.supervisor))}</span><span>Revisor de PR</span><span>${esc(nomeDe(f.revisor_pr))}</span>
      <span>QA</span><span>${f.qa ? esc(nomeDe(f.qa)) : "—"}${f.comando_qa ? ` · <code>${esc(f.comando_qa)}</code>` : ""}</span>
      <span>Paralelismo</span><span>${f.paralelismo_max} sessões</span>
      <span>Situação</span><span class="st ${f.pausada ? "wait" : "live"}">${f.pausada ? "pausada · " + esc(f.motivo) : "rodando"}</span>
      <span>Avisos no navegador</span><span><button class="btn" id="bt-avisos">${avisosLigados() ? "Desligar" : "Ligar"}</button>
      <span class="mut">persona travada, gate falhando, teto de gasto, PR aberto, merge</span></span></div>`;
    $("#bt-avisos").onclick = async () => {
      if (avisosLigados()) localStorage.removeItem("df-avisos");
      else if ("Notification" in window && (await Notification.requestPermission()) === "granted") localStorage.setItem("df-avisos", "1");
      rotear();
    };
  },

  async specs(arg, sub) {
    if (arg && sub === "lineage") return telaLineage({ app, api, esc, estado, specId: decodeURIComponent(arg) });
    const specs = await api("/specs");
    if (!specs.length) {
      app.innerHTML = `<h1>Specs</h1><div class="vazio">Nenhuma spec ainda. Mande uma demanda: o Supervisor transforma em spec e tarefas.</div>`;
      return;
    }
    app.innerHTML = `<h1>Specs</h1>` + specs.map((s) => `<div class="card" style="margin-bottom:14px">
      <h3>${esc(s.id)} · ${esc(s.titulo)} <button class="btn" data-linha="${esc(s.id)}">Linha do tempo</button>
        <a class="btn" href="#/specs/${encodeURIComponent(s.id)}/lineage">Lineage</a></h3>
      <div class="mut">status <b>${esc(s.status)}</b> · dono ${esc(nomeDe(s.dono))}${s.pr?.url ? ` · PR <code>${esc(s.pr.url)}</code> (${esc(s.pr.status)})` : ""}</div>
      ${s.bloqueada_orcamento ? `<div class="toolbar"><span class="st err">bloqueada pelo teto de gasto</span><button class="btn" data-liberar="${esc(s.id)}">Liberar mais US$</button></div>` : ""}
      ${s.status === "aguardando_dono" ? (estado.fabrica.aprovacao === "dono"
        ? `<div class="toolbar"><button class="btn pri" data-aprovar="${esc(s.id)}">Aprovar merge</button><button class="btn danger" data-reprovar="${esc(s.id)}">Reprovar</button></div>`
        : `<div class="st wait">O revisor aprovou: faça o merge no host; a fábrica segue sozinha.</div>`) : ""}
      <div class="kanban">${STATUS.map((st) => `<div class="col"><h4>${st}</h4>${s.tarefas.filter((t) => t.status === st).map((t) => `
        <div class="t"><b>${esc(t.id)}</b> ${esc(t.titulo)}<br><span class="mut">${esc(nomeDe(t.responsavel))}</span>
        ${t.aguardando_revisao ? '<span class="tag">revisão</span>' : ""}${t.bloqueio ? `<div class="st err">${esc(t.bloqueio)}</div>` : ""}
        ${t.commit ? `<div><code>${esc(t.commit.slice(0, 8))}</code></div>` : ""}</div>`).join("")}</div>`).join("")}</div></div>`).join("");
    app.querySelectorAll("[data-linha]").forEach((b) => (b.onclick = () => abrirLinhaDoTempo(b.dataset.linha)));
    const decidir = async (id, aprovar, motivos = []) => {
      try { await api(`/specs/${encodeURIComponent(id)}/aprovacao`, { method: "POST", body: { aprovar, motivos } }); }
      catch (e) { alert(e.message); }
      rotear();
    };
    app.querySelectorAll("[data-liberar]").forEach((b) => (b.onclick = async () => {
      const valor = Number(prompt("Quanto somar ao teto desta spec (US$)?", "5"));
      if (!(valor > 0)) return;
      try { await api(`/specs/${encodeURIComponent(b.dataset.liberar)}/liberar`, { method: "POST", body: { mais_usd: valor } }); }
      catch (e) { alert(e.message); }
      rotear();
    }));
    app.querySelectorAll("[data-aprovar]").forEach((b) => (b.onclick = () => decidir(b.dataset.aprovar, true)));
    app.querySelectorAll("[data-reprovar]").forEach((b) => (b.onclick = () => {
      const texto = prompt("Motivos da reprovação (um por linha; cada um vira uma tarefa):");
      if (texto && texto.trim()) decidir(b.dataset.reprovar, false, texto.split("\n"));
    }));
  },

  async execucao() {
    const specs = await api("/specs");
    const atual = {};
    specs.forEach((s) => s.tarefas.filter((t) => t.status === "doing" && t.responsavel).forEach((t) => (atual[t.responsavel] = `${s.id}/${t.id} ${t.titulo}`)));
    const raiz = estado.personas.filter((p) => !p.superior);
    const no = (p) => {
      const e = p.estado || {};
      const pct = Math.min(100, Math.round((100 * (e.contexto || 0)) / (p.janela_contexto_max || 1)));
      const filhos = estado.personas.filter((x) => x.superior === p.uuid);
      const cls = e.status === "trabalhando" ? "live" : "";
      return `<li><div class="node ${cls} ${p.superior ? "" : "sup"}" data-p="${esc(p.uuid)}">
        ${p.criado_por ? '<span class="new">contratada</span>' : ""}
        <div class="role">${esc(p.funcao)}</div><div class="nm">${esc(p.nome)}</div>
        <div class="task">${esc(atual[p.uuid] || "sem tarefa")}</div>
        <div class="st ${classeStatus(e.status)}">${esc(rotuloStatus(e.status))}</div>
        <div class="ctx"><i class="${pct >= 80 ? "hi" : ""}" style="width:${pct}%"></i></div>
        <div class="mut">${kt(e.contexto)} / ${kt(p.janela_contexto_max)} · ${usd(e.custo_usd)}</div>
        <span class="tag prov-${p.provedor === "claude" ? "claude" : "google"}">${esc(p.provedor)} · ${esc(p.modelo)}</span></div>
        ${filhos.length ? `<ul>${filhos.map(no).join("")}</ul>` : ""}</li>`;
    };
    app.innerHTML = `<h1>Execução ao vivo</h1>
      <div class="two"><div class="canvas tree"><ul>${raiz.map(no).join("")}</ul></div>
      <div class="card"><h2>Trace ao vivo</h2><div class="feed" id="feed">${feedHTML()}</div></div></div>`;
    app.querySelectorAll(".node").forEach((n) => n.addEventListener("click", () => abrirPersona(n.dataset.p)));
  },

  async equipe() {
    const ordem = [];
    const visitar = (p, nivel) => {
      ordem.push([p, nivel]);
      estado.personas.filter((x) => x.superior === p.uuid).forEach((x) => visitar(x, nivel + 1));
    };
    estado.personas.filter((p) => !p.superior || !estado.personas.some((x) => x.uuid === p.superior)).forEach((p) => visitar(p, 0));
    app.innerHTML = `<div class="toolbar" style="justify-content:space-between"><h1 style="margin:0">Equipe</h1>
      <button class="btn pri" id="eq-nova">+ Nova persona</button></div>
      <div class="mut">Clique numa persona para ver a memória dela e abrir o chat. A hierarquia define quem delega a quem.</div>
      <table style="margin-top:12px"><tr><th>Nome</th><th>Função</th><th>Provedor / modelo</th><th>Agente-base</th><th>Status</th><th>Gasto</th><th></th></tr>
      ${ordem.map(([p, nivel]) => `<tr class="click ${p.ativo ? "" : "inativa"}" data-p="${esc(p.uuid)}">
      <td style="padding-left:${10 + nivel * 22}px">${nivel ? '<span class="mut">↳</span> ' : ""}<b>${esc(p.nome)}</b>${p.ativo ? "" : ' <span class="tag">inativa</span>'}
      ${p.pode_criar_personas ? '<span class="tag">contrata</span>' : ""}</td>
      <td>${esc(p.funcao)}</td><td>${esc(p.provedor)} · ${esc(p.modelo)}</td><td>${esc(p.agente_base)}</td>
      <td><span class="st ${classeStatus(p.estado?.status)}">${esc(rotuloStatus(p.estado?.status))}</span></td><td>${usd(p.estado?.custo_usd)}</td>
      <td class="acoes"><button class="btn" data-editar="${esc(p.uuid)}">Editar</button>
      <button class="btn ${p.ativo ? "danger" : ""}" data-ativo="${esc(p.uuid)}">${p.ativo ? "Desativar" : "Reativar"}</button></td></tr>`).join("")}</table>`;
    $("#eq-nova").onclick = () => abrirEditor();
    app.querySelectorAll("tr.click").forEach((r) => r.addEventListener("click", () => abrirPersona(r.dataset.p)));
    app.querySelectorAll("button[data-editar]").forEach((b) => b.addEventListener("click", (ev) => {
      ev.stopPropagation();
      abrirEditor(estado.personas.find((p) => p.uuid === b.dataset.editar));
    }));
    app.querySelectorAll("button[data-ativo]").forEach((b) => b.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const p = estado.personas.find((x) => x.uuid === b.dataset.ativo);
      if (p.ativo && !confirm(`Desativar ${p.nome}? A sessão é encerrada; a memória e os arquivos ficam.`)) return;
      try { await api("/personas/" + p.uuid, { method: "PATCH", body: { ativo: !p.ativo } }); }
      catch (e) { alert(e.message); }
      await recarregar();
      rotear();
    }));
  },

  async agentes() {
    const lista = await api("/agentes");
    app.innerHTML = `<h1>Agentes-base</h1><div class="mut">Corpo .md que cada persona assume. Editar um agente compartilhado afeta todas as personas que o usam.</div>
      <table style="margin-top:12px"><tr><th>Agente</th><th>Origem</th><th>Usado por</th><th></th></tr>
      ${lista.map((a) => `<tr><td><b>${esc(a.nome)}</b><div class="mut">${esc(a.descricao)}</div></td><td class="mut">${esc(a.origem)}</td>
      <td>${esc(a.usado_por.join(", ") || "—")}</td><td><button class="btn" data-a="${esc(a.nome)}">Ver / editar</button></td></tr>`).join("")}</table>`;
    app.querySelectorAll("button[data-a]").forEach((b) => b.addEventListener("click", () => editarAgente(b.dataset.a)));
  },

  async arquivos() {
    const arvore = await api("/arquivos?profundidade=4");
    const ul = (itens) => `<ul>${itens.map((i) => i.pasta
      ? `<li class="dir">📁 ${esc(i.nome)}${i.filhos ? ul(i.filhos) : ""}</li>`
      : `<li data-c="${esc(i.caminho)}">📄 ${esc(i.nome)}</li>`).join("")}</ul>`;
    app.innerHTML = `<h1>Arquivos da fábrica</h1><div class="mut">Tudo é .md no git da fábrica (repo/, worktrees/ e .runtime/ ficam fora do versionamento).</div>
      <div class="files" style="margin-top:12px"><div class="card">${ul(arvore)}</div><div><pre class="md" id="arq">Escolha um arquivo.</pre></div></div>`;
    app.querySelectorAll("li[data-c]").forEach((li) => li.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      $("#arq").textContent = (await api("/arquivo?caminho=" + encodeURIComponent(li.dataset.c))).conteudo;
    }));
  },

  async chat(uuid) {
    const p = (await api("/personas/" + uuid));
    document.title = "Chat · " + p.nome;
    app.innerHTML = `<div class="chat" style="margin:-22px"><aside><h2>${esc(p.nome)}</h2><div class="mut">${esc(p.funcao)}</div>
      <div class="kv"><span>Provedor</span><span>${esc(p.provedor)} · ${esc(p.modelo)}</span><span>Agente-base</span><span>${esc(p.agente_base)}</span>
      <span>Chefe</span><span>${esc(nomeDe(p.superior))}</span><span>Status</span><span id="ch-st">${esc(rotuloStatus(p.estado?.status))}</span><span>Isolamento</span><span>${esc(p.isolamento || "")}</span></div>
      ${p.estado?.status === "travada" ? '<button class="btn danger" id="bt-retomar">Retomar persona</button>' : ""}
      <label class="check"><input type="checkbox" id="urg"> Urgente (interrompe o turno atual)</label></aside>
      <div><div class="msgs" id="msgs"></div><div class="compose"><input id="inp" placeholder="Fale com ${esc(p.nome)}: sua mensagem entra na sessão como intervenção">
      <button class="btn pri" id="env">Enviar</button></div></div></div>`;
    const desenhar = async () => {
      const conversa = await api(`/personas/${uuid}/chat`);
      $("#msgs").innerHTML = conversa.map((m) => {
        const cls = m.papel === "entrada" ? "me" : m.papel === "ferramenta" ? "sys" : "";
        const quem = m.papel === "entrada" ? "para " + p.nome : m.papel === "ferramenta" ? "ferramenta" : p.nome;
        return `<div class="msg ${cls}"><div class="who">${esc(quem)} · ${esc((m.em || "").slice(11, 19))}</div>${esc(m.texto).replace(/\n/g, "<br>")}</div>`;
      }).join("");
      $("#msgs").scrollTop = 1e9;
    };
    const retomar = $("#bt-retomar");
    if (retomar) retomar.onclick = async () => {
      await api(`/personas/${uuid}/retomar`, { method: "POST" });
      retomar.remove();
      $("#ch-st").textContent = "ociosa";
    };
    const enviar = async () => {
      const i = $("#inp");
      if (!i.value.trim()) return;
      await api(`/personas/${uuid}/chat`, { method: "POST", body: { texto: i.value, urgente: $("#urg").checked } });
      i.value = "";
    };
    $("#env").addEventListener("click", enviar);
    $("#inp").addEventListener("keydown", (e) => e.key === "Enter" && enviar());
    estado.aoEvento = (tipo, d) => {
      if (d.persona === uuid) { desenhar(); if (d.status) $("#ch-st").textContent = d.status; }
    };
    await desenhar();
  },
};

function feedHTML() {
  return estado.feed.slice(-200).reverse().map((f) => `<div><span class="mut">${esc(f.em.slice(11, 19))}</span> <b>${esc(nomeDe(f.persona))}</b> ${esc(f.texto)}</div>`).join("") || '<div class="mut">Sem eventos ainda.</div>';
}

// ---------- drawer, editor, agentes, demanda ----------
const ROTULO_EVENTO = { spec: "spec", tarefa: "tarefa", gate: "gate", revisao: "revisão", qa: "QA", travamento: "travou", aprovacao: "dono" };
function descreverEvento(ev) {
  const quem = nomeDe(ev.responsavel || ev.persona || ev.revisor || ev.qa);
  switch (ev.tipo) {
    case "spec": return `→ <b>${esc(ev.status)}</b>${ev.pr && ev.status === "pr_aberto" ? ` · <code>${esc(ev.pr)}</code>` : ""}`;
    case "tarefa": return `<b>${esc(ev.tarefa)}</b> ${esc(ev.acao || ev.status)}${ev.motivo ? `: ${esc(ev.motivo)}` : ""} · ${esc(quem)}`;
    case "gate": return `${esc(ev.rotulo)}${ev.tarefa ? " " + esc(ev.tarefa) : ""}: <span class="st ${ev.ok ? "live" : "err"}">${ev.ok ? "ok" : "falhou"}</span>`;
    case "revisao": return `${esc(ev.decisao)} · ${esc(quem)}${ev.comentarios ? `<div class="mut">${esc(ev.comentarios)}</div>` : ""}`;
    case "qa": return `${esc(ev.decisao)}${ev.motivos ? `<div class="mut">${ev.motivos.map(esc).join("<br>")}</div>` : ""}`;
    case "travamento": return `${esc(quem)} em ${esc(ev.tarefa)}: ${esc(ev.motivo)}`;
    default: return esc(ev.acao || "");
  }
}

async function abrirLinhaDoTempo(specId) {
  const eventos = await api(`/specs/${encodeURIComponent(specId)}/linha-do-tempo`);
  const d = $("#drawer");
  d.innerHTML = `<button class="btn" style="float:right" id="fechar">✕</button><h2>${esc(specId)} · linha do tempo</h2>
    ${eventos.length ? `<ol class="linha">${eventos.map((ev) => `<li><small>${esc(ev.em.slice(5, 16).replace("T", " "))} · US$ ${Number(ev.custo_acumulado_usd).toFixed(4)}</small>
      <span class="tag">${esc(ROTULO_EVENTO[ev.tipo] || ev.tipo)}</span> ${descreverEvento(ev)}</li>`).join("")}</ol>`
      : `<div class="vazio">Sem eventos gravados para esta spec.</div>`}`;
  d.classList.add("open");
  $("#fechar").onclick = () => d.classList.remove("open");
}
async function abrirPersona(uuid) {
  const p = await api("/personas/" + uuid);
  const d = $("#drawer");
  d.innerHTML = `<button class="btn" style="float:right" id="fechar">✕</button><h2>${esc(p.nome)}</h2><div class="mut">${esc(p.funcao)} · <code>${esc(p.uuid)}</code></div>
    <div class="toolbar"><button class="btn pri" id="d-chat">Abrir chat</button><button class="btn" id="d-editar">Editar persona</button></div>
    <div class="kv"><span>Agente-base</span><span>${esc(p.agente_base)}</span><span>Skills</span><span>${esc((p.skills || []).join(", ") || "—")}</span>
    <span>MCPs</span><span>${esc((p.mcps || []).join(", ") || "—")}</span><span>Janela de contexto</span><span>${kt(p.janela_contexto_max)} tokens</span>
    <span>Pode contratar</span><span>${p.pode_criar_personas ? "sim, até " + p.max_subordinados : "não"}</span></div>
    ${["PERSONA.md", "MEMORIA.md", "TAREFAS.md"].map((n) => `<h3>${n}</h3><pre class="md">${esc(p.arquivos[n])}</pre>`).join("")}`;
  d.classList.add("open");
  $("#fechar").onclick = () => d.classList.remove("open");
  $("#d-chat").onclick = () => window.open(location.pathname + "#/chat/" + uuid, "_blank");
  $("#d-editar").onclick = () => abrirEditor(p);
}

// Lista de escolhas: caixas de seleção quando a fábrica define o catálogo; senão, texto livre separado por vírgula.
function campoLista(id, rotulo, disponiveis, atuais) {
  if (!disponiveis.length) {
    return `<label>${rotulo} (separados por vírgula)</label><input type="text" id="${id}" value="${esc(atuais.join(", "))}">`;
  }
  const extras = atuais.filter((x) => !disponiveis.includes(x));
  return `<label>${rotulo}</label><div class="chips" id="${id}">${[...disponiveis, ...extras].map((x) => `<label class="chip">
    <input type="checkbox" value="${esc(x)}" ${atuais.includes(x) ? "checked" : ""}> ${esc(x)}</label>`).join("")}</div>`;
}

function lerLista(id) {
  const el = $("#" + id);
  if (el.tagName === "INPUT") return el.value.split(",").map((s) => s.trim()).filter(Boolean);
  return [...el.querySelectorAll("input:checked")].map((c) => c.value);
}

async function abrirEditor(p = null) {
  const agentes = await api("/agentes");
  const f = estado.fabrica;
  const m = $("#modal");
  const v = p || { provedor: "claude", modelo: "claude-haiku-5-5", janela_contexto_max: 120000, max_subordinados: 5, superior: f.supervisor };
  m.innerHTML = `<div class="form"><h2>${p ? "Editar " + esc(p.nome) : "Nova persona"}</h2>
    <div class="f2"><div><label>Nome</label><input type="text" id="e-nome" value="${esc(v.nome || "")}" placeholder="ex.: Lia"></div>
    <div><label>Função</label><input type="text" id="e-funcao" value="${esc(v.funcao || "")}" placeholder="ex.: QA"></div></div>
    <div class="f2"><div><label>Provedor</label><select id="e-prov"><option value="claude">Claude Code</option><option value="cursor">Cursor</option><option value="opencode">OpenCode</option></select></div>
    <div><label>Modelo</label><input type="text" id="e-modelo" list="e-modelos" value="${esc(v.modelo)}"><datalist id="e-modelos"></datalist></div></div>
    <div class="f2"><div><label>Agente-base</label><select id="e-agente">${agentes.map((a) => `<option ${a.nome === v.agente_base ? "selected" : ""}>${esc(a.nome)}</option>`).join("")}</select></div>
    <div><label>Chefe</label><select id="e-chefe"><option value="">— (topo)</option>${estado.personas.filter((x) => x.uuid !== v.uuid && x.ativo).map((x) => `<option value="${esc(x.uuid)}" ${x.uuid === v.superior ? "selected" : ""}>${esc(x.nome)} · ${esc(x.funcao)}</option>`).join("")}</select></div></div>
    ${campoLista("e-skills", "Skills", f.skills_disponiveis || [], v.skills || [])}
    ${campoLista("e-mcps", "MCPs", f.mcps_disponiveis || [], v.mcps || [])}
    <label>Janela de contexto máxima: <b id="e-ctxv">${kt(v.janela_contexto_max)}</b> tokens (a sessão renova ao atingir o limite da fábrica)</label>
    <input type="range" id="e-ctx" min="20000" max="1000000" step="10000" value="${v.janela_contexto_max}" style="width:100%">
    <div class="f2"><div class="check"><input type="checkbox" id="e-criar" ${v.pode_criar_personas ? "checked" : ""}><label for="e-criar" style="margin:0;color:var(--txt)">Pode contratar subordinados</label></div>
    <div id="e-max-box"><label>Máximo de subordinados</label><input type="number" id="e-max" min="1" max="50" value="${Number(v.max_subordinados || 5)}"></div></div>
    <label>Quem sou (texto livre, entra no contexto da persona)</label><textarea id="e-quem" rows="4">${esc(v.quem_sou || "")}</textarea>
    <label>Personalidade (tom, valores, estilo de trabalho, colaboração)</label><textarea id="e-pers" rows="3" placeholder="Tom: direto e cordial. Valores: simplicidade, testes antes. Colaboração: pergunta cedo ao chefe.">${esc(v.personalidade || "")}</textarea>
    <div class="toolbar" style="justify-content:flex-end"><button class="btn" id="e-cancelar">Cancelar</button><button class="btn pri" id="e-salvar">Salvar</button></div>
    <div class="st err" id="e-erro"></div></div>`;
  m.classList.add("open");
  const sugerir = () => {
    $("#e-modelos").innerHTML = ((f.modelos_sugeridos || {})[$("#e-prov").value] || []).map((x) => `<option value="${esc(x)}">`).join("");
  };
  const mostrarMax = () => ($("#e-max-box").style.visibility = $("#e-criar").checked ? "visible" : "hidden");
  $("#e-prov").value = v.provedor;
  $("#e-prov").onchange = () => {
    sugerir();
    const lista = (f.modelos_sugeridos || {})[$("#e-prov").value] || [];
    if (lista.length && !lista.includes($("#e-modelo").value)) $("#e-modelo").value = lista[0];
  };
  sugerir();
  mostrarMax();
  $("#e-criar").onchange = mostrarMax;
  $("#e-ctx").oninput = (e) => ($("#e-ctxv").textContent = kt(e.target.value));
  $("#e-cancelar").onclick = () => m.classList.remove("open");
  $("#e-salvar").onclick = async () => {
    const faltando = [["#e-nome", "nome"], ["#e-funcao", "função"], ["#e-modelo", "modelo"]].filter(([id]) => !$(id).value.trim()).map(([, n]) => n);
    if (faltando.length) { $("#e-erro").textContent = "Preencha: " + faltando.join(", "); return; }
    const corpo = {
      nome: $("#e-nome").value.trim(), funcao: $("#e-funcao").value.trim(), provedor: $("#e-prov").value, modelo: $("#e-modelo").value.trim(),
      agente_base: $("#e-agente").value, superior: $("#e-chefe").value || null, skills: lerLista("e-skills"), mcps: lerLista("e-mcps"),
      janela_contexto_max: Number($("#e-ctx").value), pode_criar_personas: $("#e-criar").checked,
      max_subordinados: Number($("#e-max").value), quem_sou: $("#e-quem").value, personalidade: $("#e-pers").value,
    };
    try {
      await api(p ? "/personas/" + p.uuid : "/personas", { method: p ? "PATCH" : "POST", body: corpo });
      m.classList.remove("open");
      await recarregar();
      rotear();
    } catch (e) { $("#e-erro").textContent = e.message; }
  };
}

async function editarAgente(nome) {
  const a = await api("/agentes/" + encodeURIComponent(nome));
  const m = $("#modal");
  const aviso = a.usado_por.length > 1 ? `<div class="st wait">Compartilhado por ${esc(a.usado_por.join(", "))}: a edição afeta todas.</div>` : "";
  m.innerHTML = `<div class="form" style="width:860px"><h2>${esc(a.nome)}</h2><div class="mut"><code>${esc(a.caminho)}</code></div>${aviso}
    <textarea class="code" id="a-texto">${esc(a.texto)}</textarea>
    <div class="toolbar" style="justify-content:flex-end"><input type="text" id="a-suf" placeholder="duplicar só para… (ex.: Diego)">
    <button class="btn" id="a-dup">Duplicar</button><button class="btn" id="a-cancelar">Fechar</button><button class="btn pri" id="a-salvar">Salvar</button></div>
    <div class="st err" id="a-erro"></div></div>`;
  m.classList.add("open");
  $("#a-cancelar").onclick = () => m.classList.remove("open");
  $("#a-salvar").onclick = async () => {
    try { await api("/agentes/" + encodeURIComponent(nome), { method: "PUT", body: { texto: $("#a-texto").value } }); m.classList.remove("open"); rotear(); }
    catch (e) { $("#a-erro").textContent = e.message; }
  };
  $("#a-dup").onclick = async () => {
    if (!$("#a-suf").value.trim()) return;
    await api("/agentes/" + encodeURIComponent(nome) + "/duplicar", { method: "POST", body: { sufixo: $("#a-suf").value } });
    m.classList.remove("open"); rotear();
  };
}

function abrirDemanda() {
  const m = $("#modal");
  m.innerHTML = `<div class="form"><h2>Nova demanda</h2><div class="mut">Vai para o Supervisor, que cria a spec, as tarefas e delega sozinho.</div>
    <label>Título</label><input type="text" id="dm-titulo"><label>Descrição</label><textarea id="dm-texto" rows="8"></textarea>
    <label>Prioridade</label><select id="dm-prio"><option>normal</option><option>alta</option><option>baixa</option></select>
    <div class="toolbar" style="justify-content:flex-end"><button class="btn" id="dm-cancelar">Cancelar</button><button class="btn pri" id="dm-enviar">Enviar</button></div></div>`;
  m.classList.add("open");
  $("#dm-cancelar").onclick = () => m.classList.remove("open");
  $("#dm-enviar").onclick = async () => {
    if (!$("#dm-titulo").value.trim()) return;
    await api("/demandas", { method: "POST", body: { titulo: $("#dm-titulo").value, texto: $("#dm-texto").value, prioridade: $("#dm-prio").value } });
    m.classList.remove("open");
  };
}

// ---------- roteamento e eventos ----------
async function rotear() {
  const [, rota = "fabrica", arg, sub] = location.hash.split("/");
  estado.aoEvento = null;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("on", a.dataset.r === rota));
  try { await (telas[rota] || telas.fabrica)(arg, sub); }
  catch (e) { app.innerHTML = `<div class="vazio">Erro: ${esc(e.message)}</div>`; }
}

const avisosLigados = () => localStorage.getItem("df-avisos") === "1" && "Notification" in window && Notification.permission === "granted";

let redesenho = null;
function aoVivo() {
  const fonte = new EventSource("/api/events");
  const tratar = (tipo) => fonte.addEventListener(tipo, async (ev) => {
    const d = JSON.parse(ev.data);
    if (tipo === "notificacao" && avisosLigados()) new Notification(d.titulo, { body: d.texto, tag: d.evento });
    if (tipo === "trace") {
      const texto = d.evento === "ferramenta" ? "→ " + (d.dados?.nome || "") : d.evento === "erro" ? "erro: " + (d.dados?.stderr || "") : (d.dados?.texto || "").slice(0, 160);
      estado.feed.push({ em: d.em, persona: d.persona, texto });
      if ($("#feed")) $("#feed").innerHTML = feedHTML();
    }
    if (tipo === "fabrica" && estado.fabrica && "pausada" in d) {
      // o botão do cabeçalho vale para toda tela, mesmo as que tratam os próprios eventos
      Object.assign(estado.fabrica, { pausada: d.pausada, motivo: d.motivo });
      $("#bt-pausa").textContent = d.pausada ? "Retomar fábrica" : "Pausar fábrica";
    }
    if (estado.aoEvento) { estado.aoEvento(tipo, d); return; }
    if (["persona", "spec", "tarefa", "fabrica"].includes(tipo)) {
      clearTimeout(redesenho);
      redesenho = setTimeout(async () => { await recarregar(); rotear(); }, 400);
    }
  });
  ["persona", "spec", "tarefa", "fabrica", "trace", "turno", "handoff", "notificacao", "gate", "gate_inicio", "gate_abortado", "commit", "revisao", "qa", "aprovacao"].forEach(tratar);
}

$("#bt-demanda").onclick = abrirDemanda;
$("#bt-persona").onclick = () => abrirEditor();
$("#bt-pausa").onclick = async () => { await api(estado.fabrica.pausada ? "/retomar" : "/pausar", { method: "POST" }); await recarregar(); rotear(); };
window.addEventListener("hashchange", rotear);
await recarregar();
await rotear();
aoVivo();
