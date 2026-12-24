// Aba Métricas: tabela ordenável por persona, modelo ou provedor, e barras de custo por tarefa por modelo.
const COLUNAS = [
  ["chave", "", (v) => v],
  ["concluidas", "Concluídas", (v) => v],
  ["devolucoes", "Devoluções", (v) => v],
  ["taxa_aprovacao", "Aprovação", (v, x) => (v == null ? "—" : `${Math.round(v * 100)}% (${x.aprovacoes}/${x.decisoes})`)],
  ["custo_usd", "Custo US$", (v) => Number(v).toFixed(4)],
  ["custo_por_tarefa", "US$/tarefa", (v) => (v == null ? "—" : Number(v).toFixed(4))],
  ["minutos_por_tarefa", "min/tarefa", (v) => (v == null ? "—" : Number(v).toFixed(1))],
  ["tokens", "Tokens", (v) => Number(v).toLocaleString("pt-BR")],
];
const JANELAS = [["", "tudo"], ["30d", "30 dias"], ["7d", "7 dias"], ["24h", "24 h"]];
const sel = { grupo: "persona", desde: "", coluna: "custo_usd", desc: true };

function ordenar(linhas) {
  const k = sel.coluna, sinal = sel.desc ? -1 : 1;
  return [...linhas].sort((a, b) => {
    const x = a[k] ?? -Infinity, y = b[k] ?? -Infinity;
    return (x > y ? 1 : x < y ? -1 : 0) * sinal;
  });
}

function barras(porModelo, esc) {
  const com = porModelo.filter((x) => x.custo_por_tarefa != null);
  if (!com.length) return `<div class="vazio">Sem tarefa concluída ainda: o custo por tarefa aparece quando a primeira for integrada.</div>`;
  const max = Math.max(...com.map((x) => x.custo_por_tarefa));
  return com.sort((a, b) => b.custo_por_tarefa - a.custo_por_tarefa).map((x) => `<div class="barra">
    <span>${esc(x.chave)}</span><div><i style="width:${Math.max(2, (100 * x.custo_por_tarefa) / max)}%"></i></div>
    <b>US$ ${x.custo_por_tarefa.toFixed(4)}</b></div>`).join("");
}

export async function telaMetricas({ app, api, esc }) {
  const dados = await api("/metricas" + (sel.desde ? `?desde=${sel.desde}` : ""));
  const linhas = ordenar(dados[sel.grupo] || []);
  const botoes = (lista, atual, attr) => lista.map(([v, r]) => `<button class="btn ${v === atual ? "pri" : ""}" data-${attr}="${v}">${r}</button>`).join("");
  app.innerHTML = `<h1>Métricas</h1>
    <div class="filtros">${botoes([["persona", "Persona"], ["modelo", "Modelo"], ["provedor", "Provedor"]], sel.grupo, "g")}
      <span class="sp"></span>${botoes(JANELAS, sel.desde, "d")}</div>
    ${linhas.length ? `<table class="tab"><thead><tr>${COLUNAS.map(([k, r]) => `<th data-c="${k}">${esc(r || sel.grupo)}${k === sel.coluna ? (sel.desc ? " ▼" : " ▲") : ""}</th>`).join("")}</tr></thead>
      <tbody>${linhas.map((x) => `<tr>${COLUNAS.map(([k, , f]) => `<td>${esc(f(x[k], x))}</td>`).join("")}</tr>`).join("")}</tbody></table>`
      : `<div class="vazio">Nenhum turno registrado nessa janela.</div>`}
    <h3 style="margin-top:22px">Custo por tarefa concluída, por modelo</h3>${barras(dados.modelo || [], esc)}`;
  const rerender = () => telaMetricas({ app, api, esc });
  app.querySelectorAll("[data-g]").forEach((b) => (b.onclick = () => { sel.grupo = b.dataset.g; rerender(); }));
  app.querySelectorAll("[data-d]").forEach((b) => (b.onclick = () => { sel.desde = b.dataset.d; rerender(); }));
  app.querySelectorAll("th[data-c]").forEach((th) => (th.onclick = () => {
    sel.desc = sel.coluna === th.dataset.c ? !sel.desc : true;
    sel.coluna = th.dataset.c;
    rerender();
  }));
}
