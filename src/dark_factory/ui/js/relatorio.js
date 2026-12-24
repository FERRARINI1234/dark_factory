// Aba Relatório: quanto a fábrica entregou no período — números, PRs por semana, onde o tempo das specs vai e a
// tabela das specs entregues (cada uma abre o seu Lineage). Todo texto que vem da API passa por esc().

const PERIODOS = [["7d", "7 dias"], ["30d", "30 dias"], ["90d", "90 dias"], ["", "Tudo"]];
const sel = { desde: "30d" };
let pedido = 0;

const usd = (v) => "US$ " + Number(v || 0).toFixed(2).replace(".", ",");
// "2026-12-21" sozinho é lido como meia-noite UTC (o dia anterior no Brasil): sem fuso, vale a hora local
const local = (iso) => new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
const dia = (iso) => local(iso).toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
const diaAno = (iso) => new Date(iso).toLocaleDateString("pt-BR");

function duracao(s) {
  if (s == null) return "—";
  const min = Math.round(s / 60);
  const h = Math.floor(min / 60);
  if (h >= 24) return `${Math.floor(h / 24)} d ${h % 24} h`;
  return h ? `${h} h ${String(min % 60).padStart(2, "0")}` : `${min} min`;
}

function intervalo(p) {
  const ate = diaAno(p.ate);
  if (!p.desde) return `tudo, até ${ate}`;
  const datas = `${diaAno(p.desde)} a ${ate}`;
  return p.rotulo ? `${p.rotulo} · ${datas}` : datas;
}

// "▲ 2 vs. anterior": a diferença para o período anterior de mesmo tamanho, sem juízo de bom ou ruim
function variacao(atual, antes, formato) {
  if (atual == null || antes == null) return "";
  const dif = atual - antes;
  const texto = Math.abs(dif) < 1e-9 ? "= igual ao anterior" : `${dif > 0 ? "▲" : "▼"} ${formato(Math.abs(dif))} vs. anterior`;
  return `<em class="r-var" title="período anterior: ${formato(antes)}">${texto}</em>`;
}

function numerosHTML(n, a) {
  const r = n.primeira_revisao;
  const pct = (f) => (f == null ? null : Math.round(f * 100));
  const qtd = (v) => String(v);
  const cartoes = [
    ["Specs entregues", n.entregues, `mergeadas no período · ${n.abertas} aberta(s)`, a && variacao(n.entregues, a.entregues, qtd)],
    ["PRs abertos", n.prs.abertos, `${n.prs.ainda_abertos} ainda aberto(s)`, a && variacao(n.prs.abertos, a.prs.abertos, qtd)],
    ["PRs mergeados", n.prs.mergeados, `${n.prs.fechados} fechado(s) sem merge`, a && variacao(n.prs.mergeados, a.prs.mergeados, qtd)],
    ["Aprovados na 1ª revisão", r.fracao == null ? "—" : `${pct(r.fracao)}%`, r.com_revisao ? `${r.aprovadas} de ${r.com_revisao}` : "sem revisão no período",
      a && variacao(pct(r.fracao), pct(a.primeira_revisao.fracao), (v) => `${v} p.p.`)],
    ["Demanda → merge", duracao(n.mediana_s), "mediana", a && variacao(n.mediana_s, a.mediana_s, duracao)],
    ["Custo", usd(n.custo_usd), n.custo_por_spec_usd == null ? "das specs entregues" : `${usd(n.custo_por_spec_usd)} por spec`, a && variacao(n.custo_usd, a.custo_usd, usd)],
  ];
  return `<div class="l-numeros r-numeros">${cartoes.map(([rot, v, nota, vari]) => `<div><small>${rot}</small><b>${v}</b><span>${nota}</span>${vari || ""}</div>`).join("")}</div>`;
}

function escala(max) {
  // teto "redondo" para o eixo, dividido em 4
  const passo = Math.max(1, Math.ceil(max / 4));
  return passo * 4;
}

function semanasHTML(semanas) {
  if (!semanas.length) return `<div class="vazio">Nenhum PR no período.</div>`;
  const teto = escala(Math.max(1, ...semanas.flatMap((s) => [s.abertos, s.mergeados])));
  const pulo = Math.ceil(semanas.length / 13); // no máximo ~13 rótulos no eixo
  const barra = (v, classe, texto) => `<i class="r-b ${classe}" style="height:${(v / teto) * 100}%" title="${texto}" aria-label="${texto}" role="img"></i>`;
  const colunas = semanas.map((s, i) => `<div class="r-col">
      <div class="r-par">${barra(s.abertos, "a", `Semana de ${dia(s.inicio)}: ${s.abertos} PR(s) aberto(s)`)}${barra(s.mergeados, "m", `Semana de ${dia(s.inicio)}: ${s.mergeados} PR(s) mergeado(s)`)}</div>
      <span>${i % pulo === 0 ? dia(s.inicio) : ""}</span></div>`).join("");
  const eixo = [teto, (teto * 3) / 4, teto / 2, teto / 4, 0].map((v) => `<span>${v}</span>`).join("");
  return `<div class="r-grafico"><div class="r-eixo">${eixo}</div><div class="r-area">${colunas}</div></div>`;
}

