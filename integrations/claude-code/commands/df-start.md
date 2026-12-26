---
description: "Create your first Dark Factory factory by chatting, without opening a terminal"
argument-hint: "[repository]"
---

Use the `dark-factory-setup` skill, section "First factory from the chat".

1. Run `dark-factory quickstart --detect --json` (with `--repo <path>` if the user already said which repository; without it, the current folder is used). Do not create anything yet.
2. Talk to the user in the chat, **one question at a time**, always offering the detected default as the recommendation:
   1. the target repository;
   2. the factory name and where to create it;
   3. the team template (show the description of each template in the output);
   4. the test command (the first detected checks command is the recommended one; empty means no checks);
   5. the budget in USD;
   6. the isolation level (`rules` is the default; `sandbox` only if the output says the sandbox is available);
   7. whether to submit a sample request.
3. Show the summary and ask for an explicit go-ahead.
4. Once approved, run the non-interactive mode with every answer, for example:
   `dark-factory quickstart --repo <target> --name <name> --folder <folder> --team feature --checks "<command>" --budget 20 --isolation rules --connect none --sample-request`
   Use `--connect none`: this tool is already connected, or the user would not be talking to you through it.
5. Start the factory in the background with `dark-factory serve -f <folder>` and confirm with `/df-status`.

If something fails, show the command's message and suggest the `dark-factory-diagnose` skill.

If `$ARGUMENTS` names a repository, use it as the answer to the first question.
