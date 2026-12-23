---
name: dark-factory-configurar
description: Instala, cria, configura, sobe e para fábricas dark_factory. Cuida do gate de testes, do teto de gasto, dos comandos negados (sandbox), do paralelismo, dos catálogos de agentes, dos MCPs e das skills disponíveis, da conexão do Claude Code ou do Cursor e do doctor. Use quando o usuário quiser começar a usar o dark_factory, criar uma fábrica para um repositório ou mudar a configuração dela.
---

# Configurar o dark_factory

## Instalar e conectar (uma vez por máquina)

```bash
uv tool install git+https://github.com/FERRARINI1234/dark_factory.git   # ou, num clone: uv tool install .
dark-factory init
dark-factory doctor          # confere git, claude, agent (Cursor), gh e az
dark-factory conectar claude # ou: dark-factory conectar cursor
```

O `conectar` faz duas coisas:
- instala estas skills e os commands `/df-*`;
- registra o MCP `dark-factory-admin`, que aponta para `http://127.0.0.1:7800/admin/<token>`.

Para uma fábrica servida em outra porta, use `--porta`. Depois de conectar, reinicie o Claude Code ou o
Cursor.

## Criar uma fábrica

```bash
dark-factory factory new ~/fabricas/alfa --nome Alfa --repo <url-ou-caminho> \
  --catalogo claude:~/.claude/agents --gate "uv run pytest -q" --teto 20
dark-factory serve -f alfa      # deixa rodando; a UI fica em http://127.0.0.1:7800
dark-factory stop -f alfa       # para o serve e encerra as sessões
```

Pelo MCP: `admin_criar_fabrica(pasta, nome, repo_alvo, branch_base)`. O `serve` ainda é pelo terminal.

Sempre recomende um `--gate` com a suíte de testes do alvo: é o que impede código quebrado de entrar.

## Mudar a configuração

A configuração fica no frontmatter do `FACTORY.md`, na raiz da fábrica:

| Campo | O que faz |
|---|---|
| `gates.comando`, `timeout_s`, `integracao`, `merge` | Comando que precisa passar antes de cada commit de tarefa e antes do PR e do merge |
| `teto_gasto_usd` | Pausa a fábrica ao atingir; `null` = sem teto |
| `paralelismo_max` | Sessões trabalhando ao mesmo tempo |
| `sandbox.negar` | Comandos de shell que nenhuma persona pode rodar |
| `timeout_turno_s`, `retries_provedor` | Watchdog de turno e espera antes de retomar quando o provedor cai |
| `mcps_disponiveis`, `skills_disponiveis` | O que os chefes podem designar às personas |
| `catalogos_agentes` | Pastas de agentes-base |
| `host` | `auto`, `github`, `azure_devops` ou `local`, para onde vão os PRs |

**Gate e sandbox são lidos da versão commitada.** Depois de editar o `FACTORY.md`, commite no git da
fábrica (`git -C <pasta-da-fabrica> commit -m "config: ..." FACTORY.md`) e reinicie o `serve`
(`dark-factory stop` e depois `serve`). O `doctor` avisa quando há mudança não commitada e quando falta o
gate.

## O que se perde ao desligar

Nada. Specs, tarefas, personas, memórias, ADRs e notas são `.md` commitados no git da fábrica, e o código
fica nos worktrees e no repositório alvo. Turnos interrompidos são retomados no próximo `serve`, com a lista
de pendências de cada persona. Só não sobrevive uma resposta do provedor que estava no meio do caminho.
