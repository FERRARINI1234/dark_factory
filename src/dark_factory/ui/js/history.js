// A spec's history (#/specs/SPEC-012/history): trace, numbers, the spec's path, tasks over time and commits.
// Every text that comes from the API (titles and LLM messages) goes through esc().

const LIVE = ["commit", "task", "checks", "checks_aborted", "spec", "review", "qa", "approval"];
const MARKER = {
  created: "created", started: "started", attempt: "attempt", commit: "commit", checks_ok: "checks ok",
  checks_failed: "checks failed", checks_aborted: "checks aborted", returned: "returned", blocked: "blocked", stuck: "stuck",
};
const LEGEND = ["created", "attempt", "commit", "checks_ok", "checks_failed", "returned"];
// commit situation as the API reports it
const CURRENT = "current";
const PENDING = "pending";
const REPLACED = "replaced";

let request = 0;
let pending = null;

const date = (iso) => new Date(iso).toLocaleString("en-US", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const time = (iso) => new Date(iso).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" });
const usd = (v) => "US$ " + Number(v || 0).toFixed(2);

function duration(s) {
  const min = Math.round(s / 60);
  const h = Math.floor(min / 60);
  if (h >= 24) return `${Math.floor(h / 24)} d ${h % 24} h`;
  return h ? `${h} h ${String(min % 60).padStart(2, "0")}` : `${min} min`;
}

function numbersHTML(d, esc) {
  const n = d.numbers;
  const largest = n.cost.largest ? `${Math.round(n.cost.largest.fraction * 100)}% on ${esc(n.cost.largest.task)}` : "";
  const cards = [
    ["Tasks", n.tasks.work + n.tasks.system, `${n.tasks.work} work · ${n.tasks.system} system`],
    ["Commits", n.commits.current, `+${n.commits.added} −${n.commits.removed} lines${n.commits.replaced ? ` · ${n.commits.replaced} replaced` : ""}`],
    ["Returns", n.returns.total, esc(n.returns.tasks.join(" and "))],
    ["Checks", n.checks.ok + n.checks.failed, `${n.checks.ok} ok · ${n.checks.failed} failed${n.checks.aborted ? ` · ${n.checks.aborted} aborted` : ""}`],
    ["PR reviews", n.reviews.total, n.reviews.changes_requested ? `${n.reviews.changes_requested} change request(s)` : ""],
    ["Duration", duration(n.duration_s), d.closed ? "request → merge" : "so far"],
    ["Cost", usd(n.cost.total_usd), largest],
  ];
  return `<div class="h-numbers">${cards.map(([r, v, note]) => `<div><small>${r}</small><b>${esc(v)}</b><span>${note}</span></div>`).join("")}</div>`;
}

function stagesHTML(d, esc) {
  const when = (st) => (st.end ? `${time(st.start)} – ${time(st.end)}` : date(st.start));
  return `<div class="h-path">${d.stages.map((st) => `<div class="h-stage${st.alert ? " alert" : ""}">
    <b>${esc(st.name)}</b><small>${esc(when(st))}</small><span>${esc(st.note)}</span></div>`).join('<i aria-hidden="true">→</i>')}</div>`;
}

function tasksHTML(d, esc) {
  const start = new Date(d.start).getTime();
  const total = Math.max(new Date(d.end).getTime() - start, 1);
  const x = (iso) => Math.min(100, Math.max(0, ((new Date(iso).getTime() - start) / total) * 100));
  const lanes = d.tasks.map((t, i) => {
    const bar = t.start ? `<div class="h-bar" style="left:${x(t.start)}%;width:${Math.max(x(t.end) - x(t.start), 0.5)}%"></div>` : "";
    const markers = t.markers.map((m, j) => `<button class="h-marker m-${esc(m.kind)}" style="left:${x(m.at)}%" data-marker="${i}:${j}"
      title="${esc(`${MARKER[m.kind] || m.kind} · ${time(m.at)} · ${m.text}`)}" aria-label="${esc(`${t.id} ${MARKER[m.kind] || m.kind} at ${time(m.at)}`)}"></button>`).join("");
    return `<div class="h-lane"><div class="h-label"><b>${esc(t.id)}</b> ${esc(t.title)}
      <small>${esc(t.assignee || "unassigned")} · ${esc(t.summary)}${t.cost_usd ? ` · ${usd(t.cost_usd)}` : ""}</small></div>
      <div class="h-track">${bar}${markers}</div></div>`;
  }).join("");
  return `<div class="h-legend">${LEGEND.map((m) => `<span><i class="h-marker m-${m}"></i>${MARKER[m]}</span>`).join("")}</div>
    ${lanes || `<div class="empty">No tasks yet.</div>`}`;
}

const situationTag = (c, where, esc) => (c.situation === CURRENT ? `<span class="tag ok">${where}</span>`
  : c.situation === PENDING ? `<span class="tag">in review</span>`
  : `<span class="tag sub">replaced · ${esc(c.reason || "")}</span>`);

function commitsHTML(d, esc) {
  if (!d.commits.length) return `<div class="empty">${d.notice ? esc(d.notice) : "No commits yet."}</div>`;
  const where = d.spec.status === "merged" || d.spec.status === "archived" ? "on main" : "on integration";
  return d.commits.map((c, i) => {
    const sha = c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer"><code>${esc(c.short)}</code></a>` : `<code>${esc(c.short)}</code>`;
    return `<div class="h-commit${c.situation === REPLACED ? " sub" : ""}">${sha}
      <button class="h-msg" data-commit="${i}">${esc(c.message)}</button>${situationTag(c, where, esc)}
      <small>${esc(c.author)} · ${esc(time(c.at))} · +${esc(c.added)} −${esc(c.removed)}${c.task ? ` · ${esc(c.task)}` : ""}</small></div>`;
  }).join("");
}

// The big picture: the spec became these tasks, each implemented in this commit, inside this PR.
function traceHTML(d, esc) {
  const r = d.trace;
  const pr = r.pr;
  const index = new Map(d.commits.map((c, i) => [c.sha, i]));
  const PR_STATUS = { open: "open", merged: "merged", closed: "closed without merge" };
  const name = pr.number ? `PR #${esc(pr.number)}` : "PR";
  const prHTML = !pr.url ? `<span class="mut">PR not opened yet</span>`
    : (/^https?:/.test(pr.url) ? `<a href="${esc(pr.url)}" target="_blank" rel="noopener noreferrer">${name}</a>` : `<b>${name}</b>`)
      + (pr.status ? ` <span class="tag${pr.status === "merged" ? " ok" : ""}">${esc(PR_STATUS[pr.status] || pr.status)}</span>` : "")
      + (r.merge_sha ? ` <span class="mut">merge <code>${esc(r.merge_sha.slice(0, 7))}</code></span>` : "")
      + (r.squashed ? ` <span class="tag" title="The host squashed the PR on merge: the task commits below are kept in the PR, not in the base branch">squashed</span>` : "");
  const tasks = r.tasks.map((t) => {
    const shas = t.commits.map((c) => `<button class="h-sha" data-commit="${index.get(c.sha)}" title="Commit details"><code>${esc(c.short)}</code></button>`
      + (c.url ? ` <a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer" aria-label="Open ${esc(c.short)} on the host">↗</a>` : "")
      + (c.situation === PENDING ? ` <span class="tag">in review</span>` : "")).join(" ");
    return `<li><span class="h-tid">${esc(t.id)}</span> <span class="h-ttitle">${esc(t.title)}</span>
      <span class="h-dots" aria-hidden="true"></span><span class="h-shas">${shas || `<span class="mut">${t.status === "done" ? "no commit recorded" : "no commit yet"}</span>`}</span>
      ${t.returns ? `<small class="mut">${esc(t.returns)} return(s)</small>` : ""}</li>`;
  }).join("");
  return `<div class="h-trace"><div><b>${esc(d.spec.id)}</b> · ${esc(d.spec.title)}</div>
    <div class="h-pr">${prHTML}</div>
    <ul>${tasks || `<li class="mut">No tasks yet.</li>`}</ul></div>`;
}

function openMarker(t, m, esc) {
  const d = document.querySelector("#drawer");
  d.innerHTML = `<button class="btn" style="float:right" id="close" aria-label="Close">✕</button>
    <h2>${esc(t.id)} · ${esc(MARKER[m.kind] || m.kind)}</h2><div class="mut">${esc(t.title)}</div>
    <div class="kv"><span>When</span><span>${esc(date(m.at))}</span><span>What happened</span><span>${esc(m.text)}</span>
    ${m.sha ? `<span>Commit</span><span><code>${esc(m.sha)}</code></span>` : ""}</div>`;
  d.classList.add("open");
  d.querySelector("#close").onclick = () => d.classList.remove("open");
  d.querySelector("#close").focus();
}

function openCommit(c, esc) {
  const d = document.querySelector("#drawer");
  const situation = c.situation === REPLACED ? `replaced · ${esc(c.reason || "")}` : c.situation === PENDING ? "in review" : "current";
  d.innerHTML = `<button class="btn" style="float:right" id="close" aria-label="Close">✕</button>
    <h2><code>${esc(c.short)}</code> ${esc(c.message)}</h2>
    <div class="kv"><span>SHA</span><span><code>${esc(c.sha)}</code></span><span>Task</span><span>${esc(c.task || "—")}</span>
    <span>Author</span><span>${esc(c.author)}</span><span>When</span><span>${esc(date(c.at))}</span>
    <span>Lines</span><span>+${esc(c.added)} −${esc(c.removed)}</span>
    <span>Status</span><span>${situation}</span>
    ${c.url ? `<span>On the host</span><span><a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">open the commit</a></span>` : ""}</div>
    <h3>Files (${c.files.length})</h3><pre class="md">${esc(c.files.join("\n") || "—")}</pre>`;
  d.classList.add("open");
  d.querySelector("#close").onclick = () => d.classList.remove("open");
  d.querySelector("#close").focus();
}

export async function historyScreen(ctx) {
  const { app, api, esc, state, specId } = ctx;
  const n = ++request;
  const route = ctx.route || (ctx.route = location.hash); // this screen's route, saved the first time
  const d = await api(`/specs/${encodeURIComponent(specId)}/history`);
  if (n !== request || location.hash !== route) return;
  const s = d.spec;
  const merge = d.stages.find((st) => st.name === "Merge");
  const replaced = d.numbers.commits.replaced;
  app.innerHTML = `<div class="mut h-crumbs"><a href="#/specs">Specs</a> › ${esc(s.id)} › History</div>
    <h1>${esc(s.id)} · ${esc(s.title)}</h1>
    <div class="mut">${esc(s.status.replaceAll("_", " "))} · requested ${esc(date(d.start))}${merge ? ` · merged ${esc(date(merge.start))}` : d.closed ? "" : " · in progress"}
      ${s.pr && /^https?:/.test(s.pr) ? ` · <a href="${esc(s.pr)}" target="_blank" rel="noopener noreferrer">PR</a>` : ""}</div>
    ${d.notice ? `<div class="h-notice">${esc(d.notice)}</div>` : ""}
    <section class="card h-sec"><h2>Trace <small class="mut">spec → PR → tasks → each task's commit</small></h2>${traceHTML(d, esc)}</section>
    ${numbersHTML(d, esc)}
    <section class="card h-sec"><h2>Spec path</h2>${stagesHTML(d, esc)}</section>
    <section class="card h-sec"><h2>Tasks over time <small class="mut">${esc(time(d.start))} → ${esc(time(d.end))}</small></h2>${tasksHTML(d, esc)}</section>
    <details class="card h-sec h-all"><summary><h2>All commits <small class="mut">${esc(d.numbers.commits.current)} current${replaced ? `, ${esc(replaced)} replaced` : ""}</small></h2></summary>
      ${commitsHTML(d, esc)}</details>`;
  app.querySelectorAll("[data-marker]").forEach((b) => (b.onclick = () => {
    const [i, j] = b.dataset.marker.split(":").map(Number);
    openMarker(d.tasks[i], d.tasks[i].markers[j], esc);
  }));
  app.querySelectorAll("[data-commit]").forEach((b) => (b.onclick = () => openCommit(d.commits[Number(b.dataset.commit)], esc)));
  clearTimeout(pending);
  if (d.closed) { state.onEvent = null; return; }
  state.onEvent = (kind, data) => {
    if (!LIVE.includes(kind) || String(data?.spec || "").toUpperCase() !== s.id) return;
    clearTimeout(pending);
    pending = setTimeout(() => {
      if (location.hash === route) historyScreen(ctx).catch((e) => console.error("history:", e));
    }, 300);
  };
}
