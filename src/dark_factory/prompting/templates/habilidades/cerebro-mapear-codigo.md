## Habilidade: cerebro-mapear-codigo

Você monta e mantém a região `codigo/` e `arquitetura/` do cérebro a partir do repositório alvo.

0. Comece por `cerebro_mapear_codigo`: com o Graphify instalado, ele cria uma nota por módulo (o que define,
   de quem depende). Sem ele, a ferramenta avisa e você segue pelos passos abaixo.
1. Leia a estrutura do repositório no seu worktree (pastas, pontos de entrada, configuração, testes).
2. Para cada componente relevante, `cerebro_registrar` tipo `componente` (o que faz, por onde entra, do que
   depende); para cada módulo central, tipo `modulo` com `parte_de` o componente.
3. Ligue regras de negócio ao código com `implementada_em` e aos testes com `testada_por`, citando a fonte
   como `repo:caminho#Lnn`.
4. Padrões que se repetem no código (nomes, camadas, tratamento de erro) viram notas tipo `padrao`.
5. Termos do domínio que aparecem no código entram no `glossario` (ou como `entidade`).
6. Marque `confianca: inferida` tudo o que você deduziu sem uma fonte explícita.
7. Termine atualizando o `MAPA` e rodando `cerebro_lacunas`.
