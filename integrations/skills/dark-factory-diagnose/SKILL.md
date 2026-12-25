---
name: dark-factory-diagnose
description: Diagnoses and unblocks a dark_factory factory. Covers stuck agents, failing checks, integration or base-branch conflicts, stalled PRs, a reached budget, a factory that will not start and leftover processes. Use when something in the factory looks stuck or wrong.
---

# Diagnose a dark_factory factory

Start with `admin_status` (or `dark-factory status`) and `admin_get_spec` on the suspect spec. Then follow the
symptom.

| Symptom | Likely cause | What to do |
|---|---|---|
| Agent shown as stuck | A turn went past `turn_timeout_s` without an answer, or the provider went down more times than `provider_retries` allows | Read the reason in the status. Check the provider (`claude` / `agent` logged in, `dark-factory doctor`) and unstick it with `admin_resume_agent`. Its manager has already been told and may have reassigned the task. |
| Task sent back to its assignee because the integration checks failed | The checks command failed on the task's code | Expected: the assignee fixes it and reports again. The log is in `.runtime/checks/<spec>/`. If it always fails the same way, check whether the checks pass on the target's `main`. |
| Task to fix the merge checks | The whole spec, already synced with the base branch, does not pass the checks | The Supervisor handles it. If the base branch itself is broken, tell the user. |
| Task to sync with the base branch | The target's `main` changed and conflicts with the spec | The Supervisor resolves it and calls `finish_sync`. Do not run `git rebase` by hand. |
| Spec awaiting a branch policy | Azure DevOps or GitHub branch policy | Needs a human action on the PR host. |
| Factory paused on its own | Budget reached | Show the spend. Raise `budget_usd` (committing `FACTORY.md`) or switch models, then `admin_resume`. For one spec blocked by its own budget, use `admin_raise_budget` (`dark-factory spec raise-budget`). |
| Nothing happens with a request | Factory paused, not running, or the request still waiting under `requests/` | `admin_status` shows the waiting requests. Check that `serve` is running. |
| `serve` refuses to start ("already running") | Another `serve` of the same factory | `dark-factory stop -f <factory>`. |
| Leftover `claude` / `agent` processes | `serve` killed with `kill -9` | `dark-factory stop` or the next `serve` ends the orphan sessions. |
| Agent gets "Permission denied" on a command | The command is in `sandbox.deny` | Intentional. Remove it from the list only if the user asks, and commit `FACTORY.md`. |

## Where to look

- `<factory>/.runtime/sessions/<uuid>/`: the session state (stuck, reason, attempts, last input).
- `<factory>/.runtime/checks/<spec>/*.log`: the full output of each checks run.
- `<factory>/.runtime/traces/`: everything each session did.
- `git -C <factory> log --oneline`: every state change is a commit (who started, integrated, sent back).
- `dark-factory spec history <spec>` (or `admin_spec_history`): the whole story of one spec.
- The agent's chat in the UI, or `dark-factory chat <agent>`, shows what it answered.

When proposing a fix, say what you will do and confirm before any action that changes the factory.
