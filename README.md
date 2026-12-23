# dark_factory

Fábrica local de agentes de IA organizados como uma equipe: um **Supervisor** recebe a demanda, escreve a
spec, quebra em tarefas, contrata e coordena personas (Claude Code ou Cursor). Cada persona trabalha no seu
**worktree**, e o **git é a fonte da verdade**:

- **1 tarefa = 1 commit.** O chefe revisa e integra com squash na branch da spec.
- **1 spec = 1 PR.** O PR é aberto quando todas as tarefas terminam e mergeado depois que o **revisor
  agente** aprova.

Tudo é arquivo `.md`, sem banco de dados: personas com UUID, memória e histórico; specs; tarefas em
`todo/doing/block/done`; ADRs; notas; knowledgebase.

## Requisitos

- Python 3.12 e [uv](https://docs.astral.sh/uv/)
- git e o [Claude Code](https://code.claude.com) autenticado (`claude`)
- Opcional: Cursor CLI (`agent`, já logado), `gh` (PRs no GitHub) e `az` com a extensão azure-devops
  (PRs no Azure DevOps). Sem host remoto, a fábrica usa um host local: o PR vira um registro e o merge é
  um fast-forward.

## Instalação

```bash
uv tool install .            # ou: uv sync && uv run dark-factory ...
dark-factory init
dark-factory doctor
```

`DARK_FACTORY_HOME` (padrão `~/.dark_factory`) guarda o registro de fábricas e o token do MCP de
administração, com permissão 0600.

## Primeiros passos

```bash
dark-factory factory new ~/fabricas/alfa --nome Alfa --repo git@github.com:acme/app.git \
  --catalogo claude:~/.claude/agents --teto 20
dark-factory serve --fabrica ~/fabricas/alfa        # http://127.0.0.1:7800
dark-factory demanda "Exportar trace em JSON" --texto "Endpoint /trace.json com os spans da execução"
```

A fábrica nasce com duas personas: o Supervisor (Opus) e o Revisor de PR (Sonnet), cada uma com seu
agente-base em `agentes/`. O Supervisor contrata o restante conforme a demanda, se tiver permissão, ou você
contrata pela UI, pela CLI ou pelo chat.

## Por onde entram as demandas

| Canal | Como |
|---|---|
| UI | botão **+ Nova demanda** |
| Terminal | `dark-factory demanda "título" --texto ...` ou `--arquivo pedido.md` |
| Arquivo | soltar um `.md` em `demandas/entrada/` da fábrica |
| Chat com o Supervisor | aba de chat da persona, ou `dark-factory chat Supervisor` |
| Seu Claude Code | ferramenta `registrar_demanda` do MCP de administração |

## Gerenciar personas e agentes por terminal ou chat

```bash
dark-factory persona list
dark-factory persona new Diego --funcao "Engenheiro de Dados" --agente python-developer \
  --chefe Supervisor --skill python --mcp context7 --modelo claude-haiku-5-5
dark-factory persona edit Diego --contexto 80000
dark-factory agente list | show <nome> | edit <nome>     # edit abre o .md no $EDITOR
dark-factory chat --admin                                # Claude Code com o MCP de administração
```

Para usar o MCP de administração em qualquer sessão do seu Claude Code:

```bash
dark-factory admin-token      # imprime o comando `claude mcp add --transport http dark-factory-admin ...`
```

## Como funciona

- **Orquestrador único** (FastAPI + uvicorn em 127.0.0.1): é o único escritor dos arquivos da fábrica.
  As personas agem só pelas ferramentas do MCP da fábrica (`/mcp/<token-da-sessão>`).
- **Sessões:** Claude Code headless em processo vivo (stream-json pelo stdin); Cursor com um processo
  por turno e `--resume`.
- **Contexto:** ao atingir o limite da fábrica (padrão 80% da janela da persona), a persona escreve um
  handoff e a sessão é renovada com ele.
- **Freios:** pausar e retomar pela UI, CLI ou MCP de administração; o teto de gasto pausa a fábrica
  sozinho.
- **Telemetria:** turnos, tokens e custo em `.runtime/traces/*.jsonl`. A UI mostra a árvore ao vivo, a
  tarefa atual, o contexto e o custo por persona.

Estrutura de uma fábrica:

```
FACTORY.md  personas/<uuid>-<nome>/{PERSONA,MEMORIA,TAREFAS}.md  agentes/  specs/<SPEC>/tarefas/{todo,doing,block,done}/
adr/  notes/  knowledgebase/  demandas/{entrada,aceitas}/
repo/ (clone bare do alvo)   worktrees/<spec>/<persona>/   .runtime/  ← fora do git da fábrica
```

## Desenvolvimento

```bash
uv sync
uv run pytest -q && uv run ruff check src tests && uv run mypy
```

Os testes E2E usam um `FakeAdapter` roteirizado: da demanda até o PR mergeado, sem gastar tokens.
