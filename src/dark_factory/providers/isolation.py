"""Agent isolation without containers: what each session and each checks run may read and write.

The boundary is computed in one place and translated for each target: Claude Code's `--settings`, Cursor's
`.cursor/cli.json`, OpenCode's permissions, and the operating system's native sandbox (bubblewrap on Linux,
Seatbelt on macOS) for the checks and for whole provider processes (Antigravity). See docs/ISOLATION.md.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

HOME_SECRETS = (".ssh", ".aws", ".azure", ".config/gh", ".gnupg", ".netrc", ".dark_factory")
"""Home paths that no agent reads, at any level above `none`."""
ENV_DEFAULT = "**/.env*"
CACHES_HOME = (".cache", "Library/Caches")
"""Sandboxed checks may write to tool caches (uv, pip, npm), besides the worktree."""
INSTALL_LINUX = "sudo apt-get install bubblewrap socat"


class IsolationLevel(StrEnum):
    NONE = "none"
    RULES = "rules"
    SANDBOX = "sandbox"


RULES_ONLY_PROVIDERS = ("cursor", "opencode")
"""CLIs without a sandbox of their own that restricts reads (spikes in docs/ISOLATION.md): at the `sandbox` level
they stay at `rules`."""
SANDBOX_ONLY_PROVIDERS = ("antigravity",)
"""CLIs whose file tools ignore rules (spike in docs/ISOLATION.md): at the `rules` level the whole process runs in
the system sandbox."""


def effective_level(level: IsolationLevel, provider: str) -> IsolationLevel:
    if level is IsolationLevel.SANDBOX and provider in RULES_ONLY_PROVIDERS:
        return IsolationLevel.RULES
    if level is IsolationLevel.RULES and provider in SANDBOX_ONLY_PROVIDERS:
        return IsolationLevel.SANDBOX
    return level


class IsolationUnavailable(RuntimeError):
    """The requested level needs something that is not installed: the factory does not start with less isolation."""


@dataclass(frozen=True, slots=True)
class Boundary:
    """What a session may touch: writes to `work` and `temp`; neither reads nor writes `denied`. `git` is the
    factory's shared clone: the rules keep the Read/Edit tools out of it, but inside the system sandbox git must read
    and write it, because a worktree keeps its objects, refs and index there."""

    level: IsolationLevel
    work: Path
    temp: Path
    denied: tuple[Path, ...]
    git: Path | None = None
    integration: Path | None = None
    """The specs' integration worktrees: readable by every agent; writable only with `integration_writable`
    (managers, QA and the PR reviewer, who run tests and resolve conflicts there)."""
    integration_writable: bool = False

    @property
    def sandbox_writable(self) -> list[Path]:
        extra = [self.integration] if self.integration and self.integration_writable else []
        return [self.work, self.temp, *([self.git] if self.git else []), *extra]

    @property
    def read_only(self) -> list[Path]:
        return [self.integration] if self.integration and not self.integration_writable else []

    @property
    def sandbox_denied(self) -> list[Path]:
        return [p for p in self.denied if p != self.git]

    @property
    def active(self) -> bool:
        return self.level is not IsolationLevel.NONE

    def settings_claude(self, deny_commands: tuple[str, ...]) -> dict[str, Any]:
        """Claude Code `--settings`: the rules apply under `bypassPermissions` and the sandbox covers Bash."""
        deny = [rule for c in deny_commands for rule in (f"Bash({c})", f"Bash({c}:*)")]
        permissions: dict[str, Any] = {"deny": deny}
        settings: dict[str, Any] = {"permissions": permissions}
        if not self.active:
            return settings
        for p in self.denied:
            deny += [f"Read(/{p}/**)", f"Read(/{p})"]
            if not (self.level is IsolationLevel.SANDBOX and p == self.git):
                # In Claude Code an Edit deny also becomes a sandbox write deny, stronger than allowWrite: it would
                # stop git from committing in the worktree. Read still keeps the file tools and named paths out.
                deny += [f"Edit(/{p}/**)", f"Edit(/{p})"]
        for p in self.read_only:
            deny += [f"Edit(/{p}/**)", f"Edit(/{p})"]
        deny += [f"Read({ENV_DEFAULT})", f"Edit({ENV_DEFAULT})"]
        permissions["blockReadsOutsideWorkingDirectories"] = True
        if self.integration:
            permissions["additionalDirectories"] = [str(self.integration)]
        if self.level is IsolationLevel.SANDBOX:
            settings["sandbox"] = {
                "enabled": True,
                "allowUnsandboxedCommands": False,
                "filesystem": {
                    "allowWrite": [str(p) for p in self.sandbox_writable],
                    "denyRead": [str(p) for p in self.sandbox_denied],
                },
            }
        return settings

    def opencode_permissions(self, deny_commands: tuple[str, ...], project_root: Path) -> dict[str, Any]:
        """OpenCode `permission` (spike 1.17.7, docs/ISOLATION.md). Read and edit patterns are relative to the
        project root, which for OpenCode is the git root above the session folder (the factory); anything outside it
        is denied by `external_directory`. `*` covers subfolders."""
        bash: dict[str, str] = {"*": "allow"}
        for c in deny_commands:
            bash[c] = bash[f"{c} *"] = "deny"
        permissions: dict[str, Any] = {"bash": bash}
        if not self.active:
            return permissions
        paths: dict[str, str] = {"*": "allow", ".env*": "deny", "*/.env*": "deny"}
        for p in self.denied:
            if p.is_relative_to(project_root):
                relative = p.relative_to(project_root).as_posix()
                paths[relative] = paths[f"{relative}/*"] = "deny"
        edit = dict(paths)
        for p in self.read_only:
            if p.is_relative_to(project_root):
                relative = p.relative_to(project_root).as_posix()
                edit[relative] = edit[f"{relative}/*"] = "deny"
        permissions.update(read=paths, edit=edit, external_directory="deny")
        return permissions

    def cursor_rules(self, deny_commands: tuple[str, ...]) -> dict[str, Any]:
        """`.cursor/cli.json`, read from the folder where the Cursor process runs (the session folder)."""
        deny = [f"Shell({c})" for c in deny_commands]
        if self.active:
            for p in self.denied:
                deny += [f"Read({p}/**)", f"Write({p}/**)"]
            deny += [f"Write({p}/**)" for p in self.read_only]
            deny += [f"Read({ENV_DEFAULT})", f"Write({ENV_DEFAULT})"]
        return {"permissions": {"allow": [], "deny": deny}}


def boundary(
    level: IsolationLevel,
    factory_root: Path,
    work: Path,
    temp: Path,
    extras: tuple[str, ...] = (),
    home: Path | None = None,
    integration_writable: bool = False,
) -> Boundary:
    """Denies the whole factory (git, runtime, specs, agents, bare clone) except the agent's work folder and the
    specs' integration worktrees (read only unless `integration_writable`), plus the other agents' worktrees, the
    home secrets and the factory's extra list."""
    home = home or Path.home()
    denied: list[Path] = []
    if level is IsolationLevel.NONE:
        return Boundary(level, work, temp, ())
    denied += [p for p in sorted(factory_root.iterdir()) if p.name != "worktrees"] if factory_root.exists() else []
    worktrees = factory_root / "worktrees"
    integration = worktrees / "integration"
    if factory_root.exists():
        # Claude Code drops an additional directory that does not exist when the session starts, and the first
        # spec's integration worktree only appears later: without the folder, no conflict could ever be read.
        integration.mkdir(parents=True, exist_ok=True)
    mine = work.resolve()
    if worktrees.exists():
        denied += [p for p in sorted(worktrees.iterdir()) if not mine.is_relative_to(p.resolve()) and p != integration]
    denied += [home / s for s in HOME_SECRETS]
    denied += [Path(e).expanduser() for e in extras]
    inside = mine.is_relative_to(integration.resolve()) if integration.exists() else False
    return Boundary(
        level, work, temp, tuple(denied), factory_root / "repo", None if inside else integration, integration_writable
    )


