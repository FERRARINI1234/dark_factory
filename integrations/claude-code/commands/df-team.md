---
description: "View or change the team of a Dark Factory factory (agents, managers, models, roles)"
argument-hint: "[what to change]"
---

Use the `dark-factory-team` skill.

If `$ARGUMENTS` is empty, list the team with `admin_list_agents` as a tree: manager, reports, provider and model.

If the user asks for a change (hire, switch model, change manager, disable, edit a role):
1. propose the exact fields;
2. confirm with the user;
3. apply it with `admin_hire_agent`, `admin_edit_agent`, `admin_disable_agent` or `admin_set_role`;
4. show the result.
