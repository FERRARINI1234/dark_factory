---
name: dark-factory-operate
description: Follows and drives a running Dark Factory factory. Shows the overview and the board, submits requests, messages agents, pauses and resumes, shows a spec's tasks and history, and reports what was delivered. Use when the user asks how the factory is doing, wants to give it new work, wants to talk to an agent, or wants to pause or resume it.
---

# Operate a Dark Factory factory

Dark Factory is a local factory of AI agents organized in a hierarchy. A request reaches the Supervisor, who
turns it into a spec with tasks and assigns them to its reports. Each task becomes a commit, and the spec
becomes a PR reviewed by an agent. You **manage** the factory: you do not do the agents' work.

## How to act

Prefer the tools of the `dark-factory-admin` MCP. In Claude Code they show up as
`mcp__dark-factory-admin__<tool>`; in Cursor, by the tool name. If the MCP is not connected, or the factory is
not running, use the `dark-factory` CLI in the terminal. The table shows both ways.

| To | `dark-factory-admin` MCP | CLI |
|---|---|---|
| See the overview (always start here) | `admin_status` (`all_specs=true` includes merged specs) | `dark-factory status [--all]` |
| See the task board (what is in progress, blocked or stalled, across all specs) | `admin_board` (`in_progress_only=true` for just the In progress column) | `dark-factory board [--in-progress]` |
| See a spec's tasks | `admin_get_spec(spec_id="SPEC-003")` | `dark-factory status --spec SPEC-003` |
| See everything that happened in a spec, open or delivered (numbers, stages, tasks, commits) | `admin_spec_history(spec_id="SPEC-003")` | `dark-factory spec history SPEC-003` |
| See what the factory delivered in a period (specs, PRs, first-review approvals, time, cost) | `admin_report(period="30d")` | `dark-factory report --period 30d [--csv]` |
| See runs, tokens and cost | `admin_metrics(since="7d")` | `dark-factory metrics --since 7d` |
| Ask for new work | `submit_request(title, text, priority, issue)` | `dark-factory request "request"` (picks the factory; `--new-project` for something from scratch) |
| Message an agent | `admin_message_agent(agent, text, urgent)` | `dark-factory chat <agent>` (interactive) |
| Approve or reject a spec waiting for the owner | `admin_approve_spec(spec_id, decision, reasons)` (`decision`: `approve` or `reject`) | `dark-factory approve SPEC-003 [--reject "reason"]` |
| Raise the budget of a spec blocked by it | `admin_raise_budget(spec_id, more_usd)` | `dark-factory spec raise-budget SPEC-003 --amount 5` |
| Pause / resume the factory | `admin_pause` / `admin_resume` | buttons in the UI |
| Unstick an agent | `admin_resume_agent(agent)` | `dark-factory agent resume <agent>` |
| Ask the project's knowledge (rules, decisions, modules) | `admin_knowledge_context(topic)`, `admin_knowledge_search`, `admin_knowledge_read(no)` | `dark-factory knowledge search "..."` / `knowledge show <node>` |
| Record or correct a business rule | `admin_knowledge_save(kind, title, description, ...)` | edit the note under `knowledge/` |
| See what still needs curating in the knowledge | `admin_knowledge_gaps` | `dark-factory knowledge lint` |

The UI is at `http://127.0.0.1:7800`, or on the port used by `serve`. Offer the link when the user wants to see
the team tree live or the board.

## Good practices

- **Which factory.** Without `-f`, `dark-factory request` picks the factory named in the request, the one for
  the current folder, or the only one registered; when in doubt it lists the options: ask the user and run it
  again with `-f`. For something that does not exist yet, propose a name, a place (local, GitHub or Azure
  DevOps) and a team template, ask for the go-ahead and use `--new-project <name>`. A cited issue (`#12` or a
  URL) goes into the request and the PR closes it.
- **New work is a request, not a message.** Use `submit_request`: it reaches the Supervisor, becomes a spec and
  goes through review. Use `admin_message_agent` to guide an agent, correct its course or answer its question.
- **Write the request with what the Supervisor needs:**
  - the goal;
  - the context (files and modules involved);
  - the definition of done (what must exist and which tests prove it);
  - what is out of scope.
  A vague request becomes a vague spec.
- `urgent=true` interrupts the turn in progress. Use it only to correct something that is going the wrong way.
- Do not edit the factory's files (`specs/`, `agents/`, `.runtime/`) or the target repository by hand while it
  runs: the orchestrator is the only writer. Ask through the tools.
- Before pausing, confirm with the user: pausing holds every agent.
- When the user explains a business rule or a decision, record it in the knowledge (`admin_knowledge_save`,
  source `owner`): that is how the whole team learns it.
- When reporting the overview, highlight, in this order:
  1. stuck agents;
  2. blocked tasks;
  3. PRs waiting;
  4. spend close to the budget.

For problems (stuck agent, failing checks, conflict), use the `dark-factory-diagnose` skill.
