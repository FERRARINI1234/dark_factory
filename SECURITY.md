# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Report them privately through GitHub:
go to the repository's **Security** tab and choose **Report a vulnerability**
(https://github.com/FERRARINI1234/dark_factory/security/advisories/new).

Include what you found, how to reproduce it and the impact you expect. You should get a first answer within a
week. Once a fix is released, the advisory is published with credit to you, unless you prefer otherwise.

## Scope

dark_factory runs agent CLIs on your machine with your credentials. Relevant reports include:

- a persona escaping its isolation level (reading or writing outside its worktree, or running a denied command);
- the API, the UI or the MCP servers being reachable from outside 127.0.0.1, or usable without the token;
- secrets written to files, logs or commits by the factory itself.

Problems in Claude Code, Cursor or other third-party tools should be reported to their maintainers.

## Supported versions

Only the latest release receives security fixes.
