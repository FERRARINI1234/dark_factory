# Spike de provedores (fatia F0)

Data: 2026-12-23. Ambiente: WSL Ubuntu, `claude` 2.1.357.

## Claude Code — validado

| Premissa | Resultado | Evidência |
|---|---|---|
| A-001 stream-json com tokens e custo | OK | `system/init` traz `session_id`, `model`, `mcp_servers`; cada `assistant` traz `message.usage` (`input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`); `result` traz `total_cost_usd`, `usage`, `session_id` |
| A-001 intervenção sem reiniciar | OK | `--input-format stream-json`: segunda mensagem `user` no stdin abre novo turno no mesmo processo (`claude_multiturn.py`) |
| A-001 retomada | OK | `--session-id <uuid>` fixa o id; `--resume <uuid>` em outro processo lembra o contexto |
| A-004 modelo por invocação | OK | `--model claude-haiku-5-5` |
| A-003 MCP por sessão | Coberto na F5 | `--mcp-config` + `--strict-mcp-config` presentes no `--help`; teste real com o servidor da fábrica |

Contexto atual da sessão = `input_tokens + cache_creation_input_tokens + cache_read_input_tokens` do último `assistant`.

Fixtures: `tests/fixtures/streams/claude_simple.jsonl`, `tests/fixtures/streams/claude_multiturn.jsonl`.

## Cursor CLI (`agent`) — pendente

O CLI não está instalado no WSL. Para concluir:

```bash
curl https://cursor.com/install -fsS | bash
agent login
```

Validar: campos do `stream-json` (id do chat, tokens/custo no `result`), `--resume <chatId>`, `--model`, leitura de `.cursor/mcp.json` no `--workspace` em modo `-p`. Até lá o `CursorAdapter` é escrito contra a interface documentada e marcado como experimental.

## A-003 — MCP HTTP da fábrica com o Claude real (validado em 2026-12-23, na F5)

- Servidor `MCPServer` (SDK `mcp` 2.4.1; o antigo `FastMCP` virou `MCPServer`) servido por uvicorn em
  `127.0.0.1`, com o token da sessão na URL `/mcp/<token>`. Um wrapper ASGI reescreve o caminho para `/mcp`
  e passa o token num cabeçalho controlado pelo servidor; a ferramenta resolve a persona por ele.
- `claude -p --mcp-config mcp.json --strict-mcp-config` com `{"type": "http", "url": ".../mcp/<token>"}`:
  o haiku chamou `ver_minha_equipe` e respondeu com os subordinados corretos. Custo: US$ 0,0034.
- Recusas de regra de negócio herdam de `ToolError`, para o motivo chegar ao LLM (qualquer outra exceção
  chega só como "Error executing tool").
- Dica: rodar `claude -p` sem stdin gera um aviso de 3 s; o adaptador usa stdin em stream-json e não é afetado.

## F11 — Smoke real com o Claude (2026-12-23)

Fábrica real (`dark-factory factory new` + `serve`), repositório alvo local, Supervisor em Sonnet 5.6 e
Revisor em Haiku 5.5, teto de US$ 3. Demanda pela CLI: "função soma(a, b) com teste".

- O Supervisor criou a SPEC-001, contratou um Desenvolvedor (Haiku) e delegou a T-01.
- O Desenvolvedor implementou no próprio worktree, commitou e reportou. O Supervisor integrou: 1 commit
  `T-01: Implementar soma(a, b) com teste` na branch da spec.
- A spec concluiu, o PR local foi aberto e o Revisor rodou os testes e aprovou com uma revisão objetiva.
  O merge entrou na `main` do alvo e os worktrees e branches foram limpos.
- Tempo total: 35 s. Custo: US$ 0,16. Testes do alvo: 2 passed.
- Achado e corrigido: a descrição do FACTORY.md duplicava o título a cada vez que a fábrica era salva.

Cursor: não validado; o CLI `agent` não está instalado neste WSL. O adaptador segue experimental.
