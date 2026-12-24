---
description: "Panorama da fábrica dark_factory: situação, equipe, specs e demandas"
argument-hint: "[SPEC-NNN]"
---

Use a skill `dark-factory-operar`.

Com várias fábricas nesta máquina e nenhuma definida (sem id de spec e sem nome de fábrica no pedido), mostre o conjunto com `dark-factory status --fabricas`: uma linha por fábrica e o total, destacando o que aguarda o dono e quem está travado. Para acompanhar no navegador, `dark-factory painel` abre o painel de todas em http://127.0.0.1:7799.

Se `$ARGUMENTS` trouxer um id de spec (ex.: SPEC-003), mostre as tarefas dela com `admin_ver_spec`. Senão, chame `admin_status`. Sem o MCP, use `dark-factory status` (com `--spec <id>` no primeiro caso).

Se o pedido for sobre o que está em andamento, parado ou bloqueado, use `admin_quadro` (sem o MCP, `dark-factory quadro`). A aba **Quadro** da UI mostra o mesmo ao vivo.

Resuma em poucas linhas, nesta ordem:
1. personas travadas;
2. tarefas bloqueadas;
3. PRs esperando;
4. gasto em relação ao teto;
5. quem está trabalhando em quê.

Se houver problema, sugira o próximo passo (skill `dark-factory-diagnosticar`).
