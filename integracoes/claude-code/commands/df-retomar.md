---
description: "Retoma a fábrica dark_factory, ou destrava uma persona travada"
argument-hint: "[persona]"
---

Use a skill `dark-factory-operar`.

Se `$ARGUMENTS` nomear uma persona, destrave-a com `admin_retomar_persona` (sem o MCP: `dark-factory persona retomar <persona>`). Senão, retome a fábrica com `admin_retomar`.

Se a fábrica foi pausada pelo teto de gasto, avise antes: ela volta a pausar até o teto subir.
