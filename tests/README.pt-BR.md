# Testes do dark_factory

**Português** · [English](README.md)

A suíte não chama nenhum LLM e não precisa de rede. As personas são roteiros do `FakeAdapter`. Git, worktrees,
gates, servidor HTTP e MCP são os de verdade, rodando em diretórios temporários.

## Como a suíte é organizada

| Pasta | O que testa | Regra |
|---|---|---|
| `unit/` | Uma peça por vez: regras de estado, store, catálogo, tradução do stream dos provedores, argumentos de CLI | Sem rede, sem orquestrador e sem subprocesso além do git da própria fábrica. Roda em menos de 1 s |
| `integration/` | Peças reais juntas: git e worktrees, gates, processos, CLI, API, MCP, orquestrador com personas roteirizadas | O LLM é sempre o `FakeAdapter`; o resto é de produção |
| `e2e/` | O ciclo inteiro, da demanda ao merge, com várias specs, falhas e reinício | Orquestrador, fluxo de spec e host local de produção |
| `support/` | Builders, dublês e helpers compartilhados | Um `test_*.py` nunca importa de outro `test_*.py` |
| `fixtures/streams/` | Streams gravados do `claude` em modo `stream-json` | Usados pelos testes de tradução do adaptador Claude |

Os arquivos de `unit/` e `integration/` têm o nome da parte do código que testam (`test_providers_claude.py`,
`test_api.py`, `test_cli.py`...), e cada um começa com uma docstring do que cobre.

## Como rodar

```bash
uv run pytest -q                  # tudo (cerca de 20 s)
uv run pytest -q tests/unit       # só uma camada, pela pasta...
uv run pytest -q -m unit          # ...ou pelo marcador
uv run pytest -q -m "not e2e"     # tudo menos o ponta a ponta
uv run pytest -q -k sincroniza    # pelo nome

uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy   # os outros gates da CI
```

Marcadores (registrados no `pyproject.toml`, com `--strict-markers`):

- `unit`, `integration` e `e2e` são aplicados pela pasta; não precisa anotar.
- `posix` marca testes que usam sinais e grupos de processo. Fora de sistemas POSIX esses testes são pulados,
  com o motivo. A conferência de processos usa `psutil` e roda no Linux e no macOS (o CI roda nos dois).

## Fixtures e helpers principais

Fixtures do `conftest.py`:

| Fixture | O que entrega | Quando usar |
|---|---|---|
| `home` (autouse) | `DARK_FACTORY_HOME` num diretório temporário e `DARK_FACTORY_PERSONA` removida | Sempre ativo. Peça pelo nome só para ler o caminho (ex.: o token de admin) |
| `repo_remoto` | Repositório bare só do teste, com `pyproject.toml` e `app.py` na main | Repositório alvo de uma fábrica, ou destino de merge |
| `fabrica` | `FactoryStore` com a equipe padrão, sem clonar o alvo | Store, CLI, watchdog: o que não cria worktree |
| `fabrica_clonada` | A `fabrica` com o alvo já clonado | Tudo que inicia ou integra tarefa |
| `bancada` | A `Bancada` (abaixo) | Regras do fluxo de spec chamadas em sequência |
| `montar_cena` | Função que monta uma `Cena` e para o orquestrador no fim do teste | Orquestrador com personas roteirizadas |

A **equipe padrão** (`support/equipe.py`) tem Sofia (supervisora), Diego (dev) e Otto (revisor de PR), com os
UUIDs em `SOFIA`, `DIEGO` e `OTTO`. Para alguém a mais, use `RAFA` e `persona(...)`.

**`FakeAdapter` e `Cena`** (`support/orquestracao.py`): o orquestrador de produção com um `FakeAdapter` por sessão.
Cada persona recebe um roteiro `async (orq, eu, msg) -> eventos`, que pode chamar `orq.ferramentas` como um agente
faria. Prontos para uso: `calado`, `responde_ok` e `eco`. Com `fluxo=fluxo_real`, a cena abre PR e faz merge.

- `await cena.esperar_quieto()`: todas as sessões pararam e as caixas de entrada estão vazias.
- `await cena.esperar_ocioso()`: nada roda, mesmo com mensagens na caixa. Serve para afirmar que algo *não*
  aconteceu (fábrica pausada, persona travada).
- `await cena.ate(lambda: ...)`: espera uma condição, com prazo.
- `cena.sessoes["Diego"]`: os adaptadores criados para a persona, com o que cada um recebeu (`recebidas`).
- Se um roteiro levantar exceção, o teste falha na hora com `RoteiroFalhou` e mostra a causa, em vez de
  esperar até o timeout.

**`Bancada`** (`support/bancada.py`): ferramentas e fluxo real de spec sem orquestrador. O teste faz o papel das
personas, um passo de cada vez: `b.spec(...)`, `b.tarefa(...)`, `await b.executar(...)` (Diego commita, Sofia
integra), `b.commit_externo(...)`, `b.log_remoto()`. Use a Bancada para integração, gates, sincronização e PR.
Para saber quem acorda quem, use a `Cena`.

Outros helpers:

- `support/git.py`: `git`, `commitar`, `commit_externo`, `log_main` e `pasta_de_trabalho`, que extrai o
  worktree da resposta de `iniciar_tarefa`.
- `support/servidor.py`: `servidor_no_ar(asgi)` sobe um uvicorn de verdade na porta 0;
  `chamar_ferramenta(url, nome, ...)` fala MCP com ele.
- `support/sessao.py`: `sessao_spec(tmp_path)` cria uma sessão mínima para testar adaptadores, e `cli_falso`
  cria um executável que imprime NDJSON.
- `support/dubles.py`: `CorreioMemoria` e `FluxoNulo`.

## Como escrever um teste novo

1. Escolha a camada pelo que o teste toca e ponha o teste no arquivo da parte do código testada (ou crie
   `test_<parte>.py`, com uma docstring de uma linha).
2. Dê ao teste um nome que diga o comportamento: `test_<sujeito>_<o que acontece>`. Um comportamento por
   teste; uma docstring curta quando o nome não basta (o porquê, o roteiro de um cenário).
3. Monte o cenário com os fixtures e o `support/`. Se um helper servir a mais de um arquivo, ele vai para
   `support/`, nunca para dentro de outro `test_*.py`.
4. Nada de `sleep` para esperar: use `cena.ate`, `cena.esperar_quieto` ou `cena.esperar_ocioso`. Teste instável
   se corrige isolando a causa, nunca com retry.
5. Rode o teste e veja-o falhar pelo motivo certo antes de escrever o código.

Exemplo: uma persona que responde no chat.

```python
from dark_factory.domain.models import Persona
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO
from tests.support.orquestracao import MontarCena, mensagem_para


async def test_persona_responde_a_mensagem_no_chat(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        return [AdapterEvent("texto", {"texto": "entendido"})]

    cena = montar_cena(fabrica, {"Diego": diego})
    mensagem_para(cena.orq, DIEGO, "comece pelo parser")
    await cena.esperar_quieto()

    assert "comece pelo parser" in cena.sessoes["Diego"][0].recebidas[0]
    assert cena.orq.supervisor.conversa(DIEGO)[-1]["texto"] == "entendido"
```
