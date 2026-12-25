---
description: "Find out what is stuck or wrong in a dark_factory factory"
argument-hint: "[symptom, agent or spec]"
---

Use the `dark-factory-diagnose` skill.

Start with `admin_status` and, if `$ARGUMENTS` names a spec, with `admin_get_spec`. Follow the skill's symptom table and read the files it points to in `.runtime/` when needed.

Explain the likely cause and propose the fix. Confirm before changing anything.
