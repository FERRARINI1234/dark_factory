// Metrics tab: a table sortable by agent, model or provider, and cost-per-task bars by model.
const COLUMNS = [
  ["key", "", (v) => v],
  ["completed", "Completed", (v) => v],
  ["returns", "Returns", (v) => v],
  ["approval_rate", "Approval", (v, x) => (v == null ? "—" : `${Math.round(v * 100)}% (${x.approvals}/${x.decisions})`)],
  ["cost_usd", "Cost US$", (v) => Number(v).toFixed(4)],
  ["cost_per_task", "US$/task", (v) => (v == null ? "—" : Number(v).toFixed(4))],
  ["minutes_per_task", "min/task", (v) => (v == null ? "—" : Number(v).toFixed(1))],
  ["tokens", "Tokens", (v) => Number(v).toLocaleString("en-US")],
];
const WINDOWS = [["", "all"], ["30d", "30 days"], ["7d", "7 days"], ["24h", "24 h"]];
const GROUPS = [["agent", "Agent"], ["model", "Model"], ["provider", "Provider"]];
const sel = { group: "agent", since: "", column: "cost_usd", desc: true };

function sortRows(rows) {
  const k = sel.column, sign = sel.desc ? -1 : 1;
  return [...rows].sort((a, b) => {
    const x = a[k] ?? -Infinity, y = b[k] ?? -Infinity;
    return (x > y ? 1 : x < y ? -1 : 0) * sign;
  });
}

function bars(byModel, esc) {
  const withCost = byModel.filter((x) => x.cost_per_task != null);
  if (!withCost.length) return `<div class="empty">No completed task yet: cost per task shows up once the first one is integrated.</div>`;
  const max = Math.max(...withCost.map((x) => x.cost_per_task));
  return withCost.sort((a, b) => b.cost_per_task - a.cost_per_task).map((x) => `<div class="hbar">
    <span>${esc(x.key)}</span><div><i style="width:${Math.max(2, (100 * x.cost_per_task) / max)}%"></i></div>
    <b>US$ ${x.cost_per_task.toFixed(4)}</b></div>`).join("");
}

export async function metricsScreen({ app, api, esc }) {
  const data = await api("/metrics" + (sel.since ? `?since=${sel.since}` : ""));
  const rows = sortRows(data[sel.group] || []);
  const groupLabel = GROUPS.find(([v]) => v === sel.group)?.[1] || sel.group;
  const buttons = (list, current, attr) => list.map(([v, r]) => `<button class="btn ${v === current ? "pri" : ""}" data-${attr}="${v}">${r}</button>`).join("");
  app.innerHTML = `<h1>Metrics</h1>
    <div class="filters">${buttons(GROUPS, sel.group, "g")}
      <span class="sp"></span>${buttons(WINDOWS, sel.since, "d")}</div>
    ${rows.length ? `<table class="tab"><thead><tr>${COLUMNS.map(([k, r]) => `<th data-c="${k}">${esc(r || groupLabel)}${k === sel.column ? (sel.desc ? " ▼" : " ▲") : ""}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((x) => `<tr>${COLUMNS.map(([k, , f]) => `<td>${esc(f(x[k], x))}</td>`).join("")}</tr>`).join("")}</tbody></table>`
      : `<div class="empty">No turns recorded in this window.</div>`}
    <h3 style="margin-top:22px">Cost per completed task, by model</h3>${bars(data.model || [], esc)}`;
  const rerender = () => metricsScreen({ app, api, esc });
  app.querySelectorAll("[data-g]").forEach((b) => (b.onclick = () => { sel.group = b.dataset.g; rerender(); }));
  app.querySelectorAll("[data-d]").forEach((b) => (b.onclick = () => { sel.since = b.dataset.d; rerender(); }));
  app.querySelectorAll("th[data-c]").forEach((th) => (th.onclick = () => {
    sel.desc = sel.column === th.dataset.c ? !sel.desc : true;
    sel.column = th.dataset.c;
    rerender();
  }));
}
