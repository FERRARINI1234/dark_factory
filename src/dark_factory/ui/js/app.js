// dark_factory UI: the validated mock screens, fed by /api and live events from /api/events.
import { knowledgeScreen } from "./knowledge.js";
import { metricsScreen } from "./metrics.js";
import { historyScreen } from "./history.js";
import { boardScreen } from "./board.js";
import { reportScreen } from "./report.js";

const $ = (sel) => document.querySelector(sel);
const app = $("#app");
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const usd = (v) => "US$ " + Number(v || 0).toFixed(2);
const num = (v) => Number(v || 0).toLocaleString("en-US");
const STATUSES = ["todo", "doing", "blocked", "done"];

const statusLabel = (st) => (st || "idle").replaceAll("_", " ");
const statusClass = (st) => ({ working: "live", stuck: "err", resuming: "wait", alerted: "wait" })[st] || "idle";

async function api(path, options = {}) {
  const r = await fetch("/api" + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

const state = { factory: null, agents: [], feed: [] };
const nameOf = (uuid) => state.agents.find((p) => p.uuid === uuid)?.name || uuid || "—";
const pauseLabel = (paused) => (paused ? "Resume factory" : "Pause factory");

async function reload() {
  [state.factory, state.agents] = await Promise.all([api("/factory"), api("/agents")]);
  $("#title").textContent = "dark_factory · " + state.factory.name;
  $("#bt-pause").textContent = pauseLabel(state.factory.paused);
}

// ---------- screens ----------
const screens = {
  async metrics(arg) {
    await metricsScreen({ app, api, esc, arg });
  },

  async report() {
    await reportScreen({ app, api, esc });
  },

  async knowledge(arg) {
    await knowledgeScreen({ app, api, esc, arg });
  },

  async board() {
    await boardScreen({ app, api, esc, state, openTimeline });
  },

  async factory() {
    const f = state.factory;
    const specs = await api("/specs");
    const working = state.agents.filter((p) => p.state?.status === "working").length;
    app.innerHTML = `<h1>${esc(f.name)}</h1><div class="mut">${esc(f.description || "")}</div>
      <div class="kpis"><div><small>Agents</small><span>${state.agents.length}</span></div>
      <div><small>Working now</small><span>${working}</span></div>
      <div><small>Specs</small><span>${specs.length}</span></div>
      <div><small>Total spend</small><span>${usd(f.total_cost_usd)}</span></div>
      <div><small>Budget</small><span>${f.budget_usd ? usd(f.budget_usd) : "—"}</span></div></div>
      <div class="kv"><span>Target repository</span><span><code>${esc(f.target_repo)}</code> · base <code>${esc(f.base_branch)}</code></span>
      <span>Supervisor</span><span>${esc(nameOf(f.supervisor))}</span><span>PR reviewer</span><span>${esc(nameOf(f.reviewer))}</span>
      <span>QA</span><span>${f.qa ? esc(nameOf(f.qa)) : "—"}${f.qa_command ? ` · <code>${esc(f.qa_command)}</code>` : ""}</span>
      <span>Parallelism</span><span>${esc(f.max_parallel)} sessions</span>
      <span>Status</span><span class="st ${f.paused ? "wait" : "live"}">${f.paused ? "paused · " + esc(f.reason) : "running"}</span>
      <span>Browser notifications</span><span><button class="btn" id="bt-notify">${notificationsOn() ? "Turn off" : "Turn on"}</button>
      <span class="mut">stuck agent, failing checks, budget reached, PR opened, merge</span></span></div>`;
    $("#bt-notify").onclick = async () => {
      if (notificationsOn()) localStorage.removeItem("df-notifications");
      else if ("Notification" in window && (await Notification.requestPermission()) === "granted") localStorage.setItem("df-notifications", "1");
      route();
    };
  },

  async specs(arg, sub) {
    if (arg && sub === "history") return historyScreen({ app, api, esc, state, specId: decodeURIComponent(arg) });
    const specs = await api("/specs");
    if (!specs.length) {
      app.innerHTML = `<h1>Specs</h1><div class="empty">No specs yet. Send a request: the Supervisor turns it into a spec and tasks.</div>`;
      return;
    }
    app.innerHTML = `<h1>Specs</h1>` + specs.map((s) => `<div class="card" style="margin-bottom:14px">
      <h3>${esc(s.id)} · ${esc(s.title)} <button class="btn" data-timeline="${esc(s.id)}">Timeline</button>
        <a class="btn" href="#/specs/${encodeURIComponent(s.id)}/history">History</a></h3>
      <div class="mut">status <b>${esc(s.status)}</b> · owner ${esc(nameOf(s.owner))}${s.pr?.url ? ` · PR <code>${esc(s.pr.url)}</code> (${esc(s.pr.status)})` : ""}</div>
      ${s.budget_blocked ? `<div class="toolbar"><span class="st err">blocked by the budget</span><button class="btn" data-raise="${esc(s.id)}">Raise budget</button></div>` : ""}
      ${s.status === "awaiting_owner" ? (state.factory.approval === "owner"
        ? `<div class="toolbar"><button class="btn pri" data-approve="${esc(s.id)}">Approve merge</button><button class="btn danger" data-reject="${esc(s.id)}">Reject</button></div>`
        : `<div class="st wait">The reviewer approved: merge on the host; the factory carries on by itself.</div>`) : ""}
      <div class="kanban">${STATUSES.map((st) => `<div class="col"><h4>${st}</h4>${s.tasks.filter((t) => t.status === st).map((t) => `
        <div class="t"><b>${esc(t.id)}</b> ${esc(t.title)}<br><span class="mut">${esc(nameOf(t.assignee))}</span>
        ${t.awaiting_review ? '<span class="tag">review</span>' : ""}${t.blocker ? `<div class="st err">${esc(t.blocker)}</div>` : ""}
        ${t.commit ? `<div><code>${esc(t.commit.slice(0, 8))}</code></div>` : ""}</div>`).join("")}</div>`).join("")}</div></div>`).join("");
    app.querySelectorAll("[data-timeline]").forEach((b) => (b.onclick = () => openTimeline(b.dataset.timeline)));
    const decide = async (id, approve, reasons = []) => {
      try { await api(`/specs/${encodeURIComponent(id)}/approval`, { method: "POST", body: { approve, reasons } }); }
      catch (e) { alert(e.message); }
      route();
    };
    app.querySelectorAll("[data-raise]").forEach((b) => (b.onclick = async () => {
      const amount = Number(prompt("How much to add to this spec's budget (US$)?", "5"));
      if (!(amount > 0)) return;
      try { await api(`/specs/${encodeURIComponent(b.dataset.raise)}/raise-budget`, { method: "POST", body: { more_usd: amount } }); }
      catch (e) { alert(e.message); }
      route();
    }));
    app.querySelectorAll("[data-approve]").forEach((b) => (b.onclick = () => decide(b.dataset.approve, true)));
    app.querySelectorAll("[data-reject]").forEach((b) => (b.onclick = () => {
      const text = prompt("Reasons for rejecting (one per line; each becomes a task):");
      if (text && text.trim()) decide(b.dataset.reject, false, text.split("\n"));
    }));
  },

  async runs() {
    const specs = await api("/specs");
    const current = {};
    specs.forEach((s) => s.tasks.filter((t) => t.status === "doing" && t.assignee).forEach((t) => (current[t.assignee] = `${s.id}/${t.id} ${t.title}`)));
    const roots = state.agents.filter((p) => !p.manager);
    const node = (p) => {
      const e = p.state || {};
      const pct = Math.min(100, Math.round((100 * (e.context || 0)) / (p.context_window_max || 1)));
      const reports = state.agents.filter((x) => x.manager === p.uuid);
      const cls = e.status === "working" ? "live" : "";
      return `<li><div class="node ${cls} ${p.manager ? "" : "sup"}" data-p="${esc(p.uuid)}">
        ${p.created_by ? '<span class="new">hired</span>' : ""}
        <div class="role">${esc(p.title)}</div><div class="nm">${esc(p.name)}</div>
        <div class="task">${esc(current[p.uuid] || "no task")}</div>
        <div class="st ${statusClass(e.status)}">${esc(statusLabel(e.status))}</div>
        <div class="ctx"><i class="${pct >= 80 ? "hi" : ""}" style="width:${pct}%"></i></div>
        <div class="mut">${num(e.context)} / ${num(p.context_window_max)} · ${usd(e.cost_usd)}</div>
        <span class="tag prov-${p.provider === "claude" ? "claude" : "google"}">${esc(p.provider)} · ${esc(p.model)}</span></div>
        ${reports.length ? `<ul>${reports.map(node).join("")}</ul>` : ""}</li>`;
    };
    app.innerHTML = `<h1>Live runs</h1>
      <div class="two"><div class="canvas tree"><ul>${roots.map(node).join("")}</ul></div>
      <div class="card"><h2>Live trace</h2><div class="feed" id="feed">${feedHTML()}</div></div></div>`;
    app.querySelectorAll(".node").forEach((n) => n.addEventListener("click", () => openAgent(n.dataset.p)));
  },

  async team() {
    const order = [];
    const visit = (p, level) => {
      order.push([p, level]);
      state.agents.filter((x) => x.manager === p.uuid).forEach((x) => visit(x, level + 1));
    };
    state.agents.filter((p) => !p.manager || !state.agents.some((x) => x.uuid === p.manager)).forEach((p) => visit(p, 0));
    app.innerHTML = `<div class="toolbar" style="justify-content:space-between"><h1 style="margin:0">Team</h1>
      <button class="btn pri" id="team-hire">+ Hire agent</button></div>
      <div class="mut">Click an agent to see its memory and open the chat. The hierarchy defines who delegates to whom.</div>
      <table style="margin-top:12px"><tr><th>Name</th><th>Title</th><th>Provider / model</th><th>Role</th><th>Status</th><th>Spend</th><th></th></tr>
      ${order.map(([p, level]) => `<tr class="click ${p.active ? "" : "inactive"}" data-p="${esc(p.uuid)}">
      <td style="padding-left:${10 + level * 22}px">${level ? '<span class="mut">↳</span> ' : ""}<b>${esc(p.name)}</b>${p.active ? "" : ' <span class="tag">dismissed</span>'}
      ${p.can_hire ? '<span class="tag">hires</span>' : ""}</td>
      <td>${esc(p.title)}</td><td>${esc(p.provider)} · ${esc(p.model)}</td><td>${esc(p.role)}</td>
      <td><span class="st ${statusClass(p.state?.status)}">${esc(statusLabel(p.state?.status))}</span></td><td>${usd(p.state?.cost_usd)}</td>
      <td class="actions"><button class="btn" data-edit="${esc(p.uuid)}">Edit</button>
      <button class="btn ${p.active ? "danger" : ""}" data-active="${esc(p.uuid)}">${p.active ? "Dismiss" : "Rehire"}</button></td></tr>`).join("")}</table>`;
    $("#team-hire").onclick = () => openEditor();
    app.querySelectorAll("tr.click").forEach((r) => r.addEventListener("click", () => openAgent(r.dataset.p)));
    app.querySelectorAll("button[data-edit]").forEach((b) => b.addEventListener("click", (ev) => {
      ev.stopPropagation();
      openEditor(state.agents.find((p) => p.uuid === b.dataset.edit));
    }));
    app.querySelectorAll("button[data-active]").forEach((b) => b.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const p = state.agents.find((x) => x.uuid === b.dataset.active);
      if (p.active && !confirm(`Dismiss ${p.name}? The session ends; the memory and files stay.`)) return;
      try { await api("/agents/" + p.uuid, { method: "PATCH", body: { active: !p.active } }); }
      catch (e) { alert(e.message); }
      await reload();
      route();
    }));
  },

  async roles() {
    const list = await api("/roles");
    app.innerHTML = `<h1>Roles</h1><div class="mut">The .md body each agent takes on. Editing a shared role affects every agent that uses it.</div>
      <table style="margin-top:12px"><tr><th>Role</th><th>Source</th><th>Used by</th><th></th></tr>
      ${list.map((a) => `<tr><td><b>${esc(a.name)}</b><div class="mut">${esc(a.description)}</div></td><td class="mut">${esc(a.source)}</td>
      <td>${esc(a.used_by.join(", ") || "—")}</td><td><button class="btn" data-a="${esc(a.name)}">View / edit</button></td></tr>`).join("")}</table>`;
    app.querySelectorAll("button[data-a]").forEach((b) => b.addEventListener("click", () => editRole(b.dataset.a)));
  },

  async files() {
    const tree = await api("/files?depth=4");
    const ul = (items) => `<ul>${items.map((i) => i.folder
      ? `<li class="dir">📁 ${esc(i.name)}${i.children ? ul(i.children) : ""}</li>`
      : `<li data-c="${esc(i.path)}">📄 ${esc(i.name)}</li>`).join("")}</ul>`;
    app.innerHTML = `<h1>Factory files</h1><div class="mut">Everything is .md in the factory's git (repo/, worktrees/ and .runtime/ stay out of version control).</div>
      <div class="files" style="margin-top:12px"><div class="card">${ul(tree)}</div><div><pre class="md" id="file-view">Pick a file.</pre></div></div>`;
    app.querySelectorAll("li[data-c]").forEach((li) => li.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      $("#file-view").textContent = (await api("/file?path=" + encodeURIComponent(li.dataset.c))).content;
    }));
  },

  async chat(uuid) {
    const p = await api("/agents/" + uuid);
    document.title = "Chat · " + p.name;
    app.innerHTML = `<div class="chat" style="margin:-22px"><aside><h2>${esc(p.name)}</h2><div class="mut">${esc(p.title)}</div>
      <div class="kv"><span>Provider</span><span>${esc(p.provider)} · ${esc(p.model)}</span><span>Role</span><span>${esc(p.role)}</span>
      <span>Manager</span><span>${esc(nameOf(p.manager))}</span><span>Status</span><span id="ch-st">${esc(statusLabel(p.state?.status))}</span><span>Isolation</span><span>${esc(p.isolation || "")}</span></div>
      ${p.state?.status === "stuck" ? '<button class="btn danger" id="bt-resume">Resume agent</button>' : ""}
      <label class="check"><input type="checkbox" id="urgent"> Urgent (interrupts the current turn)</label></aside>
      <div><div class="msgs" id="msgs"></div><div class="compose"><input id="inp" placeholder="Talk to ${esc(p.name)}: your message enters the session as an intervention">
      <button class="btn pri" id="send">Send</button></div></div></div>`;
    const draw = async () => {
      const conversation = await api(`/agents/${uuid}/chat`);
      $("#msgs").innerHTML = conversation.map((m) => {
        const cls = m.role === "entry" ? "me" : m.role === "tool" ? "sys" : "";
        const who = m.role === "entry" ? "to " + p.name : m.role === "tool" ? "tool" : p.name;
        return `<div class="msg ${cls}"><div class="who">${esc(who)} · ${esc((m.at || "").slice(11, 19))}</div>${esc(m.text).replace(/\n/g, "<br>")}</div>`;
      }).join("");
      $("#msgs").scrollTop = 1e9;
    };
    const resume = $("#bt-resume");
    if (resume) resume.onclick = async () => {
      await api(`/agents/${uuid}/resume`, { method: "POST" });
      resume.remove();
      $("#ch-st").textContent = "idle";
    };
    const send = async () => {
      const i = $("#inp");
      if (!i.value.trim()) return;
      await api(`/agents/${uuid}/chat`, { method: "POST", body: { text: i.value, urgent: $("#urgent").checked } });
      i.value = "";
    };
    $("#send").addEventListener("click", send);
    $("#inp").addEventListener("keydown", (e) => e.key === "Enter" && send());
    state.onEvent = (kind, d) => {
      if (d.agent === uuid) { draw(); if (d.status) $("#ch-st").textContent = statusLabel(d.status); }
    };
    await draw();
  },
};

