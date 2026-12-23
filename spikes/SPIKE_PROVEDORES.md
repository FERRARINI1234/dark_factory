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

## F11 — Smoke real com o Cursor (2026-12-23)

Cursor CLI 2026.12.15 (`agent`), modelo `composer-2.5`. A persona Caio (provedor cursor) ficou abaixo do
Supervisor (Claude Sonnet). Demanda: "triplo(x) com teste". Caio usou o MCP da fábrica (iniciar_tarefa,
reportar_conclusao), implementou no worktree e foi integrado como `T-01`. O PR foi aprovado pelo Revisor e
o merge entrou na `main` do alvo em cerca de 1 min 30 s.

Formato real do stream-json, confirmado:
- `system/init` traz `session_id`. Para retomar: `--resume <session_id>`, e a memória da conversa é mantida.
- `thinking/delta`, `assistant` (message.content[].text) e `tool_call` com `started`/`completed`.
  O nome vem da chave do payload (`shellToolCall`, `readToolCall`, `editToolCall`, `getMcpToolsToolCall`...).
  As chamadas às ferramentas MCP não aparecem como `tool_call` no stream.
- O `result` traz `usage` com inputTokens, outputTokens, cacheReadTokens, cacheWriteTokens e reasoningTokens.
  inputTokens não inclui o cache. Não há custo em dólar.

Achados e correções:
1. O `usage` SOMA todas as chamadas ao modelo do turno (cada passo de ferramenta reenvia o contexto). No
   primeiro teste, isso marcou mais de 300 mil tokens de "contexto" e disparou renovações em laço. Correção:
   o adaptador do Cursor não informa contexto, e o Cursor administra a própria janela. Trava geral: o
   primeiro turno de uma sessão recém-renovada nunca pede outro handoff.
2. Personas Cursor em paralelo trocariam tokens no `.cursor/mcp.json` compartilhado de `worktrees/`.
   Correção: o workspace do Cursor é a pasta da sessão em `.runtime/sessoes/<uuid>/`, com o próprio mcp.json,
   e `worktrees/` entra com `--add-dir`. Também passou a usar `--approve-mcps`, para o modo headless não
   travar pedindo aprovação.
3. O chat mostrava "started/completed" como nome de ferramenta. Agora mostra o nome real (shell, read, edit...).

## C7 — Smoke de confiabilidade, v0.2.0 (2026-12-23)

Alvo: um clone local do próprio dark_factory (host local), com gate `uv sync -q && uv run pytest -q -x`.
Equipe: Supervisor no Claude Sonnet, Revisor no Claude Haiku, Ana (Claude Haiku) e Caio (Cursor
`composer-2.5`). Demanda média: comando `dark-factory status`, dividida pelo Supervisor em 3 tarefas
(método em `session_state.py` com teste, comando na CLI com teste, linha no README).

Resultado: da demanda ao merge em cerca de 6 min, sem intervenção, por US$ 0,44 (Supervisor US$ 0,41;
Ana US$ 0,02; Revisor US$ 0,01; Cursor sem custo em dólar). Os 4 gates passaram (3 de integração e 1 de
merge, cerca de 17 s cada, com 85 a 89 testes). A `main` do alvo terminou com 89 testes, ruff e mypy verdes.

Achados:
1. O Caio (Cursor) commitou antes de chamar `iniciar_tarefa`, que recriou o worktree a partir da integração
   e descartou o commit. Ele reportou sem trabalho, o Supervisor devolveu a tarefa e o Caio refez. O fluxo
   convergiu, mas o descarte foi silencioso: vale recusar `iniciar_tarefa` quando o worktree tem trabalho
   não integrado.
2. O Cursor processa as mensagens que chegam durante um turno só no turno seguinte; a devolução chegou
   depois de o Caio já ter refeito a tarefa, e ele respondeu a mensagens já resolvidas. Ruído, sem efeito no
   resultado.
3. Servidores de smokes anteriores não terminaram com SIGTERM, e as sessões `claude -p` ficaram vivas. As
   sessões mantêm conexões abertas com o MCP, e o uvicorn esperava por elas antes de rodar o desligamento
   que as encerra. Corrigido com `timeout_graceful_shutdown=5`: com uma sessão viva, o `serve` sai em 6 s e
   não sobra processo `claude`.
4. Num smoke anterior, uma persona com permissões amplas subiu um `dark-factory serve` próprio. Reforça a
   limitação "sem sandbox" do README.

## v0.2.1 — Comandos negados e encerramento (2026-12-23)

- Regras de negação dos CLIs, validadas com os binários reais:
  - Claude Code: `--settings '{"permissions":{"deny":["Bash(touch:*)"]}}'` bloqueia o comando mesmo com
    `--permission-mode bypassPermissions`; o modelo recebe "Permission to use Bash ... has been denied".
  - Cursor CLI: `.cursor/cli.json` na pasta de trabalho com `{"permissions":{"deny":["Shell(git push)"]}}`
    bloqueia o comando mesmo com `--force`; padrões de várias palavras funcionam (`git status` passou,
    `git push` foi bloqueado).
- Smoke numa fábrica local: o Revisor (Haiku) recebeu o pedido de rodar `dark-factory serve` e `git push`;
  os dois foram negados e ele respondeu isso. Um segundo `serve` da mesma fábrica foi recusado, e o
  `dark-factory stop` derrubou o `serve` com uma sessão viva em 6 s, sem sobrar processo `claude`.
- Num `kill -9` do `serve` com a sessão do Claude ociosa, a sessão já sai sozinha (o stdin dela fecha). A
  limpeza de órfãs na subida cobre o caso em que o processo continua, como um turno em andamento ou um
  filho que ele abriu; isso é coberto por teste com processos reais.
