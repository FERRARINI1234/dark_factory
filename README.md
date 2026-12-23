# dark_factory

Fábrica local de agentes de IA organizados como uma equipe hierárquica de personas com memória.
Cada persona é uma sessão headless de Claude Code ou Cursor, trabalha no próprio worktree git e se
comunica pelo MCP da fábrica. Todo o estado fica em arquivos `.md` (git da fábrica) e `.jsonl`
(telemetria em `.runtime/`).

Design: `DESIGN_DARK_FACTORY.md` no repositório MentorsCopilot.
