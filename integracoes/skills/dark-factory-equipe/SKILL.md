---
name: dark-factory-equipe
description: Monta e ajusta a equipe de uma fábrica dark_factory. Contrata, edita e desativa personas, define chefe, provedor (Claude Code ou Cursor), modelo, skills, MCPs e janela de contexto, e edita, duplica ou associa agentes-base. Use quando o usuário quiser criar ou mudar personas, reorganizar a hierarquia ou trocar modelos para gastar menos.
---

# Equipe da fábrica: personas e agentes-base

Uma **persona** é um agente-base com identidade:
`agente-base (.md) + nome + função + provedor/modelo + chefe + skills + MCPs + janela de contexto + memória`.

O **agente-base** é um `.md` com as instruções do papel. Ele pode vir:
- de `agentes/` da fábrica;
- de um catálogo (por exemplo `~/.claude/agents`);
- de um caminho direto.

Um mesmo agente-base pode servir a várias personas.

## Ferramentas

| Para | MCP `dark-factory-admin` | CLI |
|---|---|---|
| Listar personas | `admin_listar_personas` | `dark-factory persona list` |
| Contratar | `admin_criar_persona(nome, funcao, provedor, modelo, agente_base, chefe, skills, mcps, janela_contexto_max, pode_criar_personas, quem_sou)` | `dark-factory persona new <nome> --funcao ... --agente ... --chefe ... --provedor ... --modelo ...` |
| Editar (só os campos informados) | `admin_editar_persona(persona, ...)` | `dark-factory persona edit <nome> --modelo ...` |
| Desativar (a memória fica) | `admin_desativar_persona(persona)` | `dark-factory persona disable <nome>` |
| Listar / ver agentes-base | `admin_listar_agentes` / `admin_ver_agente` | `dark-factory agente list` / `agente show` |
| Editar um agente-base | `admin_editar_agente(agente, texto)` | `dark-factory agente edit <nome>` |
| Trocar o agente de uma persona | `admin_associar_agente(persona, agente, duplicar)` | `persona edit --agente` |

A UI também cria e edita personas, na aba **Equipe**.

## Como decidir

- **Hierarquia:** todo mundo tem um chefe, menos o Supervisor. Só o chefe delega, integra e devolve
  tarefas. Mantenha a árvore rasa: Supervisor, depois líderes (se houver), depois executores.
- **Provedor e modelo:**
  - `claude`, com os modelos do Claude Code. Em geral: Opus ou Sonnet para Supervisor e revisor, Haiku
    para executores de tarefas simples.
  - `cursor`, com os modelos do Cursor CLI (ex.: `composer-2.5`). O gasto em dólar do Cursor não é medido
    pela fábrica.
  - Para economizar, troque primeiro o modelo dos executores, depois o do revisor.
- **Contratar sozinha:** `pode_criar_personas=true` deixa a persona contratar subordinados (até o limite
  dela). Dê isso só a quem lidera.
- **Skills e MCPs:** use nomes que existam em `skills_disponiveis` e `mcps_disponiveis` do `FACTORY.md`.
  Um MCP novo vale a partir da próxima sessão da persona.
- **Janela de contexto:** ao atingir o limite configurado (`compactacao_pct`), a persona faz um handoff e
  renova a sessão. Janelas menores custam menos por turno.
- **Agente compartilhado:** editar um agente-base usado por várias personas muda todas elas. Para mudar só
  uma, use `admin_associar_agente(..., duplicar=true)`, que cria uma cópia só dela.
- Confirme com o usuário antes de desativar uma persona com tarefa em `doing`; veja isso em `admin_status`.
