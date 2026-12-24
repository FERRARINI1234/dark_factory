---
description: "Vê ou ajusta a equipe da fábrica dark_factory (personas, chefes, modelos, agentes-base)"
argument-hint: "[o que mudar]"
---

Use a skill `dark-factory-equipe`.

Se `$ARGUMENTS` estiver vazio, liste a equipe com `admin_listar_personas` como uma árvore: chefe, subordinados, provedor e modelo.

Se pedir uma mudança (contratar, trocar modelo, mudar chefe, desativar, editar agente-base):
1. proponha os campos exatos;
2. confirme com o usuário;
3. aplique com `admin_criar_persona`, `admin_editar_persona`, `admin_desativar_persona` ou `admin_associar_agente`;
4. mostre o resultado.