def temp_of(key: str) -> Path:
    """The own temp folder of a session or checks run, outside the factory (whose root is denied)."""
    folder = Path(tempfile.gettempdir()) / "dark-factory" / key
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def checks_command(f: Boundary, command: str) -> list[str]:
    """The checks command, wrapped in the system sandbox when the level is `sandbox`."""
    if f.level is not IsolationLevel.SANDBOX:
        return ["sh", "-c", command]
    return sandboxed(f, ["sh", "-c", command])


def sandboxed(f: Boundary, command: list[str], writable_home: tuple[str, ...] = ()) -> list[str]:
    """`command` inside the system sandbox, which may also write `writable_home` (folders under the home that the
    program keeps its own state in, such as a CLI's login and conversations)."""
    if sys.platform == "darwin":
        return ["sandbox-exec", "-p", seatbelt_profile(f, writable_home=writable_home), *command]
    return [*bwrap_arguments(f, writable_home=writable_home), *command]


def bwrap_arguments(f: Boundary, home: Path | None = None, writable_home: tuple[str, ...] = ()) -> list[str]:
    """Whole system read-only; writes to the worktree, the temp folder and the caches; denied paths hidden."""
    home = home or Path.home()
    args = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--die-with-parent", "--unshare-pid"]
    writable = [*f.sandbox_writable, *(home / c for c in (*CACHES_HOME, *writable_home))]
    for p in writable:
        if p.exists():
            args += ["--bind", str(p), str(p)]
    for p in f.sandbox_denied:
        if p.is_dir():
            args += ["--tmpfs", str(p)]
        elif p.exists():
            args += ["--ro-bind", "/dev/null", str(p)]
    return [*args, "--chdir", str(f.work), "--"]


