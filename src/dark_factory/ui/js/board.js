// Board tab: every task of the open specs, by status, live. Read only: the flow moves tasks, not the board.
const sel = { spec: "", assignee: "", inProgressOnly: false, lanes: false, showDone: false };
const DONE_VISIBLE = 3;
const REFRESH_MS = 60000;
let clock = null;
let pending = null;
let request = 0; // only the response to the latest request draws the board

const STATUS_LABEL = { todo: "To do", doing: "In progress", blocked: "Blocked", done: "Done" };

function ago(since, now) {
  if (!since) return "—";
  const min = Math.max(0, Math.floor((now - new Date(since)) / 60000));
  if (min < 60) return `${min} min ago`;
  const h = Math.floor(min / 60);
  return h < 24 ? `${h} h${min % 60 ? ` ${min % 60} min` : ""} ago` : `${Math.floor(h / 24)} d ${h % 24} h ago`;
}

function filter(cards) {
  return cards.filter((c) => (!sel.spec || c.spec === sel.spec) && (!sel.assignee || c.assignee?.uuid === sel.assignee));
}

function cardHTML(c, specs, now, esc) {
  const who = c.assignee ? `${esc(c.assignee.name)} · ${esc(c.assignee.provider)}` : "unassigned";
  const initial = c.assignee ? esc(c.assignee.name.slice(0, 1).toUpperCase()) : "?";
  const badges = [
    c.checks_running ? `<div class="b-badge live">checks running · ${esc(c.checks_running)}</div>` : "",
    c.stuck_agent ? `<div class="b-badge err">agent stuck</div>` : "",
    c.stop_reason && !c.stuck_agent ? `<div class="b-badge wait">stopped: ${esc(c.stop_reason)}</div>` : "",
    c.blocker ? `<div class="b-badge err">${esc(c.blocker)}</div>` : "",
    c.awaiting_review ? `<div class="b-badge">awaiting review</div>` : "",
  ].join("");
  return `<button class="b-card${c.stop ? " stopped" : ""}${c.status === "blocked" ? " blocked" : ""}" data-spec="${esc(c.spec)}" data-task="${esc(c.task)}"
      title="${esc(specs[c.spec] || "")}">
    <div class="b-top"><code>${esc(c.task)}</code><span class="tag b-spec">${esc(c.spec)}</span>${c.system ? `<span class="tag">system</span>` : ""}</div>
    <div class="b-title">${esc(c.title)}</div>
    <div class="b-foot"><span class="b-avatar" aria-hidden="true">${initial}</span><span>${who}</span>
      <span class="b-time">${esc(c.status === "done" ? "done " + ago(c.since, now) : ago(c.since, now))}</span></div>
    ${badges}</button>`;
}

function columnHTML(col, specs, now, esc) {
  let cards = filter(col.cards);
  let collapsed = 0;
  if (col.status === "done") {
    cards = [...cards].sort((a, b) => String(b.since || "").localeCompare(String(a.since || "")));
    if (!sel.showDone && cards.length > DONE_VISIBLE) {
      collapsed = cards.length - DONE_VISIBLE;
      cards = cards.slice(0, DONE_VISIBLE);
    }
  }
  const faded = sel.inProgressOnly && col.status !== "doing";
  const label = STATUS_LABEL[col.status] || col.label;
  return `<section class="b-col b-${esc(col.status)}${faded ? " faded" : ""}" aria-label="${esc(label)}">
    <h2><i></i>${esc(label)}<span class="b-count">${cards.length + collapsed}</span></h2>
    ${cards.map((c) => cardHTML(c, specs, now, esc)).join("") || `<div class="b-none">nothing here</div>`}
    ${collapsed ? `<button class="b-more" data-done="1">+ ${collapsed} done · show</button>` : ""}
    ${col.status === "done" && sel.showDone && cards.length > DONE_VISIBLE ? `<button class="b-more" data-done="0">collapse done</button>` : ""}
  </section>`;
}

