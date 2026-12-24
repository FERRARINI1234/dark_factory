## Habilidade: cerebro-curar

Você cuida do cérebro do projeto. Depois de cada merge, ou quando pedirem:

1. `cerebro_lacunas` e trate na ordem: erros, contradições, fontes vencidas, a confirmar, órfãs, sem descrição.
2. Erro (link quebrado, vocabulário): corrija com `cerebro_registrar` (passando `no`) ou `cerebro_ligar`.
3. Contradição entre duas regras: não escolha sozinho. Mande a pergunta ao dono da spec (ou ao seu chefe) com
   os dois nós citados; registre a resposta e ligue a vencedora com `substitui` à perdida.
4. Fonte vencida: leia o arquivo atual no repositório, atualize a nota e a data. Se o código mudou a regra,
   o código é a verdade.
5. Duplicadas: funda na mais ligada, mova as relações e deixe a outra com `substitui`.
6. Órfã: ligue a quem ela pertence (`parte_de`, `aplica_se_a`) ou ao `MAPA` da região.
7. Mantenha o `MAPA` (tipo mapa) curto: uma linha por região e os nós mais usados. Ele vai no prompt de todos.
