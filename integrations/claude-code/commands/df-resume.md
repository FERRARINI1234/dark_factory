---
description: "Resume a Dark Factory factory, or unstick a stuck agent"
argument-hint: "[agent]"
---

Use the `dark-factory-operate` skill.

If `$ARGUMENTS` names an agent, unstick it with `admin_resume_agent` (without the MCP: `dark-factory agent resume <agent>`). Otherwise, resume the factory with `admin_resume`.

If the factory was paused because it hit the budget, warn the user first: it will pause again until the budget is raised.
