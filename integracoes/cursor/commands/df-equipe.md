# Vê ou ajusta a equipe da fábrica dark_factory (personas, chefes, modelos, agentes-base)

Use a skill `dark-factory-equipe`.

Se o texto que o usuário escreveu depois do comando estiver vazio, liste a equipe com `admin_listar_personas` como uma árvore: chefe, subordinados, provedor e modelo.

Se pedir uma mudança (contratar, trocar modelo, mudar chefe, desativar, editar agente-base):
1. proponha os campos exatos;
2. confirme com o usuário;
3. aplique com `admin_criar_persona`, `admin_editar_persona`, `admin_desativar_persona` ou `admin_associar_agente`;
4. mostre o resultado.