def seatbelt_profile(f: Boundary, home: Path | None = None, writable_home: tuple[str, ...] = ()) -> str:
    """macOS `sandbox-exec` profile, with the same boundary as bubblewrap."""
    home = home or Path.home()
    caches = (home / c for c in (*CACHES_HOME, *writable_home))
    writable = [*f.sandbox_writable, *caches, Path("/private/tmp"), Path("/dev")]
    lines = ["(version 1)", "(allow default)", '(deny file-write* (subpath "/"))']
    lines += [f'(allow file-write* (subpath "{p.resolve() if p.exists() else p}"))' for p in writable]
    lines += [f'(deny file-read* file-write* (subpath "{p}"))' for p in f.sandbox_denied]
    return "\n".join(lines)


def check_sandbox_available() -> str | None:
    """None if the system sandbox works here; otherwise, the reason and what to do."""
    if sys.platform == "darwin":
        return None if shutil.which("sandbox-exec") else "macOS sandbox-exec was not found"
    if not shutil.which("bwrap"):
        return f"bubblewrap is not installed: {INSTALL_LINUX}"
    probe = subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "true"], capture_output=True, text=True, timeout=10
    )
    if probe.returncode != 0:
        return (
            f"bubblewrap cannot create the sandbox ({probe.stderr.strip() or probe.returncode}); on Ubuntu, "
            "AppArmor may block unprivileged namespaces: see docs/ISOLATION.md"
        )
    if not shutil.which("socat"):
        return f"socat is not installed (the Claude Code sandbox uses it): {INSTALL_LINUX}"
    return None


def require(level: IsolationLevel) -> None:
    """The factory never silently falls back to less isolation: without the sandbox, it refuses to start at the
    `sandbox` level."""
    if level is IsolationLevel.SANDBOX and (reason := check_sandbox_available()):
        raise IsolationUnavailable(f"'sandbox' isolation is unavailable: {reason}")