function feedHTML() {
  return state.feed.slice(-200).reverse().map((f) => `<div><span class="mut">${esc(f.at.slice(11, 19))}</span> <b>${esc(nameOf(f.agent))}</b> ${esc(f.text)}</div>`).join("") || '<div class="mut">No events yet.</div>';
}

// ---------- drawer, editor, roles, request ----------
const EVENT_LABEL = {
  spec: "spec", task: "task", checks: "checks", checks_aborted: "checks", commit: "commit", review: "review",
  qa: "QA", stuck: "stuck", approval: "owner", budget: "budget",
};
function describeEvent(ev) {
  const who = nameOf(ev.assignee || ev.agent || ev.reviewer || ev.qa);
  switch (ev.kind) {
    case "spec": return `→ <b>${esc(ev.status)}</b>${ev.pr && ev.status === "pr_open" ? ` · <code>${esc(ev.pr)}</code>` : ""}`;
    case "task": return `<b>${esc(ev.task)}</b> ${esc(ev.action || ev.status)}${ev.reason ? `: ${esc(ev.reason)}` : ""} · ${esc(who)}`;
    case "checks": return `${esc(ev.label)}${ev.task ? " " + esc(ev.task) : ""}: <span class="st ${ev.ok ? "live" : "err"}">${ev.ok ? "ok" : "failed"}</span>`;
    case "checks_aborted": return `${esc(ev.label)}${ev.task ? " " + esc(ev.task) : ""}: aborted${ev.error ? ` · ${esc(ev.error)}` : ""}`;
    case "review": return `${esc(ev.decision)} · ${esc(who)}${ev.comments ? `<div class="mut">${esc(ev.comments)}</div>` : ""}`;
    case "qa": return `${esc(ev.decision)}${ev.reasons ? `<div class="mut">${ev.reasons.map(esc).join("<br>")}</div>` : ""}`;
    case "approval": return `${esc(ev.decision)}${ev.reasons?.length ? `<div class="mut">${ev.reasons.map(esc).join("<br>")}</div>` : ""}`;
    case "budget": return ev.reached ? `budget reached · ${usd(ev.cost_usd)} of ${usd(ev.budget_usd)}` : `budget raised to ${usd(ev.budget_usd)}`;
    case "stuck": return `${esc(who)} on ${esc(ev.task)}: ${esc(ev.reason)}`;
    default: return esc(ev.action || "");
  }
}