function wipHTML(columns, esc) {
  const doing = filter(columns.find((c) => c.status === "doing")?.cards || []);
  const byAgent = new Map();
  doing.forEach((c) => c.assignee && byAgent.set(c.assignee.name, (byAgent.get(c.assignee.name) || 0) + 1));
  if (!byAgent.size) return "";
  return `<div class="b-wip"><span class="mut">In progress by agent:</span>${[...byAgent].map(([n, k]) => `<span class="pill">${esc(n)} <b>${k}</b></span>`).join("")}</div>`;
}

function gridHTML(columns, specs, now, esc) {
  return `<div class="b-grid">${columns.map((col) => columnHTML(col, specs, now, esc)).join("")}</div>`;
}

function lanesHTML(b, specs, now, esc) {
  const ids = b.specs.map((s) => s.id).filter((id) => !sel.spec || id === sel.spec);
  return ids.map((id) => {
    const columns = b.columns.map((col) => ({ ...col, cards: col.cards.filter((c) => c.spec === id) }));
    return `<div class="b-lane"><h3>${esc(id)} · ${esc(specs[id])}</h3>${gridHTML(columns, specs, now, esc)}</div>`;
  }).join("");
}

async function openTask({ api, esc, openTimeline }, spec, task) {
  const t = await api(`/specs/${encodeURIComponent(spec)}/tasks/${encodeURIComponent(task)}`);
  const d = document.querySelector("#drawer");
  const r = t.assignee;
  d.innerHTML = `<button class="btn" style="float:right" id="close" aria-label="Close">✕</button>
    <h2>${esc(t.spec)} / ${esc(t.task)}</h2><div class="b-title">${esc(t.title)}</div>
    <div class="toolbar">
      ${r ? `<button class="btn pri" id="b-chat">Talk to ${esc(r.name)}</button>` : ""}
      <button class="btn" id="b-timeline">Spec timeline</button>
      <a class="btn" href="#/specs/${encodeURIComponent(t.spec)}/history">Spec history</a>
    </div>
    <div class="kv"><span>Status</span><span>${esc(STATUS_LABEL[t.status] || t.status)}${t.since ? ` · ${esc(ago(t.since, new Date()))}` : ""}</span>
      <span>Assignee</span><span>${r ? `${esc(r.name)} · ${esc(r.provider)} · ${esc(r.model)}` : "—"}</span>
      ${t.system ? `<span>System</span><span>${esc(t.system)}</span>` : ""}
      ${t.depends_on.length ? `<span>Depends on</span><span>${esc(t.depends_on.join(", "))}</span>` : ""}
      ${t.commit ? `<span>Commit</span><span><code>${esc(t.commit.slice(0, 12))}</code></span>` : ""}
      ${t.checks_running ? `<span>Checks</span><span class="st live">running · ${esc(t.checks_running)}</span>` : ""}
      ${t.stop_reason ? `<span>Stopped</span><span class="st wait">${esc(t.stop_reason)}</span>` : ""}
      ${t.blocker ? `<span>Blocker</span><span class="st err">${esc(t.blocker)}</span>` : ""}</div>
    <h3>History</h3>
    ${t.events.length ? `<ol class="timeline">${t.events.map((ev) => `<li><small>${esc(ev.at.slice(5, 16).replace("T", " "))}</small>
      <span class="tag">${esc(ev.kind)}</span> ${esc(ev.text)}</li>`).join("")}</ol>`
      : `<div class="empty">No events recorded for this task.</div>`}
    <h3>Description</h3><pre class="md">${esc(t.body || "—")}</pre>`;
  d.classList.add("open");
  d.querySelector("#close").onclick = () => d.classList.remove("open");
  d.querySelector("#b-timeline").onclick = () => openTimeline(t.spec);
  if (r) d.querySelector("#b-chat").onclick = () => window.open(location.pathname + "#/chat/" + r.uuid, "_blank");
  d.querySelector("#close").focus();
}

