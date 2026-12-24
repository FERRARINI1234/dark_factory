---
description: "Manda uma mensagem sua para uma persona da fábrica dark_factory"
argument-hint: "<persona> <mensagem>"
---

Use a skill `dark-factory-operar`.

Em `$ARGUMENTS`, a primeira palavra é a persona (nome ou UUID) e o resto é a mensagem. Entregue com `admin_falar_com_persona`.

Só marque `urgente=true` se o usuário disser que é urgente: isso interrompe o turno atual. Se a mensagem for, na verdade, trabalho novo, sugira `/df-demanda`.
