---
description: "Panorama da fábrica dark_factory: situação, equipe, specs e demandas"
argument-hint: "[SPEC-NNN]"
---

Use a skill `dark-factory-operar`.

Se `$ARGUMENTS` trouxer um id de spec (ex.: SPEC-003), mostre as tarefas dela com `admin_ver_spec`. Senão, chame `admin_status`. Sem o MCP, use `dark-factory status` (com `--spec <id>` no primeiro caso).

Resuma em poucas linhas, nesta ordem:
1. personas travadas;
2. tarefas bloqueadas;
3. PRs esperando;
4. gasto em relação ao teto;
5. quem está trabalhando em quê.

Se houver problema, sugira o próximo passo (skill `dark-factory-diagnosticar`).
