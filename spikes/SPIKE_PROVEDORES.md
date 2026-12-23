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
