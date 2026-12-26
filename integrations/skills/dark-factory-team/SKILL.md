---
name: dark-factory-team
description: Builds and adjusts the team of a Dark Factory factory. Hires, edits and disables agents; sets their manager, provider (Claude Code or Cursor), model, skills, MCPs and context window; and edits, duplicates or assigns roles. Use when the user wants to create or change agents, reorganize the hierarchy, or switch models to spend less.
---

# Factory team: agents and roles

An **agent** is a role with an identity:
`role (.md) + name + title + provider/model + manager + skills + MCPs + context window + memory`.

A **role** is a `.md` file with the instructions for the job. It can come from:
- the factory's `roles/` folder;
- a catalog (for example `~/.claude/agents`);
- a direct path.

One role can serve several agents.

## Tools

| To | `dark-factory-admin` MCP | CLI |
|---|---|---|
| List agents | `admin_list_agents` | `dark-factory agent list` |
| Hire | `admin_hire_agent(name, title, provider, model, role, manager, skills, mcps, context_window_max, can_hire, about, personality)` | `dark-factory agent hire <name> --title ... --role ... --manager ... --provider ... --model ...` |
| Edit (only the fields given) | `admin_edit_agent(agent, ...)` | `dark-factory agent edit <name> --model ...` |
| Disable (the memory is kept) | `admin_disable_agent(agent)` | `dark-factory agent disable <name>` |
| List / show roles | `admin_list_roles` / `admin_get_role` | `dark-factory role list` / `role show` |
| Edit a role | `admin_edit_role(role, text)` | `dark-factory role edit <name>` |
| Change an agent's role | `admin_set_role(agent, role, duplicate)` | `agent edit --role` |
| Apply a team template | `admin_apply_team(model)` | `dark-factory factory teams` lists them |

The UI can also hire and edit agents, in the **Team** tab.

## How to decide

- **Hierarchy:** everyone has a manager except the Supervisor. Only a manager assigns, integrates and sends back
  tasks. Keep the tree shallow: Supervisor, then leads (if any), then the agents doing the tasks.
- **Provider and model:**
  - `claude`, with the Claude Code models. As a rule: Opus or Sonnet for the Supervisor and the Reviewer, Haiku
    for agents doing simple tasks.
  - `cursor`, with the Cursor CLI models (e.g. `composer-2.5`). The factory does not measure Cursor's spend in
    dollars.
  - To save money, switch the model of the agents doing tasks first, then the Reviewer's.
- **Hiring on their own:** `can_hire=true` lets an agent hire reports (up to its limit). Give it only to leads.
- **Skills and MCPs:** use names that exist in `available_skills` and `available_mcps` in `FACTORY.md`. A new
  MCP takes effect from the agent's next session.
- **Context window:** when the configured limit (`compaction_pct`) is reached, the agent writes a handoff and
  starts a fresh session. Smaller windows cost less per turn.
- **Shared role:** editing a role used by several agents changes all of them. To change only one, use
  `admin_set_role(..., duplicate=true)`, which creates a copy just for that agent.
- Confirm with the user before disabling an agent with a task in `doing`; check that in `admin_status`.