function etapasHTML(etapas, esc) {
  if (!etapas.length) return `<div class="vazio">Aparece quando houver spec entregue no período.</div>`;
  return etapas.map((e) => `<div class="r-etapa"><div><span>${esc(e.nome)}</span><b>${duracao(e.media_s)}</b></div>
    <div class="r-trilho" role="img" aria-label="${esc(`${e.nome}: ${Math.round(e.fracao * 100)}% do tempo`)}"><i style="width:${Math.max(e.fracao * 100, e.media_s ? 1 : 0)}%"></i></div></div>`).join("");
}

function specsHTML(specs, esc) {
  if (!specs.length) return `<div class="vazio">Nenhuma spec entregue no período. Specs contam aqui pela data do merge.</div>`;
  const pr = (s) => {
    const rotulo = s.pr.numero ? `#${esc(s.pr.numero)}` : "PR";
    return s.pr.url && /^https?:/.test(s.pr.url) ? `<a href="${esc(s.pr.url)}" target="_blank" rel="noopener">${rotulo}</a>` : (s.pr.numero ? rotulo : "—");
  };
  const linhas = specs.map((s) => `<tr>
      <td><a href="#/specs/${encodeURIComponent(s.id)}/lineage"><code>${esc(s.id)}</code></a> ${esc(s.titulo)}<small>${esc(diaAno(s.entregue_em))}</small></td>
      <td class="n">${s.tarefas}</td><td class="n">${s.commits}</td><td class="n">${s.devolucoes}</td><td class="n">${s.revisoes}</td>
      <td class="n">${duracao(s.duracao_s)}</td><td class="n">${usd(s.custo_usd)}</td><td>${pr(s)}</td></tr>`).join("");
  return `<div class="r-rolagem"><table class="tab r-tab"><thead><tr><th>Spec</th><th class="n">Tarefas</th><th class="n">Commits</th>
    <th class="n">Devoluções</th><th class="n">Revisões do PR</th><th class="n">Demanda → merge</th><th class="n">Custo</th><th>PR</th></tr></thead>
    <tbody>${linhas}</tbody></table></div>`;
}

// Baixa a exportação só se a resposta for boa; um erro (422, 500) aparece na tela em vez de virar o arquivo
async function exportar(url, nome, esc) {
  const aviso = document.querySelector("#r-erro");
  aviso.hidden = true;
  try {
    const r = await fetch(url);
    if (!r.ok) {
      const corpo = await r.json().catch(() => ({}));
      throw new Error(corpo.detail || `HTTP ${r.status}`);
    }
    const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(await r.blob()), download: nome });
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (e) {
    aviso.innerHTML = `Não consegui exportar: ${esc(String(e.message || e))}`;
    aviso.hidden = false;
  }
}

export async function telaRelatorio({ app, api, esc }) {
  const n = ++pedido;
  // o fuso do navegador: as semanas e as datas sem hora no fuso de quem olha, não no do servidor
  const params = new URLSearchParams({ fuso: Intl.DateTimeFormat().resolvedOptions().timeZone || "" });
  if (sel.desde) params.set("desde", sel.desde);
  const consulta = "?" + params.toString();
  const d = await api("/relatorio" + consulta);
  if (n !== pedido || !location.hash.startsWith("#/relatorio")) return;
  const botoes = PERIODOS.map(([v, r]) => `<button class="btn ${v === sel.desde ? "pri" : ""}" data-p="${v}" aria-pressed="${v === sel.desde}">${r}</button>`).join("");
  app.innerHTML = `<div class="r-topo"><div><h1>Relatório de entregas</h1><div class="mut">${esc(intervalo(d.periodo))}</div></div>
      <span class="sp"></span><div class="r-periodos" role="group" aria-label="Período">${botoes}</div>
      <button class="btn" data-exportar="csv">Exportar CSV</button>
      <button class="btn" data-exportar="md">Exportar Markdown</button></div>
    <div class="l-aviso" id="r-erro" role="alert" hidden></div>
    ${d.ignoradas.length ? `<div class="l-aviso">Fora do relatório por dados ilegíveis: ${esc(d.ignoradas.join(", "))}. Veja o log do serve.</div>` : ""}
    ${numerosHTML(d.numeros, d.anterior && d.anterior.numeros)}
    <div class="r-lado">
      <section class="card l-sec r-sem"><h2>Pull requests por semana${d.semanas_omitidas ? ` <small class="mut">últimas ${d.semanas.length} semanas</small>` : ""}</h2>
        <div class="r-legenda"><span><i class="r-b a"></i>abertos</span><span><i class="r-b m"></i>mergeados</span></div>
        ${semanasHTML(d.semanas)}</section>
      <section class="card l-sec r-tempo"><h2>Onde o tempo das specs vai</h2>
        <div class="mut r-sub">média por spec entregue, da demanda ao merge</div>${etapasHTML(d.etapas, esc)}</section>
    </div>
    <section class="card l-sec"><h2>Specs entregues no período <small class="mut">clique numa spec para abrir o lineage</small></h2>
      ${specsHTML(d.specs, esc)}</section>`;
  app.querySelectorAll("[data-exportar]").forEach((b) => (b.onclick = () => {
    const ext = b.dataset.exportar;
    exportar(`/api/relatorio.${ext}${consulta}`, `relatorio.${ext}`, esc);
  }));
  app.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => {
    sel.desde = b.dataset.p;
    telaRelatorio({ app, api, esc }).catch((e) => console.error("relatorio:", e));
  }));
}
