---
name: dark-factory-diagnosticar
description: Diagnostica e destrava uma fábrica dark_factory. Cobre persona travada, gate de testes falhando, conflito de integração ou com a base, PR parado, teto de gasto atingido, fábrica que não sobe e processos que sobraram. Use quando algo parecer parado ou errado na fábrica.
---

# Diagnosticar uma fábrica dark_factory

Comece por `admin_status` (ou `dark-factory status`) e por `admin_ver_spec` na spec suspeita. Depois siga o
sintoma.

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Persona `TRAVADA` | Turno passou de `timeout_turno_s` sem resposta, ou o provedor caiu mais vezes do que `retries_provedor` permite | Veja o motivo no status. Confira o provedor (`claude` / `agent` logados, `dark-factory doctor`) e destrave com `admin_retomar_persona`. O chefe já foi avisado e pode ter redistribuído a tarefa. |
| Tarefa voltou ao executor com "Gate de integração falhou" | O comando do gate falhou com o código da tarefa | Normal: o executor corrige e reporta de novo. O log fica em `.runtime/gates/<spec>/`. Se falhar sempre do mesmo jeito, veja se o gate funciona na `main` do alvo. |
| Tarefa "Corrigir falha do gate de merge" | A spec inteira, já sincronizada com a base, não passa no gate | O Supervisor cuida dela. Se a base estiver quebrada, avise o usuário. |
| Tarefa "Sincronizar com a base" | A `main` do alvo mudou e há conflito com a spec | O Supervisor resolve e chama `concluir_sincronizacao`. Não rode `git rebase` à mão. |
| Spec em `aguardando_politica` | Política de branch do Azure DevOps ou do GitHub | Exige uma ação humana no host do PR. |
| Fábrica pausada sozinha | Teto de gasto atingido | Mostre o gasto. Suba `teto_gasto_usd` (commitando o `FACTORY.md`) ou troque modelos, e `admin_retomar`. |
| Nada acontece com uma demanda | Fábrica pausada, fora do ar, ou demanda ainda em `demandas/entrada/` | `admin_status` mostra as demandas esperando. Confira se o `serve` está no ar. |
| `serve` recusa subir ("já está no ar") | Outro `serve` da mesma fábrica | `dark-factory stop -f <fábrica>`. |
| Processos `claude` / `agent` sobrando | `serve` derrubado com `kill -9` | `dark-factory stop` ou o próximo `serve` encerra as sessões órfãs. |
| Persona diz "Permission denied" num comando | O comando está em `sandbox.negar` | É intencional. Só remova da lista se o usuário pedir, e commite o `FACTORY.md`. |

## Onde olhar

- `<fábrica>/.runtime/sessoes/<uuid>/estado.json`: travada, motivo, tentativas, última entrada.
- `<fábrica>/.runtime/gates/<spec>/*.log`: saída completa de cada gate.
- `<fábrica>/.runtime/traces/`: tudo o que cada sessão fez.
- `git -C <fábrica> log --oneline`: cada mudança de estado é um commit (quem iniciou, integrou, devolveu).
- O chat da persona na UI, ou `dark-factory chat <persona>`, mostra o que ela respondeu.

Ao propor uma correção, diga o que vai fazer e confirme antes de qualquer ação que mude a fábrica.