function options(list, current, esc) {
  return list.map(([v, r]) => `<option value="${esc(v)}"${v === current ? " selected" : ""}>${esc(r)}</option>`).join("");
}

export async function boardScreen(ctx) {
  const { app, api, esc, state } = ctx;
  const n = ++request;
  const b = await api("/board");
  if (n !== request || !location.hash.startsWith("#/board")) return;
  const now = new Date();
  const specs = Object.fromEntries(b.specs.map((s) => [s.id, s.title]));
  const total = b.columns.reduce((n, c) => n + c.cards.length, 0);
  const assignees = new Map();
  b.columns.forEach((col) => col.cards.forEach((c) => c.assignee && assignees.set(c.assignee.uuid, c.assignee.name)));
  if (sel.spec && !specs[sel.spec]) sel.spec = "";
  if (sel.assignee && !assignees.has(sel.assignee)) sel.assignee = "";
  const hours = (s) => (s == null ? "off" : `${Math.round(s / 360) / 10} h`);
  const toggle = (key, label) => `<button class="btn${sel[key] ? " on" : ""}" data-toggle="${key}" aria-pressed="${sel[key]}">${label}</button>`;

  app.innerHTML = `<div class="b-head"><div><h1>Board</h1>
      <div class="mut">${b.specs.length} open specs · ${total} tasks · updated ${now.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })}</div></div>
    <div class="sp"></div>
    <div class="b-filters">
      <label>Spec<select id="b-spec">${options([["", "All"], ...b.specs.map((s) => [s.id, `${s.id} · ${s.title}`])], sel.spec, esc)}</select></label>
      <label>Assignee<select id="b-assignee">${options([["", "All"], ...assignees], sel.assignee, esc)}</select></label>
      ${toggle("inProgressOnly", "In progress only")}${toggle("lanes", "Lanes by spec")}
    </div></div>
    ${b.specs.length ? wipHTML(b.columns, esc) + (sel.lanes ? lanesHTML(b, specs, now, esc) : gridHTML(b.columns, specs, now, esc))
      : `<div class="empty">No open specs. Send a request: the Supervisor turns it into a spec and tasks, and they show up here.</div>`}
    <p class="mut b-note">Stopped: in progress with no activity (from the task or its assigned agent) for more than ${hours(b.limits.elapsed_s)}, blocked for more than ${hours(b.limits.blocked_s)},
      or assignee stuck. The board does not move tasks: the flow changes their status. Click a card to see its history and talk to the assignee.</p>`;

  const redraw = () => boardScreen(ctx).catch((e) => console.error("board:", e));
  // no automatic redraw while a filter is open: replacing the HTML would close the list mid-choice
  const auto = () => { if (!document.activeElement?.closest(".b-filters")) redraw(); };
  app.querySelector("#b-spec").onchange = (e) => { sel.spec = e.target.value; redraw(); };
  app.querySelector("#b-assignee").onchange = (e) => { sel.assignee = e.target.value; redraw(); };
  app.querySelectorAll("[data-toggle]").forEach((btn) => (btn.onclick = () => { sel[btn.dataset.toggle] = !sel[btn.dataset.toggle]; redraw(); }));
  app.querySelectorAll("[data-done]").forEach((btn) => (btn.onclick = () => { sel.showDone = btn.dataset.done === "1"; redraw(); }));
  app.querySelectorAll(".b-card").forEach((btn) => (btn.onclick = () => openTask(ctx, btn.dataset.spec, btn.dataset.task).catch((e) => console.error("task:", e))));

  state.onEvent = (kind) => {
    if (!["task", "checks", "checks_started", "checks_aborted", "agent", "spec"].includes(kind)) return;
    clearTimeout(pending);
    pending = setTimeout(auto, 300);
  };
  clearInterval(clock);
  clock = setInterval(() => {
    if (location.hash.startsWith("#/board")) auto();
    else clearInterval(clock);
  }, REFRESH_MS);
}
