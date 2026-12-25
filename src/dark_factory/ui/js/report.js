// Report tab: what the factory delivered in the period — numbers, PRs per week, where spec time goes and the
// table of delivered specs (each one opens its history). Every text that comes from the API goes through esc().

const PERIODS = [["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"], ["", "All"]];
const sel = { since: "30d" };
let request = 0;

const usd = (v) => "US$ " + Number(v || 0).toFixed(2);
// a bare "2026-12-21" is read as UTC midnight (the previous day west of UTC): without a zone, use local time
const local = (iso) => new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
const day = (iso) => local(iso).toLocaleDateString("en-US", { day: "2-digit", month: "2-digit" });
const fullDate = (iso) => new Date(iso).toLocaleDateString("en-US");

function duration(s) {
  if (s == null) return "—";
  const min = Math.round(s / 60);
  const h = Math.floor(min / 60);
  if (h >= 24) return `${Math.floor(h / 24)} d ${h % 24} h`;
  return h ? `${h} h ${String(min % 60).padStart(2, "0")}` : `${min} min`;
}

function range(p) {
  const until = fullDate(p.until);
  if (!p.since) return `all, until ${until}`;
  const dates = `${fullDate(p.since)} to ${until}`;
  return p.label ? `${p.label} · ${dates}` : dates;
}

// "▲ 2 vs. previous": the difference to the previous period of the same length, with no judgment of good or bad
function change(current, before, format) {
  if (current == null || before == null) return "";
  const diff = current - before;
  const text = Math.abs(diff) < 1e-9 ? "= same as previous" : `${diff > 0 ? "▲" : "▼"} ${format(Math.abs(diff))} vs. previous`;
  return `<em class="r-var" title="previous period: ${format(before)}">${text}</em>`;
}

function numbersHTML(n, a) {
  const r = n.first_review;
  const pct = (f) => (f == null ? null : Math.round(f * 100));
  const count = (v) => String(v);
  const cards = [
    ["Specs delivered", n.delivered, `merged in the period · ${n.opened} opened`, a && change(n.delivered, a.delivered, count)],
    ["PRs opened", n.prs.opened, `${n.prs.still_open} still open`, a && change(n.prs.opened, a.prs.opened, count)],
    ["PRs merged", n.prs.merged, `${n.prs.closed} closed without merge`, a && change(n.prs.merged, a.prs.merged, count)],
    ["Approved on 1st review", r.fraction == null ? "—" : `${pct(r.fraction)}%`, r.reviewed ? `${r.approved} of ${r.reviewed}` : "no review in the period",
      a && change(pct(r.fraction), pct(a.first_review.fraction), (v) => `${v} pp`)],
    ["Request → merge", duration(n.median_s), "median", a && change(n.median_s, a.median_s, duration)],
    ["Cost", usd(n.cost_usd), n.cost_per_spec_usd == null ? "of the delivered specs" : `${usd(n.cost_per_spec_usd)} per spec`, a && change(n.cost_usd, a.cost_usd, usd)],
  ];
  return `<div class="h-numbers r-numbers">${cards.map(([label, v, note, diff]) => `<div><small>${label}</small><b>${v}</b><span>${note}</span>${diff || ""}</div>`).join("")}</div>`;
}

function scale(max) {
  // a "round" top for the axis, split into 4
  const step = Math.max(1, Math.ceil(max / 4));
  return step * 4;
}

function weeksHTML(weeks) {
  if (!weeks.length) return `<div class="empty">No PRs in the period.</div>`;
  const top = scale(Math.max(1, ...weeks.flatMap((w) => [w.opened, w.merged])));
  const skip = Math.ceil(weeks.length / 13); // at most ~13 labels on the axis
  const bar = (v, cls, text) => `<i class="r-b ${cls}" style="height:${(v / top) * 100}%" title="${text}" aria-label="${text}" role="img"></i>`;
  const columns = weeks.map((w, i) => `<div class="r-col">
      <div class="r-pair">${bar(w.opened, "a", `Week of ${day(w.start)}: ${w.opened} PR(s) opened`)}${bar(w.merged, "m", `Week of ${day(w.start)}: ${w.merged} PR(s) merged`)}</div>
      <span>${i % skip === 0 ? day(w.start) : ""}</span></div>`).join("");
  const axis = [top, (top * 3) / 4, top / 2, top / 4, 0].map((v) => `<span>${v}</span>`).join("");
  return `<div class="r-chart"><div class="r-axis">${axis}</div><div class="r-area">${columns}</div></div>`;
}

