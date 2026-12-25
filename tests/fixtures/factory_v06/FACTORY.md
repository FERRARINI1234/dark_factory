---
nome: Teste
repo_alvo: /tmp/df/remoto.git
branch_base: main
host: auto
supervisor: aaaaaaaa-0000-0000-0000-000000000001
revisor_pr: cccccccc-0000-0000-0000-000000000003
aprovacao: automatica
qa: null
comando_qa: null
catalogos_agentes: []
kbs_externas: []
compactacao_pct: 80
paralelismo_max: 6
teto_gasto_usd: null
teto_por_spec_usd: null
precos_usd_por_mtok:
  modelo-x:
    entrada: 1.0
    saida: 5.0
mcps_disponiveis: {}
skills_disponiveis: []
sandbox:
  negar:
  - dark-factory
  - sudo
  - git push
  - git rebase
  - git worktree
  leitura_negada: []
notificacoes: []
isolamento: regras
timeout_turno_s: 1800
retries_provedor:
- 10
- 60
- 300
limite_memoria_linhas: 200
ociosidade_max_h: 4
gates: null
---

# Teste
