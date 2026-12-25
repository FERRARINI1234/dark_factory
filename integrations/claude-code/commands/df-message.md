---
description: "Send your own message to an agent of a dark_factory factory"
argument-hint: "<agent> <message>"
---

Use the `dark-factory-operate` skill.

In `$ARGUMENTS`, the first word is the agent (name or UUID) and the rest is the message. Deliver it with `admin_message_agent`.

Set `urgent=true` only if the user says it is urgent: it interrupts the current turn. If the message is really new work, suggest `/df-request` instead.
