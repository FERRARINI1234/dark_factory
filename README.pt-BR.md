<div align="center">

# dark_factory

**Português** · [English](README.md)

**Uma fábrica local de agentes de IA que trabalham como uma equipe de verdade.**

Você descreve o que precisa. Um Supervisor escreve a spec, quebra em tarefas, contrata especialistas,
delega, revisa e integra. Um revisor aprova o PR e o merge entra na `main`.
Funciona com **Claude Code**, **Cursor** e **OpenCode**. Cada agente trabalha no próprio worktree, e o **git é a fonte da verdade**.

![Python](https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white)
![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green)
![Provedores](https://img.shields.io/badge/provedores-Claude%20Code%20%7C%20Cursor-8A2BE2)
![Estado](https://img.shields.io/badge/estado-alpha-orange)
[![CI](https://github.com/FERRARINI1234/dark_factory/actions/workflows/ci.yml/badge.svg)](https://github.com/FERRARINI1234/dark_factory/actions/workflows/ci.yml)

</div>

---

## Sumário

- [Por que existe](#por-que-existe)
- [Funcionalidades](#funcionalidades)
- [Como funciona](#como-funciona)
- [Instalação](#instalação)
- [Primeiros passos](#primeiros-passos)
- [Demandas: por onde o trabalho entra](#demandas-por-onde-o-trabalho-entra)
- [Personas e agentes-base](#personas-e-agentes-base)
- [A interface no navegador](#a-interface-no-navegador)
- [O cérebro do projeto](#o-cérebro-do-projeto)
- [Ferramentas das personas (MCP da fábrica)](#ferramentas-das-personas-mcp-da-fábrica)
- [Gerenciar pelo seu Claude Code ou Cursor](#gerenciar-pelo-seu-claude-code-ou-cursor)
- [Administrar conversando (MCP de administração)](#administrar-conversando-mcp-de-administração)
- [Configuração da fábrica](#configuração-da-fábrica)
- [Estrutura de uma fábrica](#estrutura-de-uma-fábrica)
- [Provedores e hosts de PR](#provedores-e-hosts-de-pr)
- [Segurança](#segurança)
- [Limitações conhecidas](#limitações-conhecidas)
- [Desenvolvimento](#desenvolvimento)
- [Licença](#licença)

---

## Por que existe

Um agente sozinho resolve tarefas. Trabalho de verdade pede **organização**: alguém que entende a demanda,
divide o trabalho, escolhe quem faz o quê, cobra, revisa e só deixa entrar o que está pronto.

O dark_factory monta essa organização com agentes de IA:

- **Hierarquia real.** Gerente, supervisor, desenvolvedores, QA, revisor. Cada superior instrui e
  intervém na sessão dos seus subordinados, e ninguém fala fora da sua linha.
- **Disciplina de engenharia.** 1 tarefa = 1 commit. 1 spec = 1 PR. O merge só acontece com a aprovação
  do revisor.
- **Memória que fica.** Cada persona tem um UUID (o "CPF" dela) e arquivos `.md` com quem é, o que já fez
  e o que aprendeu, e leva isso para as próximas specs.
- **Nada de banco de dados.** Todo o estado vive em Markdown, no git da própria fábrica: dá para ler,
  editar, auditar e versionar.
- **Autônoma, mas sob controle.** Pausar, parar e teto de gasto em dólar.
- **Verificada por quem não é LLM.** Um gate determinístico (a sua suíte de testes) roda antes de cada
  integração e antes do merge; o que não passa não entra.

## Funcionalidades

| | |
|---|---|
| **Hierarquia de personas** | Qualquer profundidade (Gerente → PO → Supervisor → Devs → QA). O chefe delega, cobra, devolve e intervém. |
| **Multi-provedor** | Claude Code e Cursor na mesma fábrica, cada persona com o seu modelo (ex.: Opus para o Supervisor, Haiku para os devs, Composer no Cursor). |
| **Contratação autônoma** | Com "pode contratar" ligado, uma persona cria subordinados conforme a demanda, até um limite por chefe. |
| **Skills e MCPs designados pelo chefe** | O superior dá ou tira skills e MCPs de quem está abaixo dele, a partir de um catálogo da fábrica. |
| **Um worktree por persona** | Cada agente trabalha isolado; o chefe integra com squash. |
| **Fluxo de spec completo** | Demanda → spec → tarefas → execução → integração → PR → revisão → merge → limpeza. |
| **Revisor agente** | Revisa o diff, roda os testes, aprova ou pede mudanças, que viram novas tarefas. |
| **Controle de contexto** | Janela máxima por persona. Ao chegar ao limite (80% por padrão), a persona escreve um handoff e a sessão é renovada sem perder o fio. |
| **Memória em `.md`** | `PERSONA.md`, `MEMORIA.md` (aprendizados) e `TAREFAS.md` (histórico) de cada persona. |
| **Cérebro do projeto** | Grafo de notas em Markdown sobre negócio, arquitetura, padrões, operação, código e histórico, mais as KBs externas e a documentação do repositório alvo. As personas consultam e registram por ferramentas; o mapa vai no prompt de todas. |
| **UI no navegador** | Hierarquia ao vivo com a tarefa atual, o tempo, os tokens, o custo e o contexto de cada persona, kanban das specs e chat com qualquer persona. |
| **Vários canais de demanda** | UI, terminal, arquivo, chat com o Supervisor e o seu próprio Claude Code via MCP. |
| **Gestão pela UI, pelo terminal ou conversando** | Criar, editar e desativar personas e agentes-base no navegador, na CLI ou pelo seu Claude Code ou Cursor, com skills e commands `/df-*` prontos (`dark-factory conectar`). |
| **Freios** | Pausar e retomar a qualquer momento; o teto de gasto pausa a fábrica sozinho. |
| **Gates determinísticos** | Um comando seu (ex.: `uv run pytest -q`) roda com o squash aplicado, antes de cada commit de tarefa, e de novo antes do merge. Falhou: nada entra, e a tarefa volta ao executor com a saída. |
| **Base sempre atual** | Cada spec nasce da base recém-buscada e é rebaseada nela antes do PR e do merge. Conflito vira tarefa do Supervisor. |
| **Resiliência** | Watchdog de turno, retomada automática quando o provedor cai, persona "travada" com botão para retomar, e retomada do trabalho em aberto depois de reiniciar a fábrica. |
| **Hosts de PR** | GitHub (`gh`), Azure DevOps (`az repos`) ou local, sem nenhum remoto. |

## Como funciona

```mermaid
flowchart LR
    V([Você]) -- demanda --> S[Supervisor]
    S -- cria spec e tarefas --> SP[(specs/)]
    S -- contrata e delega --> D1[Dev A<br/>Claude Haiku]
    S -- delega --> D2[Dev B<br/>Cursor Composer]
    D1 -- 1 commit no worktree --> S
    D2 -- 1 commit no worktree --> S
    S -- integra com squash --> I[branch da spec]
    I -- spec concluída --> PR{{PR}}
    R[Revisor de PR] -- aprova ou pede mudanças --> PR
    PR -- merge --> M[(main do repositório alvo)]
```

**Um único orquestrador** (FastAPI + uvicorn em `127.0.0.1`) é o único processo que escreve nos arquivos da
fábrica. As personas não editam o estado diretamente: agem só pelas ferramentas do **MCP da fábrica**,
que valida hierarquia, permissões e transições. O LLM decide; o orquestrador executa.

O ciclo de uma spec:

```mermaid
sequenceDiagram
    participant U as Você
    participant S as Supervisor
    participant D as Desenvolvedor
    participant R as Revisor
    participant G as Git
    U->>S: demanda
    S->>S: criar_spec + criar_tarefa
    S->>D: delegar_tarefa (T-01)
    D->>G: iniciar_tarefa (worktree próprio)
    D->>G: commit
    D->>S: reportar_conclusao
    S->>G: integrar_tarefa (squash "T-01: ...")
    Note over S,G: todas as tarefas em done → spec concluída
    G->>R: PR aberto
    R->>G: revisar_pr (aprovado)
    G->>G: merge na main + limpeza de worktrees e branches
```

Se o revisor pedir mudanças, a spec volta para "em andamento", o Supervisor cria novas tarefas e o ciclo se
repete até a aprovação.

**O que o orquestrador garante sozinho**, sem depender do LLM:

- **Gate de integração.** Com `gates` configurado, `integrar_tarefa` aplica o squash, roda o comando no
  worktree de integração e só então commita. Se falhar, desfaz o squash e devolve a tarefa ao executor com
  as últimas linhas da saída e o caminho do log (`.runtime/gates/`).
- **Sincronização com a base.** Quando a última tarefa é integrada, a fábrica busca a base e rebaseia a
  branch da spec. Com conflito, o rebase fica parado e o Supervisor recebe a tarefa de sistema
  "Sincronizar com a base", que termina com `concluir_sincronizacao`. A mesma checagem roda antes do merge,
  se a base andou durante a revisão.
- **Gate de merge.** Depois da sincronização, o gate roda de novo. Se falhar, a spec volta para "em
  andamento" com a tarefa "Corrigir falha do gate de merge".
- **Aprovação do merge.** Com `aprovacao: automatica` (padrão), a fábrica mergeia o que o revisor aprova,
  sem ninguém. Com `dono`, a spec aprovada fica `aguardando_dono` até você decidir pelos botões do card, por
  `dark-factory aprovar SPEC-003 [--reprovar "motivo"]` ou por `admin_aprovar_spec`, `admin_liberar_spec`; cada motivo de
  reprovação vira uma tarefa. Com `host`, o PR fica aberto e o merge é seu no GitHub ou no Azure DevOps; a
  fábrica confere a cada 2 minutos e, mergeado, faz a limpeza e a nota no cérebro (fechado sem merge, arquiva).
- **Teto por spec (opcional).** Com `teto_por_spec_usd`, a spec cujo gasto (os turnos de quem trabalha nas
  tarefas dela) chega ao teto fica bloqueada: as mensagens dela são guardadas e ninguém é acordado por elas, e
  quem estava em turno termina o turno. As outras specs seguem. O dono libera com
  `dark-factory spec liberar SPEC-003 --mais 5`, com o botão no card ou com `admin_liberar_spec`.
- **QA (opcional).** Depois do gate de merge e antes do PR. Só com `comando_qa`, ele é mais um gate: se
  falhar, vira a tarefa "Corrigir falha do comando de QA". Com a persona `qa`, a spec vai para `em_qa`, e
  ela recebe o worktree da integração e a saída do comando. Ela decide com `qa_aprovar` (o PR abre) ou
  `qa_reprovar(motivos)`: cada motivo vira uma tarefa de correção e, integradas, a spec volta ao QA.
- **Sessões que não somem.** Um turno acima de `timeout_turno_s` recebe um pedido de status; sem resposta,
  a persona fica **travada**, o chefe é avisado e a vaga é liberada. Se o processo do provedor morrer, a
  sessão é retomada pelo mesmo `sessao_id`, com espera crescente, até 3 vezes. Ao reiniciar a fábrica, quem
  tinha trabalho em aberto retoma a própria sessão com a lista das pendências.

## Instalação

**Requisitos**

- Linux (inclusive WSL) ou macOS
- Python 3.12+ e [uv](https://docs.astral.sh/uv/)
- git
- [Claude Code](https://code.claude.com) autenticado (`claude`)
- Opcionais:
  - [Cursor CLI](https://cursor.com/cli) (`agent`, já logado com `agent login`) para personas no Cursor
  - [OpenCode](https://opencode.ai) (`opencode`, com as credenciais do provedor de LLM configuradas) para personas
    no OpenCode
  - `gh` autenticado para PRs no GitHub
  - `az` com a extensão `azure-devops` para PRs no Azure DevOps

**Instalar**

Do PyPI (a partir da 0.5.0) ou direto do GitHub:

```bash
uv tool install dark-factory                                              # PyPI
uv tool install git+https://github.com/FERRARINI1234/dark_factory.git     # GitHub, a versão da main
```

Ou a partir de um clone:

```bash
git clone https://github.com/FERRARINI1234/dark_factory.git
cd dark_factory
uv tool install .        # instala o comando dark-factory
dark-factory init        # prepara ~/.dark_factory
dark-factory doctor      # confere git, claude, cursor, opencode, gh e az
dark-factory verificar-provedores   # turno real mínimo em cada CLI: confere o stream (alguns centavos)
dark-factory conectar claude   # opcional: skills, commands /df-* e MCP no seu Claude Code (ou: cursor)
```

Se preferir não instalar, rode `uv sync` e use `uv run dark-factory ...`.

## Primeiros passos

**O caminho mais curto** é o `quickstart`, que pergunta o mínimo (repositório, nome, modelo de equipe, comando de
testes, teto, isolamento) e detecta o comando de testes pela linguagem do repositório:

```bash
dark-factory quickstart                         # interativo; --sim aceita todos os padrões
dark-factory quickstart --repo git@github.com:voce/seu-app.git --modelo feature --teto 20 --sim
```

Pela IDE, o `/df-iniciar` faz a mesma conversa no chat do Claude Code ou do Cursor e cria a fábrica sem você
abrir o terminal (ele usa `dark-factory quickstart --detectar --json` e o modo não interativo).

O passo a passo manual, para quem quer controlar cada opção:

**1. Crie uma fábrica apontando para o repositório em que os agentes vão trabalhar**

```bash
dark-factory factory new ~/fabricas/alfa \
  --nome Alfa \
  --repo git@github.com:voce/seu-app.git \
  --catalogo claude:~/.claude/agents \
  --gate "uv run pytest -q" \
  --teto 20
```

Isso cria a pasta da fábrica com git próprio, um clone bare do alvo e duas personas prontas:

- **Supervisor** (Claude Opus), que pode contratar subordinados;
- **Revisor de PR** (Claude Sonnet).

`--catalogo` aponta pastas de agentes que você já tem (por exemplo, os agentes do seu Claude Code) para
servirem de base às personas. `--gate` é o comando que precisa passar antes de cada integração e de cada
merge (use a suíte de testes do alvo). `--teto` pausa a fábrica ao atingir US$ 20.

**Modelos de equipe.** `--modelo` troca as duas personas por uma equipe pronta, com hierarquia, papéis e
agentes-base genéricos (MIT) copiados para `agentes/`. `dark-factory factory modelos` lista os disponíveis:

| Modelo | Equipe |
|---|---|
| `feature` | Supervisor, revisor de PR, dois devs, QA e Bibliotecária |
| `bugfix` | Supervisor, revisor de PR, um dev e QA que reproduz o bug |
| `refatoracao` | Supervisor, revisor de PR exigente, dois devs e Bibliotecária |

Numa fábrica que já existe, `admin_aplicar_modelo` (MCP de administração) contrata as personas do modelo e
preenche os papéis vagos; quem já é Supervisor ou revisor continua.

**2. Suba a fábrica**

```bash
dark-factory serve --fabrica ~/fabricas/alfa
# dark_factory · Alfa → http://127.0.0.1:7800
dark-factory stop --fabrica ~/fabricas/alfa    # para o serve e encerra as sessões das personas
```

`dark-factory status` mostra o panorama no terminal (equipe, specs em aberto, personas travadas e demandas
esperando), mesmo com a fábrica fora do ar; `--spec SPEC-001 --linha` mostra as tarefas e a linha do tempo
da spec. `dark-factory quadro` mostra o quadro de tarefas de todas as specs abertas (a fazer, em andamento,
bloqueada, feita), com o tempo de cada tarefa na coluna e o que está parado; `--so-andamento` deixa só as tarefas
em andamento. `dark-factory spec lineage SPEC-001` mostra tudo o que aconteceu numa spec, aberta ou mergeada:
números, etapas, cada tarefa e os commits, inclusive os substituídos (tentativa devolvida, commit reescrito pelo
rebase na base). `dark-factory relatorio --periodo 30d` imprime o relatório de entregas do período em Markdown
(`--csv` para uma linha por spec entregue, `--json` para a forma da API): specs entregues (pela data do merge) e
abertas, pull requests abertos, mergeados e fechados sem merge, aprovação na 1ª revisão, mediana demanda → merge,
custo, onde o tempo das specs vai e a tabela das specs entregues. `dark-factory metricas --desde 7d` mostra, por persona, modelo e
provedor, as tarefas concluídas, as devoluções, a taxa de aprovação de quem revisa, o custo e o tempo por
tarefa e os tokens.

**Desligar não perde nada.** Specs, tarefas, personas, memórias, ADRs e notas são `.md` commitados no git
da fábrica, e o código fica nos worktrees e no repositório alvo. Ao subir de novo, quem tinha trabalho em
aberto retoma a própria sessão com a lista do que estava pendente. Só se perde a resposta que o provedor
estava escrevendo no momento do desligamento.

Uma fábrica tem um `serve` por vez: um segundo é recusado. Se o `serve` cair sem encerrar as sessões
(`kill -9`, queda da máquina), a próxima subida, ou o `stop`, encerra as que sobraram.

**3. Peça algo**

```bash
dark-factory demanda "Exportar trace em JSON" \
  --texto "Endpoint /trace.json que devolve os spans da execução, com teste."
```

Abra `http://127.0.0.1:7800` e acompanhe: o Supervisor cria a spec, contrata quem precisar, delega e
integra, e o PR é revisado e mergeado.

> **Dica:** para gastar menos enquanto experimenta, troque os modelos:
> `dark-factory persona edit Supervisor --modelo claude-sonnet-5-6` e
> `dark-factory persona edit Revisor --modelo claude-haiku-5-5`.

## Demandas: por onde o trabalho entra

| Canal | Como |
|---|---|
| **UI** | Botão **+ Nova demanda** |
| **Terminal** | `dark-factory demanda "o que você precisa"`, com `--texto "..."` ou `--arquivo pedido.md` se quiser separar título e descrição; prioridade com `--prioridade alta` |
| **Arquivo** | Solte um `.md` em `demandas/entrada/` da fábrica |
| **Chat** | Converse com o Supervisor pela UI ou com `dark-factory chat Supervisor` |
| **Seu Claude Code** | Ferramenta `registrar_demanda` do MCP de administração |

A fábrica em execução recolhe as demandas novas, entrega ao Supervisor e as move para `demandas/aceitas/`.

**Para qual fábrica.** Sem `-f`, `dark-factory demanda` escolhe nesta ordem: a fábrica citada no texto ("no
Beta, corrigir o login"), a da pasta atual (o repositório alvo ou a pasta da fábrica) e a única registrada. Na
dúvida, lista as opções e pergunta. O `/df-demanda` segue a mesma ordem e pergunta no chat.

**Projeto novo.** Para algo que ainda não existe, a fábrica nasce junto:

```bash
dark-factory demanda "Criar uma loja com cadastro de produtos" --novo-projeto Loja            # repositório local
dark-factory demanda "..." --novo-projeto Loja --host github                                   # ou no GitHub
dark-factory demanda "..." --novo-projeto Loja --host azure --azure minha-org/meu-projeto      # ou no Azure DevOps
```

O comando cria o repositório (README, `.gitignore` e o commit inicial), a fábrica com os padrões do
`quickstart` (`--modelo` escolhe a equipe) e registra a demanda. Depois é só subir com `dark-factory serve`.

**Issue, quando houver.** Uma referência no texto (`#12`, a URL de uma issue do GitHub ou de um work item do Azure
DevOps) é lida pelo `gh` ou pelo `az`: título e corpo entram na demanda, com o link. O PR da spec leva
`Closes #12` (GitHub) ou o vínculo ao work item (Azure DevOps), e a fábrica comenta na issue quando abre o PR.

## Personas e agentes-base

Uma **persona** é um agente-base com identidade:

```
persona = agente-base (.md) + nome + função + provedor/modelo + skills + MCPs + chefe + memória
```

O **agente-base** é um `.md` com as instruções do papel, como os agentes do Claude Code. Ele pode vir:

- de `agentes/` da fábrica;
- de um catálogo externo (`--catalogo`);
- de um caminho direto para um `.md`.

Um mesmo agente-base pode servir a várias personas. A UI avisa quando você edita um agente compartilhado e
oferece duplicá-lo só para aquela persona.

**Pelo terminal**

```bash
dark-factory persona list
dark-factory persona new Diego \
  --funcao "Engenheiro de Dados" \
  --agente python-developer \
  --chefe Supervisor \
  --provedor claude --modelo claude-haiku-5-5 \
  --skill python --skill design-patterns \
  --mcp context7 \
  --contexto 120000
dark-factory persona edit Diego --contexto 80000 --pode-criar
dark-factory persona edit Diego --personalidade "Tom: direto. Valores: testes antes do código."
dark-factory persona disable Diego          # a memória e os arquivos ficam
dark-factory persona retomar Diego          # destrava uma persona travada

dark-factory agente list                    # agentes-base e quem usa cada um
dark-factory agente show python-developer
dark-factory agente edit python-developer   # abre no $EDITOR
```

Para criar uma persona no Cursor, basta trocar o provedor:

```bash
dark-factory persona new Caio --funcao "Desenvolvedor Python" --agente python-developer \
  --chefe Supervisor --provedor cursor --modelo composer-2.5
```

**Pela própria hierarquia:** uma persona com "pode contratar" cria subordinados com `criar_persona`, e o chefe
ajusta as habilidades da equipe com `designar_habilidades`.

**Aguardando ordens.** Uma persona sem tarefa aberta fica no estado "aguardando ordens": não procura trabalho
nem explora a máquina, só responde ao que lhe perguntarem. Passado `ociosidade_max_h`, o chefe dela é avisado
uma vez e pode atribuir uma tarefa ou dispensá-la com `dispensar_persona`. A dispensa desativa a persona,
como o `persona disable`, e mantém a memória e os arquivos. O Supervisor, o revisor de PR e o QA não entram
na conta.

**Personalidade e memória.** O `PERSONA.md` pode ter uma seção `## Personalidade` (tom, valores, estilo de
trabalho, colaboração), editável na UI, com `dark-factory persona edit Diego --personalidade "..."` ou pelo
chefe, com `ajustar_personalidade`. O `MEMORIA.md` é a memória pessoal, em quatro seções: Sobre o projeto,
Preferências do dono, Aprendizados e Erros a evitar. Quando passa de `limite_memoria_linhas` (200), a
persona consolida no handoff: o que vale para todos sobe para o cérebro e a memória é reescrita, enxuta.

## A interface no navegador

**Várias fábricas.** `dark-factory painel` abre em http://127.0.0.1:7799 um painel leve, só de leitura, com todas
as fábricas desta máquina: situação, specs abertas, o que aguarda o dono, personas travadas e o gasto de cada
uma, com o total somado e um link para a UI de cada fábrica no ar. No terminal, `dark-factory status --fabricas`
mostra o mesmo em texto (e é o que o `status` sem `-f` mostra quando há mais de uma fábrica).

O endereço é `http://127.0.0.1:7800`, servido pelo próprio `dark-factory serve`:

| Visão | O que mostra |
|---|---|
| **Fábrica** | Visão geral: custo total e specs em andamento. Pausar e retomar ficam no topo de todas as telas. |
| **Specs** | Kanban das tarefas (todo, doing, block, done) de cada spec, com o status do PR. **Linha do tempo** abre o painel com cada evento da spec (tarefas, gates, devoluções, QA, PR, revisão, merge e travamentos) e o custo acumulado. **Lineage** abre a página da spec: números (tarefas, commits com linhas + e −, devoluções, gates, revisões, duração, custo e a tarefa que mais gastou), o caminho da demanda ao merge, cada tarefa ao longo do tempo com o que aconteceu nela e os commits, com link para cada um no GitHub ou no Azure DevOps. Os commits são gravados quando acontecem, então o lineage sobrevive à remoção de worktrees e branches depois do merge |
| **Quadro** | Todas as tarefas de todas as specs abertas em quatro colunas (a fazer, em andamento, bloqueada, feita), ao vivo. Cada cartão mostra a spec, o responsável e o provedor, o tempo na coluna, o gate rodando e por que está parado (sem atividade da tarefa nem da persona dona há mais de 4× o timeout do turno em andamento; gate rodando nunca conta como parado, ou de `ociosidade_max_h` bloqueada, ou responsável travado). Filtros por spec e responsável, raias por spec, WIP por persona. Só leitura: clicar no cartão abre o histórico e um botão para conversar com o responsável |
| **Execução** | A árvore hierárquica ao vivo: quem está trabalhando, em qual tarefa, há quanto tempo, tokens, custo e uso do contexto |
| **Equipe** | A hierarquia em árvore, com **+ Nova persona** e, em cada linha, **Editar** e **Desativar/Reativar**. O formulário sugere modelos conforme o provedor e oferece as skills e os MCPs do catálogo da fábrica. Clicar na persona mostra a memória dela (`PERSONA.md`, `MEMORIA.md`, `TAREFAS.md`). |
| **Agentes** | Agentes-base em `.md`, com edição, duplicação e aviso de compartilhamento |
| **Métricas** | Tabela ordenável por persona, modelo ou provedor (concluídas, devoluções, aprovação do revisor, custo e tempo por tarefa, tokens), com janela de tempo e o custo por tarefa de cada modelo |
| **Relatório** | Quanto a fábrica entregou em 7, 30 ou 90 dias ou em tudo: specs entregues e abertas, pull requests abertos, mergeados e fechados, aprovação na 1ª revisão, mediana demanda → merge, custo, PRs por semana, onde o tempo das specs vai (tarefas, sincronização e PR, QA, revisão do PR, espera pelo dono) e as specs entregues, cada uma com link para o seu lineage. Cada número mostra a variação contra o período anterior de mesmo tamanho. Exporta em CSV e Markdown |
| **Cérebro** | O grafo navegável do cérebro: busca, filtro por região, leitura da nota com as relações clicáveis e o resumo das lacunas de curadoria |
| **Arquivos** | Navegação pelos `.md` da fábrica: specs, cérebro, memórias |
| **Chat** | Clique numa persona para abrir o chat dela numa nova aba; a mensagem entra na sessão dela. Persona travada mostra o botão **Retomar persona** |

Tudo atualiza em tempo real por Server-Sent Events.

## O cérebro do projeto

Cada fábrica tem um cérebro em `cerebro/`: notas Markdown com frontmatter (tipo, título, descrição, fontes,
confiança) e uma seção `## Relações` com ligações tipadas, como `- aplica_se_a [[negocio/entidades/pedido]]`.
A pasta abre no Obsidian como um grafo, sem conversão.

```
cerebro/
├── MAPA.md            o projeto em uma página: entra no prompt de todas as personas
├── negocio/           glossário, entidades/, regras/, indicadores/
├── arquitetura/       componentes/, integracoes/, decisoes/ (ADRs)
├── padroes/  operacao/  codigo/  notas/
└── historico/         uma nota por spec mergeada, ligada ao que ela mudou
```

- **Regiões só leitura** entram no mesmo grafo: as personas (`personas/`), as KBs externas da fábrica
  (`kbs_externas`, como `kb:<nome>/...`) e a documentação do repositório alvo lida da branch base
  (`README`, `CLAUDE.md`, `AGENTS.md`, `docs/`, `adr/`...), como `repo:...`.
- **Relações:** `parte_de`, `depende_de`, `usa`, `aplica_se_a`, `implementada_em`, `decidida_em`, `substitui`,
  `contradiz`, `testada_por`, `exemplo_de`, `mudou_em`, `responsavel`. Outros `[[links]]` contam como `menciona`.
- **Consulta:** busca BM25 com peso da centralidade, vizinhos até 3 saltos, caminho mais curto entre dois nós
  e um pacote de contexto com limite de tokens.
- **Ciclo de vida:** na primeira demanda com o cérebro vazio, a Supervisora é orientada a montá-lo; o revisor
  do PR confere que regra nova virou nota; o merge grava `historico/<spec>.md` e liga a ela, com `mudou_em`,
  cada nó cujas fontes a spec tocou. A nota traz o commit de cada tarefa, o PR e o commit de merge.
- **Curadoria:** a Bibliotecária (agente-base embutido `bibliotecaria`, com as habilidades `cerebro-curar` e
  `cerebro-mapear-codigo`) monta e mantém o cérebro; sem ela, a curadoria fica com a Supervisora.
- **Graphify (opcional):** com o [Graphify](https://github.com/graphify-labs/graphify) instalado
  (`uv tool install graphifyy`), `dark-factory cerebro mapear-codigo` cria uma nota por módulo do alvo, com o
  que ele define e de quem depende. Só o modo `--code-only` é usado: AST local, sem LLM.
- **Fábricas antigas:** `adr/`, `notes/` e `knowledgebase/` migram sozinhas para o cérebro no próximo `serve`.

```bash
dark-factory cerebro buscar "frete grátis"
dark-factory cerebro ver negocio/regras/frete-gratis
dark-factory cerebro caminho frete-gratis codigo/loja-frete
dark-factory cerebro lint            # sai com 1 se houver link quebrado ou vocabulário inválido
dark-factory cerebro promover padroes/nomes --para ~/kbs/empresa   # leva a nota para uma KB comum
```

## Ferramentas das personas (MCP da fábrica)

Cada sessão recebe o MCP da fábrica com um token próprio. As ferramentas respeitam a hierarquia: só o chefe
delega, integra e devolve, e só o responsável pela tarefa reporta a conclusão.

| Grupo | Ferramentas |
|---|---|
| Equipe | `ver_minha_equipe`, `mandar_mensagem`, `criar_persona`, `designar_habilidades` |
| Specs e tarefas | `criar_spec`, `ver_spec`, `criar_tarefa`, `ver_tarefa`, `delegar_tarefa` |
| Execução | `iniciar_tarefa`, `reportar_conclusao`, `bloquear_tarefa`, `desbloquear_tarefa`, `devolver_tarefa` |
| Git | `integrar_tarefa`, `concluir_integracao` (depois de resolver um conflito), `concluir_sincronizacao` (depois de resolver o conflito com a base) |
| Revisão | `revisar_pr` |
| Cérebro | `cerebro_buscar`, `cerebro_ler`, `cerebro_vizinhos`, `cerebro_caminho`, `cerebro_contexto`, `cerebro_registrar`, `cerebro_ligar`, `cerebro_lacunas`, `cerebro_mapear_codigo` |
| Conhecimento | `registrar_aprendizado` (memória pessoal, por seção), `reescrever_memoria`, `escrever_nota`, `escrever_adr` (atalhos para o cérebro), `registrar_handoff` |
| Equipe (chefes) | `ajustar_personalidade`, `dispensar_persona` |

Quando uma regra impede uma ação, a persona recebe o motivo (por exemplo, "Diego não é seu subordinado
direto") e corrige o rumo.

## Gerenciar pelo seu Claude Code ou Cursor

A pasta [`integracoes/`](integracoes/) traz o necessário para o seu Claude Code ou o seu Cursor gerenciarem a
fábrica conversando:

- **4 skills**, no formato `SKILL.md` que os dois clientes leem:
  - `dark-factory-operar`: panorama, demandas, falar com personas, pausar e retomar;
  - `dark-factory-equipe`: personas e agentes-base;
  - `dark-factory-configurar`: instalar, criar fábrica, gate, sandbox e teto;
  - `dark-factory-diagnosticar`: persona travada, gate falhando, conflitos.
- **8 commands:** `/df-iniciar`, `/df-status`, `/df-demanda`, `/df-equipe`, `/df-falar`, `/df-pausar`,
  `/df-retomar` e `/df-diagnostico`. Há uma versão para cada cliente: com frontmatter e `$ARGUMENTS` no Claude Code, e em
  Markdown puro no Cursor.

Um comando instala tudo e registra o MCP de administração:

```bash
dark-factory conectar claude            # skills e commands em ~/.claude, MCP no escopo de usuário
dark-factory conectar cursor            # skills e commands em ~/.cursor, MCP em ~/.cursor/mcp.json
dark-factory conectar claude --projeto . --porta 7801   # só neste projeto, fábrica em outra porta
```

Reinicie o cliente, suba a fábrica (`dark-factory serve`) e experimente `/df-status`. Se o MCP não estiver
conectado ou a fábrica estiver fora do ar, as skills usam a CLI (`dark-factory status`, `demanda`...).

## Administrar conversando (MCP de administração)

Gerencie fábricas, personas, agentes e demandas conversando com o seu Claude Code:

```bash
dark-factory chat --admin       # abre o Claude Code já conectado ao MCP de administração
```

Ou registre o MCP uma vez e use-o em qualquer sessão:

```bash
dark-factory admin-token        # imprime o comando `claude mcp add --transport http dark-factory-admin ...`
```

Com o MCP registrado, basta pedir algo como: *"crie uma persona QA chamada Lia abaixo do Supervisor, no
Haiku, com o agente tdd-specialist"*.

Ferramentas disponíveis:

- Fábricas: `admin_listar_fabricas`, `admin_criar_fabrica` (com `modelo`), `admin_aplicar_modelo`
- Personas: `admin_listar_personas`, `admin_criar_persona`, `admin_editar_persona`, `admin_desativar_persona`
- Agentes-base: `admin_listar_agentes`, `admin_ver_agente`, `admin_editar_agente`, `admin_associar_agente`
- Acompanhamento: `admin_status`, `admin_quadro`, `admin_ver_spec`, `admin_lineage_spec`, `admin_metricas`, `admin_relatorio`, `admin_falar_com_persona`
- Operação: `registrar_demanda`, `admin_pausar`, `admin_retomar`, `admin_retomar_persona`, `admin_aprovar_spec`
- Cérebro: `admin_cerebro_buscar`, `admin_cerebro_ler`, `admin_cerebro_contexto`, `admin_cerebro_lacunas`, `admin_cerebro_registrar`

## Configuração da fábrica

A configuração fica no frontmatter do `FACTORY.md`, na raiz da fábrica:

```yaml
nome: Alfa
repo_alvo: git@github.com:voce/seu-app.git
branch_base: main
host: auto                 # auto | github | azure_devops | local
supervisor: <uuid>
revisor_pr: <uuid>
catalogos_agentes:
  - { provedor: claude, caminho: ~/.claude/agents }
compactacao_pct: 80        # % da janela que dispara o handoff e a renovação
paralelismo_max: 6         # sessões trabalhando ao mesmo tempo
teto_gasto_usd: 20         # pausa ao atingir; null = sem teto
teto_por_spec_usd: 5       # opcional: a spec que atinge para sozinha; as outras seguem
precos_usd_por_mtok:       # opcional: US$ por milhão de tokens, para modelos sem preço embutido (valores ilustrativos)
  composer-2.5: { entrada: 1.25, saida: 10, cache: 0.125 }
mcps_disponiveis:          # catálogo que os chefes podem designar
  context7: { type: http, url: https://mcp.context7.com/mcp }
skills_disponiveis: [python, tdd, sql]   # vazio = livres (as habilidades embutidas cerebro-* valem sempre)
kbs_externas: [~/kbs/empresa]            # KBs comuns, lidas no cérebro como kb:<nome>/... (só leitura)
limite_memoria_linhas: 200               # acima disso, a persona consolida a memória no handoff
ociosidade_max_h: 4                      # sem tarefa por esse tempo, o chefe é avisado (null desliga)
gates:                     # opcional, mas recomendado
  comando: uv run pytest -q
  timeout_s: 600
  integracao: true         # antes de cada commit de tarefa
  merge: true              # depois da sincronização com a base, antes do PR e do merge
  ambiente: [DATABASE_URL] # opcional: variáveis a mais que o gate recebe (o resto fica de fora)
aprovacao: automatica      # automatica | dono | host (quem decide o merge depois do revisor)
qa: <uuid>                 # opcional: persona que aprova ou reprova a spec antes do PR
comando_qa: uv run python -m app --smoke   # opcional: smoke na integração antes do PR
isolamento: regras         # nenhum | regras | sandbox (ver docs/ISOLATION.md)
sandbox:
  negar: [dark-factory, sudo, git push, git rebase, git worktree]   # comandos de shell negados às personas
  leitura_negada: [~/clientes]   # caminhos extras que nenhuma persona lê (além de ~/.ssh, ~/.aws, .env...)
timeout_turno_s: 1800      # turno acima disso recebe pedido de status; o dobro sem resposta trava a persona
retries_provedor: [10, 60, 300]   # espera (s) antes de cada retomada quando o provedor cai
notificacoes:              # opcional; a URL vem da variável de ambiente, nunca do arquivo
  - {tipo: slack, url_env: DF_SLACK_URL}
  - {tipo: ntfy, url_env: DF_NTFY_URL, eventos: [persona_travada, teto_100, spec_aguardando_dono]}
```

**Notificações.** Destinos `slack`, `discord`, `teams` (webhook de Workflows), `ntfy` e `webhook` (JSON
genérico). Eventos: `persona_travada`, `gate_falhou_3x` (mesma tarefa), `teto_80` e `teto_100` (gasto da
fábrica), `teto_spec`, `spec_aguardando_dono`, `pr_aberto` e `spec_mergeada`; sem `eventos`, o destino recebe
todos. O envio é em segundo plano, com timeout de 5 s: destino fora do ar só gera um log.
`dark-factory notificar-teste` manda um aviso de exemplo a cada destino. Na tela **Fábrica**, **Avisos no
navegador** liga os mesmos avisos como notificações do navegador.

O gate é lido da versão **commitada** do `FACTORY.md`, para que nenhuma persona troque o comando pelo shell.
Edite com a CLI, o MCP de administração ou à mão seguido de commit; o `doctor` avisa quando há mudança não
commitada e quando não há gate.

`DARK_FACTORY_HOME` (padrão `~/.dark_factory`) guarda o registro das fábricas desta máquina e o token do MCP
de administração.

## Estrutura de uma fábrica

```
alfa/
├── FACTORY.md                               configuração
├── personas/<uuid>-<nome>/
│   ├── PERSONA.md                           quem é, função, personalidade, provedor, modelo, chefe, skills
│   ├── MEMORIA.md                           memória pessoal (projeto, preferências, aprendizados, erros)
│   └── TAREFAS.md                           histórico do que já fez
├── agentes/                                 agentes-base (.md)
├── specs/spec-001-<titulo>/
│   ├── SPEC.md
│   └── tarefas/{todo,doing,block,done}/T-01-<titulo>.md
├── cerebro/                                 o cérebro do projeto (MAPA.md, negocio/, arquitetura/, ...)
├── demandas/{entrada,aceitas}/
│
├── repo/                    clone bare do repositório alvo        ┐
├── worktrees/<persona>/<spec>/  um worktree por persona e spec    │ fora do git
└── .runtime/                caixas de mensagens, sessões (com o   │ da fábrica
                             estado.json de cada uma), traces,     │
                             logs dos gates e PRs locais           ┘
```

Cada mudança de estado vira um commit no git da fábrica (`SPEC-001/T-01: iniciada por Diego`,
`persona: contrata Caio`...), então a história inteira da equipe fica auditável com `git log`.

## Provedores e hosts de PR

**Provedores de sessão**

| Provedor | Como roda | Contexto e custo |
|---|---|---|
| **Claude Code** | Processo vivo em modo headless (`stream-json` pelo stdin), retomável com `--resume` | Janela medida a cada turno; renovação automática por handoff; custo em US$ informado pelo próprio Claude Code |
| **Cursor** | Um processo `agent -p` por turno, com `--resume` | O Cursor administra a própria janela; custo US$ 0 (assinatura) ou estimado por `precos_usd_por_mtok` |
| **OpenCode** | Um processo `opencode run --format json` por turno, com `--session`; modelo no formato `provedor/modelo` | Janela medida a cada passo; custo em US$ informado pelo OpenCode |

**Hosts de PR** (`host: auto` escolhe pelo remoto do alvo)

| Host | Como |
|---|---|
| GitHub | `gh pr create` e `gh pr merge`. Como o GitHub não deixa aprovar o próprio PR, a revisão do agente vira comentário. |
| Azure DevOps | `az repos pr`. Políticas de branch podem deixar a spec em `aguardando_politica`. |
| Local | Sem remoto: o PR é um registro em `.runtime/prs/` e o merge é um fast-forward da branch base. |

## Segurança

- Tudo escuta só em `127.0.0.1`.
- Cada sessão recebe um token próprio para o MCP da fábrica, revogado quando a sessão termina. O MCP de
  administração usa um token separado, guardado com permissão `0600` e comparado em tempo constante.
- As personas rodam com permissões amplas, sem pedir confirmação a cada comando, que é o que permite
  trabalhar sem supervisão. **Use em repositórios e máquinas em que você confia** e defina um teto de gasto.
- Comandos negados: a seção `sandbox` do `FACTORY.md` lista comandos de shell que nenhuma persona roda.
  O padrão é `dark-factory`, `sudo`, `git push`, `git rebase` e `git worktree`: o git remoto e os worktrees
  são do orquestrador. O Claude recebe a lista como regras `deny` de permissão (valem mesmo sem pedir
  confirmação) e o Cursor como `Shell(...)` em `.cursor/cli.json`. Como o gate, a lista é lida da versão
  commitada.
- Dentro de uma sessão de persona (`DARK_FACTORY_PERSONA` no ambiente), a CLI recusa `serve`, `init`,
  `stop` e `factory new`.
- `iniciar_tarefa` não apaga trabalho: se o worktree do executor tiver arquivos ou commits ainda não
  integrados, a chamada é recusada com a lista, e a persona escolhe `manter` ou `descartar`.
- O conteúdo exibido na UI é sempre escapado, incluindo títulos e mensagens vindos dos agentes.

## Limitações conhecidas

- **Estado alpha:** a API, o formato dos arquivos e a CLI ainda podem mudar.
- **Sistemas:** Linux (inclusive WSL) e macOS. O CI roda o Linux em todo PR e o macOS toda semana. No Windows, use o WSL.
- **Isolamento:** no nível `regras` (o padrão), as ferramentas de arquivo ficam presas à pasta da persona,
  mas um comando de shell ainda pode ler fora dela por outro caminho. O nível `sandbox` fecha isso com o
  sandbox do sistema; nele, o Cursor ainda fica em `regras`. A rede não é isolada. Detalhes em
  [docs/ISOLATION.md](docs/ISOLATION.md).
- **Versões dos CLIs:** o formato do stream muda entre versões. `dark-factory verificar-provedores` roda um
  turno real mínimo em cada CLI instalado (alguns centavos), retoma a sessão e confere texto, uso,
  `session_id` e custo. A versão que passa fica gravada em `~/.dark_factory/provedores.json`, e o `doctor`
  avisa quando a instalada for outra.
- **Skills** por persona são declarativas: entram no contexto dela, sem ativar skills reais do Claude Code.
- **MCPs designados** valem a partir da próxima sessão do subordinado; a sessão em andamento não é reiniciada.
- **Cursor:** as chamadas às ferramentas MCP não aparecem no chat da persona, porque o CLI não as emite no
  stream.

## Desenvolvimento

Para contribuir, veja o [`CONTRIBUTING.md`](CONTRIBUTING.md) (em inglês): setup, gates, convenções e smoke real.
A arquitetura cabe numa página em [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), e
[`docs/NEW_PROVIDER.md`](docs/NEW_PROVIDER.md) mostra como acrescentar um provedor. Problemas de segurança vão
pelo reporte privado descrito no [`SECURITY.md`](SECURITY.md).

```bash
uv sync
uv run pytest -q                 # unitários, integração e E2E
uv run ruff check src tests
uv run mypy                      # strict
```

O mesmo trio roda no GitHub Actions a cada push e PR (`.github/workflows/ci.yml`). Cada camada roda
sozinha com `uv run pytest -m unit`, `-m integration` ou `-m e2e`. O [`tests/README.md`](tests/README.md)
explica a organização da suíte, os helpers e como escrever um teste novo.

Os testes E2E usam um `FakeAdapter` roteirizado, que também simula turnos pendurados e provedores que caem,
e percorrem o fluxo inteiro contra repositórios git reais em pastas temporárias, sem gastar tokens. O de
uso contínuo passa por duas specs seguidas, commits externos na base, tarefas em paralelo, um gate que
falha, um turno travado e um reinício da fábrica.

```
src/dark_factory/
├── domain/        modelos e máquinas de estado
├── store/         estado em .md + frontmatter, registro de fábricas
├── git_svc/       clone bare, worktrees, integração com squash
├── catalog/       agentes-base
├── prompting/     composição do contexto de cada sessão
├── providers/     adaptadores Claude, Cursor e Fake
├── mcp_server/    MCP da fábrica (ferramentas das personas)
├── orchestrator/  sessões, watchdog, retomada, caixas de mensagens, agendador, freios, fluxo da spec
├── quality/       gates determinísticos
├── host_svc/      GitHub, Azure DevOps e local
├── telemetry/     traces, tokens e custo
├── admin/         criação de fábricas, MCP de administração, panorama, conectar clientes
├── api/           REST + SSE
├── ui/            interface web (HTML, CSS e JS, sem build)
└── cli.py         comando dark-factory

integracoes/       skills e commands para o Claude Code e o Cursor (instalados por `dark-factory conectar`)
```

Contribuições são bem-vindas: abra uma issue ou um PR.

### Publicar uma versão

Uma tag `v*` dispara a esteira [`release.yml`](.github/workflows/release.yml): ela roda os gates, gera o pacote,
confere que ele instala, publica no TestPyPI e, depois da aprovação no ambiente `pypi` do GitHub, no PyPI. A
publicação usa Trusted Publishing (OIDC), sem token guardado. O histórico de versões fica no
[`CHANGELOG.md`](CHANGELOG.md).

## Licença

[MIT](LICENSE) © 2026 Diego Ferrarini. Use, modifique e redistribua à vontade.
