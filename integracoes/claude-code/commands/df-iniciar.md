---
description: "Cria a primeira fábrica dark_factory conversando no chat, sem abrir o terminal"
argument-hint: "[repositório]"
---

Use a skill `dark-factory-configurar`, seção "Primeira fábrica pelo chat".

1. Rode `dark-factory quickstart --detectar --json` (com `--repo <caminho>` se o usuário já disse qual é o repositório; sem ele, vale a pasta atual). Não crie nada ainda.
2. Converse com o usuário no chat, **uma pergunta por vez**, sempre com o padrão detectado como recomendação:
   1. o repositório alvo;
   2. o nome da fábrica e onde criá-la;
   3. o modelo de equipe (mostre a descrição de cada um de `modelos_de_equipe`);
   4. o comando de testes (o primeiro de `gates` é o recomendado; vazio deixa sem gate);
   5. o teto de gasto em US$;
   6. o isolamento (`regras` é o padrão; `sandbox` só se `sandbox` disser "disponível");
   7. se registra uma demanda de exemplo.
3. Mostre o resumo e peça o ok explícito.
4. Com o ok, rode o modo não interativo com todas as respostas, por exemplo:
   `dark-factory quickstart --repo <alvo> --nome <nome> --pasta <pasta> --modelo feature --gate "<comando>" --teto 20 --isolamento regras --conectar nenhum --demanda-exemplo`
   Use `--conectar nenhum`: esta ferramenta já está conectada, ou o usuário não estaria falando com você por ela.
5. Suba a fábrica em segundo plano com `dark-factory serve -f <pasta>` e confirme com o `/df-status`.

Se algo falhar, mostre a mensagem do comando e sugira a skill `dark-factory-diagnosticar`.

Se `$ARGUMENTS` trouxer um repositório, use-o como resposta da primeira pergunta.
