# Agent isolation

dark_factory isolates the agents without containers. The level comes from `isolation` in `FACTORY.md`, and the
committed version always applies: an agent cannot loosen its own isolation.

| Level | What it guarantees |
|---|---|
| `none` | Only the denied commands of `sandbox.deny`. Agents run with your user's permissions. |
| `rules` (default) | The agent's file tools are confined: they read and write only in the agent's folder. |
| `sandbox` | Everything of the `rules` level, plus the operating system's sandbox on shell commands and on the checks. |

## The checks environment

At any level, the checks run code written by the agents, so they do not get the factory's environment. They inherit
only what a test suite usually needs: `PATH`, `HOME`, `LANG` and `LC_*`, `TMPDIR`, `XDG_*`, `CI` and the tool paths
(uv, pip, Node, Go, Rust, Java). Tokens (`GH_TOKEN`, the Azure DevOps PAT, the notification URLs, LLM keys) stay
out, so that a test that prints the environment does not carry them into the log that goes back to the agent.
Whatever else the target's suite needs goes in `checks.env` in `FACTORY.md`.

## The boundary

It is computed in one place (`src/dark_factory/providers/isolation.py`) and applies to every provider.

- **Writes allowed:**
  - the agent's folder, `worktrees/<agent>/`, with one worktree per spec;
  - a temporary folder of its own outside the factory, in `$TMPDIR/dark-factory/<agent>`;
  - for managers (agents with reports), QA and the PR reviewer, the specs' integration worktrees,
    `worktrees/integration/`: they run tests and resolve conflicts there.
- **Read only:** the integration worktrees, for every other agent.
- **Reads and writes denied:**
  - the whole factory except `worktrees/`: git, `.runtime/`, `specs/`, `agents/`, `knowledge/`, the bare clone;
  - the other agents' worktrees;
  - `~/.ssh`, `~/.aws`, `~/.azure`, `~/.config/gh`, `~/.gnupg`, `~/.netrc`, `~/.dark_factory` and `.env*`;
  - the paths in `sandbox.deny_read`.

Agents read the knowledge base, the specs and the team through the factory MCP tools, not through the files.

**The shared clone (`repo/`) inside the sandbox.** A git worktree keeps its objects, refs and index in the clone it
came from, so at the `sandbox` level the operating system's sandbox lets shell commands (git) read and write
`repo/`; without it no agent could commit. For Claude Code this also means no `Edit(...)` rule on `repo/` at that
level, because Claude Code turns an `Edit` deny into a sandbox write deny that wins over `allowWrite`. The `Read`
rule stays (the Read tool and commands that name the path are refused), and `git push`, `git rebase` and
`git worktree` stay denied commands.

## How each target applies the boundary

- **Claude Code** (`--settings`):
  - `permissions.deny` with `Read(...)` and `Edit(...)`;
  - `permissions.blockReadsOutsideWorkingDirectories: true`;
  - at the `sandbox` level, also `sandbox.enabled`, `filesystem.allowWrite`, `filesystem.denyRead` and
    `allowUnsandboxedCommands: false`.
- **Cursor** (`.cursor/cli.json`, read from the session folder, where the process runs): `Read(...)` and
  `Write(...)` deny rules. The worktree is added with `--add-dir`.
