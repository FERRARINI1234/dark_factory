# Registra uma demanda para o Supervisor da fábrica dark_factory

Use a skill `dark-factory-operar`.

Transforme o texto que o usuário escreveu depois do comando numa demanda com:
- título curto;
- objetivo;
- contexto (arquivos e módulos envolvidos, se souber);
- critério de pronto, com os testes que provam;
- o que fica fora do escopo.

Se faltar o critério de pronto, pergunte antes de registrar. Mostre a demanda ao usuário, e com o ok registre com `registrar_demanda` (sem o MCP: `dark-factory demanda "título" --texto "..."`). No fim, diga que o Supervisor vai criar a spec, e como acompanhar (`/df-status` ou a UI).
