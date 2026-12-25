---
description: "Submit a request to the Supervisor of a dark_factory factory"
argument-hint: "<what you need>"
---

Use the `dark-factory-operate` skill.

1. **Which factory.** Run `dark-factory request` without `-f`: it picks the factory named in the request, the one for the current folder (the target repository or the factory folder), or the only one registered. If it lists options and asks for `-f`, ask the user which one in the chat and run it again with `-f <name>`.
2. **New project.** If the request is for something that does not exist yet, or no factory fits, propose:
   1. a name and where to create it: a local repository, or GitHub or Azure DevOps if the user wants;
   2. the team template (`feature` for something new);
   3. show the summary and ask for the go-ahead;
   4. once approved: `dark-factory request "<request>" --new-project <name> [--host github|azure] [--azure org/project] [--team feature]`, then start the factory in the background with `dark-factory serve -f <folder>`.
3. **Issue.** A reference in the request (`#12`, a GitHub issue URL or an Azure DevOps work item URL) is read by the command itself: the issue text goes into the request and the spec's PR closes it.

Before submitting, turn what the user asked for into a request with a short title, the goal, the context (files and modules, if known), the definition of done (with the tests that prove it) and what is out of scope. If the definition of done is missing, ask. Show the request to the user and, once approved, submit it: `dark-factory request "<title>" --text "<request>"` (with the MCP and a single factory, `submit_request` works too, with `issue` if there is one). At the end, say that the Supervisor will create the spec and how to follow it (`/df-status` or the UI).

The request is `$ARGUMENTS`.