async function openTimeline(specId) {
  const events = await api(`/specs/${encodeURIComponent(specId)}/timeline`);
  const d = $("#drawer");
  d.innerHTML = `<button class="btn" style="float:right" id="close">✕</button><h2>${esc(specId)} · timeline</h2>
    ${events.length ? `<ol class="timeline">${events.map((ev) => `<li><small>${esc(ev.at.slice(5, 16).replace("T", " "))} · US$ ${Number(ev.running_cost_usd).toFixed(4)}</small>
      <span class="tag">${esc(EVENT_LABEL[ev.kind] || ev.kind)}</span> ${describeEvent(ev)}</li>`).join("")}</ol>`
      : `<div class="empty">No events recorded for this spec.</div>`}`;
  d.classList.add("open");
  $("#close").onclick = () => d.classList.remove("open");
}

async function openAgent(uuid) {
  const p = await api("/agents/" + uuid);
  const d = $("#drawer");
  d.innerHTML = `<button class="btn" style="float:right" id="close">✕</button><h2>${esc(p.name)}</h2><div class="mut">${esc(p.title)} · <code>${esc(p.uuid)}</code></div>
    <div class="toolbar"><button class="btn pri" id="d-chat">Open chat</button><button class="btn" id="d-edit">Edit agent</button></div>
    <div class="kv"><span>Role</span><span>${esc(p.role)}</span><span>Skills</span><span>${esc((p.skills || []).join(", ") || "—")}</span>
    <span>MCPs</span><span>${esc((p.mcps || []).join(", ") || "—")}</span><span>Context window</span><span>${num(p.context_window_max)} tokens</span>
    <span>Can hire</span><span>${p.can_hire ? "yes, up to " + esc(p.max_reports) : "no"}</span></div>
    ${["AGENT.md", "MEMORY.md", "TASKS.md"].map((n) => `<h3>${n}</h3><pre class="md">${esc(p.files[n])}</pre>`).join("")}`;
  d.classList.add("open");
  $("#close").onclick = () => d.classList.remove("open");
  $("#d-chat").onclick = () => window.open(location.pathname + "#/chat/" + uuid, "_blank");
  $("#d-edit").onclick = () => openEditor(p);
}

