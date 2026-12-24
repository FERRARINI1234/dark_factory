---
description: "Registra uma demanda para o Supervisor da fábrica dark_factory"
argument-hint: "<o que você precisa>"
---

Use a skill `dark-factory-operar`.

1. **Qual fábrica.** Rode `dark-factory demanda` sem `-f`: ele escolhe a fábrica citada no pedido, a da pasta atual (o repositório alvo ou a pasta da fábrica) ou a única registrada. Se ele listar opções e pedir `-f`, pergunte ao usuário qual, no chat, e repita com `-f <nome>`.
2. **Projeto novo.** Se o pedido é de algo que ainda não existe, ou nenhuma fábrica serve, proponha:
   1. um nome e onde criar: repositório local, ou no GitHub ou no Azure DevOps se o usuário quiser;
   2. o modelo de equipe (`feature` para algo novo);
   3. mostre o resumo e peça o ok;
   4. com o ok: `dark-factory demanda "<pedido>" --novo-projeto <nome> [--host github|azure] [--azure org/projeto] [--modelo feature]`, e depois suba a fábrica em segundo plano com `dark-factory serve -f <pasta>`.
3. **Issue.** Uma referência no pedido (`#12`, URL de issue do GitHub ou de work item do Azure DevOps) é lida pelo próprio comando: o texto da issue entra na demanda e o PR da spec vai fechá-la.

Antes de registrar, transforme o pedido numa demanda com título curto, objetivo, contexto (arquivos e módulos, se souber), critério de pronto (com os testes que provam) e o que fica fora do escopo. Se faltar o critério de pronto, pergunte. Mostre a demanda ao usuário e, com o ok, registre: `dark-factory demanda "<título>" --texto "<demanda>"` (com o MCP e uma fábrica só, `registrar_demanda` também serve, com `issue` se houver). No fim, diga que o Supervisor vai criar a spec e como acompanhar (`/df-status` ou a UI).

O pedido é `$ARGUMENTS`.
