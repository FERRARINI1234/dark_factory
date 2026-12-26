---
description: "Overview of a Dark Factory factory: state, team, specs and requests"
argument-hint: "[SPEC-NNN]"
---

Use the `dark-factory-operate` skill.

With several factories on this machine and none chosen (no spec id and no factory name in the request), show all of them with `dark-factory status --factories`: one line per factory plus the total, highlighting what is waiting for the owner and who is stuck. To follow along in the browser, `dark-factory dashboard` opens the dashboard for all of them at http://127.0.0.1:7799.

If `$ARGUMENTS` has a spec id (e.g. SPEC-003), show its tasks with `admin_get_spec`. Otherwise, call `admin_status`. Without the MCP, use `dark-factory status` (with `--spec <id>` in the first case).

If the question is about what is in progress, stalled or blocked, use `admin_board` (without the MCP, `dark-factory board`). The **Board** tab in the UI shows the same thing live.

Summarize in a few lines, in this order:
1. stuck agents;
2. blocked tasks;
3. PRs waiting;
4. spend against the budget;
5. who is working on what.

If there is a problem, suggest the next step (the `dark-factory-diagnose` skill).
