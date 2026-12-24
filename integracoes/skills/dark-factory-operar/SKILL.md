---
name: dark-factory-operar
description: Acompanha e conduz uma fábrica dark_factory em execução. Mostra o panorama, registra demandas, fala com personas, pausa e retoma, e mostra as tarefas de uma spec. Use quando o usuário perguntar como está a fábrica, pedir trabalho novo para ela, quiser falar com uma persona ou pausar e retomar.
---

# Operar uma fábrica dark_factory

O dark_factory é uma fábrica local de personas de IA em hierarquia. Uma demanda chega ao Supervisor, que a
transforma numa spec com tarefas e delega aos subordinados. Cada tarefa vira um commit, e a spec vira um PR
revisado por um agente. Você **administra** a fábrica: não faz o trabalho das personas.

## Como agir

Prefira as ferramentas do MCP `dark-factory-admin`. No Claude Code elas aparecem como
`mcp__dark-factory-admin__<ferramenta>`; no Cursor, pelo nome da ferramenta. Se o MCP não estiver conectado,
ou a fábrica estiver fora do ar, use a CLI `dark-factory` no terminal. A tabela mostra as duas vias.

| Para | MCP `dark-factory-admin` | CLI |
|---|---|---|
| Ver o panorama (comece sempre por aqui) | `admin_status` (`todas_as_specs=true` inclui as mergeadas) | `dark-factory status [--todas]` |
| Ver o quadro de tarefas (o que está em andamento, bloqueado ou parado, em todas as specs) | `admin_quadro` (`so_andamento=true` só a coluna Em andamento) | `dark-factory quadro [--so-andamento]` |
| Ver as tarefas de uma spec | `admin_ver_spec(spec_id="SPEC-003")` | `dark-factory status --spec SPEC-003` |
| Ver tudo o que aconteceu numa spec, aberta ou entregue (números, etapas, tarefas, commits) | `admin_lineage_spec(spec_id="SPEC-003")` | `dark-factory spec lineage SPEC-003` |
| Ver quanto a fábrica entregou num período (specs, PRs, 1ª revisão, tempo, custo) | `admin_relatorio(periodo="30d")` | `dark-factory relatorio --periodo 30d [--csv]` |
| Pedir trabalho novo | `registrar_demanda(titulo, texto, prioridade, issue)` | `dark-factory demanda "pedido"` (escolhe a fábrica; `--novo-projeto` para algo do zero) |
| Falar com uma persona | `admin_falar_com_persona(persona, texto, urgente)` | `dark-factory chat <persona>` (interativo) |
| Pausar / retomar a fábrica | `admin_pausar` / `admin_retomar` | botões na UI |
| Destravar uma persona | `admin_retomar_persona(persona)` | `dark-factory persona retomar <persona>` |
| Perguntar ao cérebro do projeto (regras, decisões, módulos) | `admin_cerebro_contexto(tema)`, `admin_cerebro_buscar`, `admin_cerebro_ler(no)` | `dark-factory cerebro buscar "..."` / `cerebro ver <nó>` |
| Registrar ou corrigir uma regra de negócio | `admin_cerebro_registrar(tipo, titulo, descricao, ...)` | edite a nota em `cerebro/` |
| Ver o que falta curar no cérebro | `admin_cerebro_lacunas` | `dark-factory cerebro lint` |

A UI fica em `http://127.0.0.1:7800`, ou na porta usada no `serve`. Ofereça o link quando o usuário quiser
ver a árvore da equipe ao vivo ou o kanban.

## Boas práticas

- **Para qual fábrica.** Sem `-f`, `dark-factory demanda` escolhe a fábrica citada no pedido, a da pasta atual
  ou a única registrada; na dúvida, lista as opções: pergunte ao usuário e repita com `-f`. Para algo que ainda
  não existe, proponha nome, lugar (local, GitHub ou Azure DevOps) e modelo de equipe, peça o ok e use
  `--novo-projeto <nome>`. Uma issue citada (`#12` ou URL) entra na demanda e o PR a fecha.
- **Trabalho novo é demanda, não mensagem.** Use `registrar_demanda`: ela chega ao Supervisor, vira spec e
  entra no fluxo de revisão. Use `admin_falar_com_persona` para orientar, corrigir o rumo ou responder a
  uma pergunta da persona.
- **Escreva a demanda com o que o Supervisor precisa:**
  - o objetivo;
  - o contexto (arquivos e módulos envolvidos);
  - o critério de pronto (o que precisa existir e quais testes provam);
  - o que está fora do escopo.
  Uma demanda vaga vira uma spec vaga.
- `urgente=true` interrompe o turno em andamento. Use só para corrigir algo que está indo para o lado errado.
- Não edite à mão os arquivos da fábrica (`specs/`, `personas/`, `.runtime/`) nem o repositório alvo
  enquanto ela roda: o orquestrador é o único que escreve neles. Peça pelas ferramentas.
- Antes de pausar, confirme com o usuário: pausar segura todas as personas.
- Quando o usuário explicar uma regra de negócio ou uma decisão, registre no cérebro
  (`admin_cerebro_registrar`, fonte `dono`): é assim que toda a equipe passa a saber.
- Ao relatar o panorama, destaque, nesta ordem:
  1. personas travadas;
  2. tarefas bloqueadas;
  3. PRs esperando;
  4. gasto perto do teto.

Para problemas (persona travada, gate falhando, conflito), use a skill `dark-factory-diagnosticar`.