// A list of choices: checkboxes when the factory defines the catalog; otherwise free text separated by commas.
function listField(id, label, available, current) {
  if (!available.length) {
    return `<label>${label} (comma separated)</label><input type="text" id="${id}" value="${esc(current.join(", "))}">`;
  }
  const extras = current.filter((x) => !available.includes(x));
  return `<label>${label}</label><div class="chips" id="${id}">${[...available, ...extras].map((x) => `<label class="chip">
    <input type="checkbox" value="${esc(x)}" ${current.includes(x) ? "checked" : ""}> ${esc(x)}</label>`).join("")}</div>`;
}

function readList(id) {
  const el = $("#" + id);
  if (el.tagName === "INPUT") return el.value.split(",").map((s) => s.trim()).filter(Boolean);
  return [...el.querySelectorAll("input:checked")].map((c) => c.value);
}

async function openEditor(p = null) {
  const roles = await api("/roles");
  const f = state.factory;
  const m = $("#modal");
  const v = p || { provider: "claude", model: "claude-haiku-5-5", context_window_max: 120000, max_reports: 5, manager: f.supervisor };
  m.innerHTML = `<div class="form"><h2>${p ? "Edit " + esc(p.name) : "Hire agent"}</h2>
    <div class="f2"><div><label>Name</label><input type="text" id="e-name" value="${esc(v.name || "")}" placeholder="e.g. Lia"></div>
    <div><label>Title</label><input type="text" id="e-title" value="${esc(v.title || "")}" placeholder="e.g. QA"></div></div>
    <div class="f2"><div><label>Provider</label><select id="e-prov"><option value="claude">Claude Code</option><option value="cursor">Cursor</option><option value="opencode">OpenCode</option><option value="antigravity">Antigravity</option></select></div>
    <div><label>Model</label><input type="text" id="e-model" list="e-models" value="${esc(v.model)}"><datalist id="e-models"></datalist></div></div>
    <div class="f2"><div><label>Role</label><select id="e-role">${roles.map((a) => `<option ${a.name === v.role ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select></div>
    <div><label>Manager</label><select id="e-manager"><option value="">— (top)</option>${state.agents.filter((x) => x.uuid !== v.uuid && x.active).map((x) => `<option value="${esc(x.uuid)}" ${x.uuid === v.manager ? "selected" : ""}>${esc(x.name)} · ${esc(x.title)}</option>`).join("")}</select></div></div>
    ${listField("e-skills", "Skills", f.available_skills || [], v.skills || [])}
    ${listField("e-mcps", "MCPs", f.available_mcps || [], v.mcps || [])}
    <label>Maximum context window: <b id="e-ctxv">${num(v.context_window_max)}</b> tokens (the session renews when it reaches the factory limit)</label>
    <input type="range" id="e-ctx" min="20000" max="1000000" step="10000" value="${Number(v.context_window_max)}" style="width:100%">
    <div class="f2"><div class="check"><input type="checkbox" id="e-hire" ${v.can_hire ? "checked" : ""}><label for="e-hire" style="margin:0;color:var(--txt)">Can hire reports</label></div>
    <div id="e-max-box"><label>Maximum reports</label><input type="number" id="e-max" min="1" max="50" value="${Number(v.max_reports || 5)}"></div></div>
    <label>About (free text, goes into the agent's context)</label><textarea id="e-about" rows="4">${esc(v.about || "")}</textarea>
    <label>Personality (tone, values, work style, collaboration)</label><textarea id="e-pers" rows="3" placeholder="Tone: direct and friendly. Values: simplicity, tests first. Collaboration: asks the manager early.">${esc(v.personality || "")}</textarea>
    <div class="toolbar" style="justify-content:flex-end"><button class="btn" id="e-cancel">Cancel</button><button class="btn pri" id="e-save">Save</button></div>
    <div class="st err" id="e-error"></div></div>`;
  m.classList.add("open");
  const suggest = () => {
    $("#e-models").innerHTML = ((f.suggested_models || {})[$("#e-prov").value] || []).map((x) => `<option value="${esc(x)}">`).join("");
  };
  const showMax = () => ($("#e-max-box").style.visibility = $("#e-hire").checked ? "visible" : "hidden");
  $("#e-prov").value = v.provider;
  $("#e-prov").onchange = () => {
    suggest();
    const list = (f.suggested_models || {})[$("#e-prov").value] || [];
    if (list.length && !list.includes($("#e-model").value)) $("#e-model").value = list[0];
  };
  suggest();
  showMax();
  $("#e-hire").onchange = showMax;
  $("#e-ctx").oninput = (e) => ($("#e-ctxv").textContent = num(e.target.value));
  $("#e-cancel").onclick = () => m.classList.remove("open");
  $("#e-save").onclick = async () => {
    const missing = [["#e-name", "name"], ["#e-title", "title"], ["#e-model", "model"]].filter(([id]) => !$(id).value.trim()).map(([, n]) => n);
    if (missing.length) { $("#e-error").textContent = "Fill in: " + missing.join(", "); return; }
    const body = {
      name: $("#e-name").value.trim(), title: $("#e-title").value.trim(), provider: $("#e-prov").value, model: $("#e-model").value.trim(),
      role: $("#e-role").value, manager: $("#e-manager").value || null, skills: readList("e-skills"), mcps: readList("e-mcps"),
      context_window_max: Number($("#e-ctx").value), can_hire: $("#e-hire").checked,
      max_reports: Number($("#e-max").value), about: $("#e-about").value, personality: $("#e-pers").value,
    };
    try {
      await api(p ? "/agents/" + p.uuid : "/agents", { method: p ? "PATCH" : "POST", body });
      m.classList.remove("open");
      await reload();
      route();
    } catch (e) { $("#e-error").textContent = e.message; }
  };
}

async function editRole(name) {
  const a = await api("/roles/" + encodeURIComponent(name));
  const m = $("#modal");
  const notice = a.used_by.length > 1 ? `<div class="st wait">Shared by ${esc(a.used_by.join(", "))}: the edit affects all of them.</div>` : "";
  m.innerHTML = `<div class="form" style="width:860px"><h2>${esc(a.name)}</h2><div class="mut"><code>${esc(a.path)}</code></div>${notice}
    <textarea class="code" id="a-text">${esc(a.text)}</textarea>
    <div class="toolbar" style="justify-content:flex-end"><input type="text" id="a-suffix" placeholder="duplicate just for… (e.g. Diego)">
    <button class="btn" id="a-dup">Duplicate</button><button class="btn" id="a-cancel">Close</button><button class="btn pri" id="a-save">Save</button></div>
    <div class="st err" id="a-error"></div></div>`;
  m.classList.add("open");
  $("#a-cancel").onclick = () => m.classList.remove("open");
  $("#a-save").onclick = async () => {
    try { await api("/roles/" + encodeURIComponent(name), { method: "PUT", body: { text: $("#a-text").value } }); m.classList.remove("open"); route(); }
    catch (e) { $("#a-error").textContent = e.message; }
  };
  $("#a-dup").onclick = async () => {
    if (!$("#a-suffix").value.trim()) return;
    try { await api("/roles/" + encodeURIComponent(name) + "/duplicate", { method: "POST", body: { suffix: $("#a-suffix").value } }); }
    catch (e) { $("#a-error").textContent = e.message; return; }
    m.classList.remove("open"); route();
  };
}

function openRequest() {
  const m = $("#modal");
  m.innerHTML = `<div class="form"><h2>New request</h2><div class="mut">It goes to the Supervisor, who writes the spec and the tasks and delegates on its own.</div>
    <label>Title</label><input type="text" id="rq-title"><label>Description</label><textarea id="rq-text" rows="8"></textarea>
    <label>Priority</label><select id="rq-prio"><option>normal</option><option>high</option><option>low</option></select>
    <div class="toolbar" style="justify-content:flex-end"><button class="btn" id="rq-cancel">Cancel</button><button class="btn pri" id="rq-send">Send</button></div></div>`;
  m.classList.add("open");
  $("#rq-cancel").onclick = () => m.classList.remove("open");
  $("#rq-send").onclick = async () => {
    if (!$("#rq-title").value.trim()) return;
    await api("/requests", { method: "POST", body: { title: $("#rq-title").value, text: $("#rq-text").value, priority: $("#rq-prio").value } });
    m.classList.remove("open");
  };
}

// ---------- routing and events ----------
async function route() {
  const [, name = "factory", arg, sub] = location.hash.split("/");
  state.onEvent = null;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("on", a.dataset.r === name));
  try { await (screens[name] || screens.factory)(arg, sub); }
  catch (e) { app.innerHTML = `<div class="empty">Error: ${esc(e.message)}</div>`; }
}

const notificationsOn = () => localStorage.getItem("df-notifications") === "1" && "Notification" in window && Notification.permission === "granted";

const EVENT_KINDS = [
  "factory", "agent", "task", "spec", "checks", "checks_started", "checks_aborted", "review", "approval", "budget",
  "stuck", "knowledge", "notification", "turn", "commit", "qa", "handoff", "trace",
];
let redraw = null;
function live() {
  const source = new EventSource("/api/events");
  const handle = (kind) => source.addEventListener(kind, async (ev) => {
    const d = JSON.parse(ev.data);
    if (kind === "notification" && notificationsOn()) new Notification(d.title, { body: d.text, tag: d.event });
    if (kind === "trace") {
      const text = d.event === "tool" ? "→ " + (d.data?.name || "") : d.event === "error" ? "error: " + (d.data?.stderr || "") : (d.data?.text || "").slice(0, 160);
      state.feed.push({ at: d.at, agent: d.agent, text });
      if ($("#feed")) $("#feed").innerHTML = feedHTML();
    }
    if (kind === "factory" && state.factory && "paused" in d) {
      // the header button applies to every screen, even those that handle their own events
      Object.assign(state.factory, { paused: d.paused, reason: d.reason });
      $("#bt-pause").textContent = pauseLabel(d.paused);
    }
    if (state.onEvent) { state.onEvent(kind, d); return; }
    if (["agent", "spec", "task", "factory"].includes(kind)) {
      clearTimeout(redraw);
      redraw = setTimeout(async () => { await reload(); route(); }, 400);
    }
  });
  EVENT_KINDS.forEach(handle);
}

$("#bt-request").onclick = openRequest;
$("#bt-hire").onclick = () => openEditor();
$("#bt-pause").onclick = async () => { await api(state.factory.paused ? "/resume" : "/pause", { method: "POST" }); await reload(); route(); };
window.addEventListener("hashchange", route);
await reload();
await route();
live();
