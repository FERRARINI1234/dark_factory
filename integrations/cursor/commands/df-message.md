# Send your own message to an agent of a Dark Factory factory

Use the `dark-factory-operate` skill.

In the text the user typed after the command, the first word is the agent (name or UUID) and the rest is the message. Deliver it with `admin_message_agent`.

Set `urgent=true` only if the user says it is urgent: it interrupts the current turn. If the message is really new work, suggest `/df-request` instead.