function stagesHTML(stages, esc) {
  if (!stages.length) return `<div class="empty">Shows up once a spec is delivered in the period.</div>`;
  return stages.map((e) => `<div class="r-stage"><div><span>${esc(e.name)}</span><b>${duration(e.average_s)}</b></div>
    <div class="r-track" role="img" aria-label="${esc(`${e.name}: ${Math.round(e.fraction * 100)}% of the time`)}"><i style="width:${Math.max(e.fraction * 100, e.average_s ? 1 : 0)}%"></i></div></div>`).join("");
}

function specsHTML(specs, esc) {
  if (!specs.length) return `<div class="empty">No spec delivered in the period. Specs count here by merge date.</div>`;
  const pr = (s) => {
    const label = s.pr.number ? `#${esc(s.pr.number)}` : "PR";
    return s.pr.url && /^https?:/.test(s.pr.url) ? `<a href="${esc(s.pr.url)}" target="_blank" rel="noopener">${label}</a>` : (s.pr.number ? label : "—");
  };
  const rows = specs.map((s) => `<tr>
      <td><a href="#/specs/${encodeURIComponent(s.id)}/history"><code>${esc(s.id)}</code></a> ${esc(s.title)}<small>${esc(fullDate(s.delivered_at))}</small></td>
      <td class="n">${esc(s.tasks)}</td><td class="n">${esc(s.commits)}</td><td class="n">${esc(s.returns)}</td><td class="n">${esc(s.reviews)}</td>
      <td class="n">${duration(s.duration_s)}</td><td class="n">${usd(s.cost_usd)}</td><td>${pr(s)}</td></tr>`).join("");
  return `<div class="r-scroll"><table class="tab r-tab"><thead><tr><th>Spec</th><th class="n">Tasks</th><th class="n">Commits</th>
    <th class="n">Returns</th><th class="n">PR reviews</th><th class="n">Request → merge</th><th class="n">Cost</th><th>PR</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

// Downloads the export only on a good response; an error (422, 500) shows on screen instead of becoming the file
async function exportFile(url, name, esc) {
  const notice = document.querySelector("#r-error");
  notice.hidden = true;
  try {
    const r = await fetch(url);
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      throw new Error(body.detail || `HTTP ${r.status}`);
    }
    const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(await r.blob()), download: name });
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (e) {
    notice.innerHTML = `Could not export: ${esc(String(e.message || e))}`;
    notice.hidden = false;
  }
}

export async function reportScreen({ app, api, esc }) {
  const n = ++request;
  // the browser's time zone: weeks and dates without a time in the viewer's zone, not the server's
  const params = new URLSearchParams({ tz: Intl.DateTimeFormat().resolvedOptions().timeZone || "" });
  if (sel.since) params.set("since", sel.since);
  const query = "?" + params.toString();
  const d = await api("/report" + query);
  if (n !== request || !location.hash.startsWith("#/report")) return;
  const buttons = PERIODS.map(([v, r]) => `<button class="btn ${v === sel.since ? "pri" : ""}" data-p="${v}" aria-pressed="${v === sel.since}">${r}</button>`).join("");
  app.innerHTML = `<div class="r-top"><div><h1>Delivery report</h1><div class="mut">${esc(range(d.period))}</div></div>
      <span class="sp"></span><div class="r-periods" role="group" aria-label="Period">${buttons}</div>
      <button class="btn" data-export="csv">Export CSV</button>
      <button class="btn" data-export="md">Export Markdown</button></div>
    <div class="h-notice" id="r-error" role="alert" hidden></div>
    ${d.ignored.length ? `<div class="h-notice">Left out of the report because of unreadable data: ${esc(d.ignored.join(", "))}. See the serve log.</div>` : ""}
    ${numbersHTML(d.numbers, d.previous && d.previous.numbers)}
    <div class="r-side">
      <section class="card h-sec r-weeks"><h2>Pull requests per week${d.weeks_omitted ? ` <small class="mut">last ${d.weeks.length} weeks</small>` : ""}</h2>
        <div class="r-legend"><span><i class="r-b a"></i>opened</span><span><i class="r-b m"></i>merged</span></div>
        ${weeksHTML(d.weeks)}</section>
      <section class="card h-sec r-time"><h2>Where spec time goes</h2>
        <div class="mut r-sub">average per delivered spec, from request to merge</div>${stagesHTML(d.stages, esc)}</section>
    </div>
    <section class="card h-sec"><h2>Specs delivered in the period <small class="mut">click a spec to open its history</small></h2>
      ${specsHTML(d.specs, esc)}</section>`;
  app.querySelectorAll("[data-export]").forEach((b) => (b.onclick = () => {
    const ext = b.dataset.export;
    exportFile(`/api/report.${ext}${query}`, `report.${ext}`, esc);
  }));
  app.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => {
    sel.since = b.dataset.p;
    reportScreen({ app, api, esc }).catch((e) => console.error("report:", e));
  }));
}