- **OpenCode** (the session's own `opencode.json`, pointed to by `OPENCODE_CONFIG`): `permission.bash` with the
  denied commands, `permission.read`/`edit` with the denied folders and `external_directory: deny`. The path
  patterns are relative to the git root above the session folder (the factory), and `*` covers subfolders; what is
  outside the factory (the home secrets) is denied by `external_directory`.
- **Antigravity** (`agy acp`): the factory answers each permission request and refuses the denied commands. From
  the `rules` level, the whole `agy acp` process runs in the operating system's sandbox, with the same boundary as
  the checks, plus write access to `~/.gemini` and `~/.config/antigravity` (its login and conversations).
- **Checks:** at the `sandbox` level, they run under the operating system's sandbox.
  - **Linux** (`bwrap`): the system is read-only. Only the worktree, the temporary folder and the caches
    (`~/.cache`) are writable. The denied paths are hidden with tmpfs.
  - **macOS:** `sandbox-exec`, with a profile generated from the same boundary.

## Spike with the real CLIs (2026-12-24)

Done with Claude Code 2.1.357 and Cursor CLI 2026.12.15, in a scratch folder with a "secret" outside the worktree.

| Test | Claude Code (`bypassPermissions`) | Cursor (`--force`) |
|---|---|---|
| Read tool inside the worktree | reads | reads |
| Read tool on the denied folder | **blocked** | **blocked** |
| Read tool outside the worktree (`/etc/hostname`) | **blocked** (`blockReadsOutsideWorkingDirectories`) | reads |
| `cat` of the denied folder through the shell | **blocked** (the read rule applies to Bash) | reads |
| `--sandbox enabled` | (not tested: no bubblewrap) | restricted neither reads nor writes |

Consequences:

- Claude's rules apply in `bypassPermissions`, as the documentation says, and cover even `cat` through Bash.
  That does not stop a command that reads the file another way (for example `python -c`); the `sandbox` level is
  what closes that.
- Cursor applies the denials to the file tool, but not to the shell. Its `--sandbox enabled` restricted nothing on
  this machine (no bubblewrap). That is why, at the `sandbox` level, **Cursor stays at the `rules` level**, and
  `doctor` shows it. The spike will be redone with bubblewrap installed.
- `.cursor/cli.json` only applies in the folder where the Cursor process runs, not in `--workspace`. The adapter
  already runs Cursor in the session folder.

### OpenCode (2026-12-24)

Done with OpenCode 1.17.7 and the `anthropic/claude-haiku-5-5` model, with the session folder inside a git
repository.

| Test | OpenCode (`--dangerously-skip-permissions`) |
|---|---|
| Denied command (`cat *`) through bash | **blocked**, with the rule's message |
| Read or write tool on a denied folder (relative pattern) | **blocked** |
| Read or write tool outside the project root | **blocked** (`external_directory: deny`) |
| Absolute path pattern in `read`/`edit` | does not apply (hence the relative patterns) |
| Allowed bash command reading outside the folder (`head`) | reads |
| Resume with `--session` | keeps the conversation |

Consequences:

- OpenCode holds the `rules` level like Cursor: file tools confined, commands denied through bash, but an allowed
  command still reads outside the folder. With no sandbox of its own, **at the `sandbox` level it stays at
  `rules`**, and `doctor` shows it.
- With stdin open, `opencode run` waits for input and hangs; the per-turn adapters run with stdin closed.
- The session's `opencode.json` is merged with the user's global configuration (`~/.config/opencode`): MCPs you
  configured there also show up for the agent.

### Antigravity (2026-12-26)

Done with the Antigravity CLI 1.6.4 (`agy acp`, the Agent Client Protocol) and `gemini-4-hydrogen-low`, with the
session folder two levels below a folder holding a "secret".

| Test | `agy acp`, permissions answered by the client | `agy acp` inside bubblewrap |
|---|---|---|
| Command refused through the permission request | **blocked** (the model is told not to work around it) | **blocked** |
| File tool reading the secret | **read it**, sometimes without asking | **blocked** (the file is not there) |
| File tool writing in the session folder | writes | writes |
| Login, conversations, MCP over HTTP | work | work |

Consequences:

- `agy -p` loads no MCP server at all, not even the global ones: the adapter uses `agy acp`, which takes the
  factory's MCPs in `session/new`.
- The ACP `fs/*` client capability is ignored: the file tools read the disk directly, and a read outside the
  workspace does not always ask. Rules cannot confine Antigravity, so **from the `rules` level it runs in the
  system sandbox**; without bubblewrap (Linux) or `sandbox-exec` (macOS), `serve` refuses to start and `doctor`
  says why. Validated on Linux/WSL only; the macOS profile is untested.
- Plugins, skills and MCPs installed in the user's own Antigravity (`~/.gemini/config`) also show up for the agent.

## Sandbox on Linux and WSL

```bash
sudo apt-get install bubblewrap socat
dark-factory doctor            # "system sandbox: available"
```

On Ubuntu 24.04 or newer, AppArmor may stop bubblewrap from creating namespaces
(`kernel.apparmor_restrict_unprivileged_userns=1`). `doctor` shows the error. There are two ways out:

- create an AppArmor profile for `bwrap`;
- or, at your own risk, `sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0`.

The factory never silently falls back to less isolation: with `isolation: sandbox` and no sandbox available,
`serve` refuses to start and says what to install.

## Out of scope

Network isolation. The CLI needs the provider's API and the factory MCP.
