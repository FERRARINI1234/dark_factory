# Isolamento das personas

O dark_factory isola as personas sem container. O nível vem de `isolamento` no `FACTORY.md`, e vale sempre a
versão commitada: uma persona não consegue afrouxar o próprio isolamento.

| Nível | O que garante |
|---|---|
| `nenhum` | Só os comandos negados de `sandbox.negar`. As personas rodam com as permissões do seu usuário. |
| `regras` (padrão) | As ferramentas de arquivo do agente ficam presas: leem e escrevem só na pasta da persona. |
| `sandbox` | Tudo do nível `regras`, mais o sandbox do sistema nos comandos de shell e no gate. |

## O ambiente do gate

Em qualquer nível, o gate roda código escrito pelas personas, então não recebe o ambiente da fábrica. Ele herda só
o que uma suíte de testes costuma precisar: `PATH`, `HOME`, `LANG` e `LC_*`, `TMPDIR`, `XDG_*`, `CI` e os
caminhos de ferramentas (uv, pip, Node, Go, Rust, Java). Tokens (`GH_TOKEN`, o PAT do Azure DevOps, as URLs de
notificação, chaves de LLM) ficam de fora, para um teste que imprime o ambiente não os levar ao log que volta para
a persona. O que a suíte do alvo precisar a mais vai em `gates.ambiente` no `FACTORY.md`.

## A fronteira

Ela é calculada num só lugar (`src/dark_factory/providers/isolamento.py`) e vale para todos os provedores.

- **Escrita permitida:**
  - a pasta da persona, `worktrees/<persona>/`, com um worktree por spec;
  - um temporário próprio fora da fábrica, em `$TMPDIR/dark-factory/<persona>`.
- **Leitura e escrita negadas:**
  - a fábrica inteira, exceto `worktrees/`: git, `.runtime/`, `specs/`, `personas/`, `cerebro/`, o clone bare;
  - os worktrees das outras personas;
  - `~/.ssh`, `~/.aws`, `~/.azure`, `~/.config/gh`, `~/.gnupg`, `~/.netrc`, `~/.dark_factory` e `.env*`;
  - os caminhos de `sandbox.leitura_negada`.

As personas leem o cérebro, as specs e a equipe pelas ferramentas do MCP da fábrica, não pelos arquivos.

## Como cada destino aplica a fronteira

- **Claude Code** (`--settings`):
  - `permissions.deny` com `Read(...)` e `Edit(...)`;
  - `permissions.blockReadsOutsideWorkingDirectories: true`;
  - no nível `sandbox`, também `sandbox.enabled`, `filesystem.allowWrite`, `filesystem.denyRead` e
    `allowUnsandboxedCommands: false`.
- **Cursor** (`.cursor/cli.json`, lido da pasta da sessão, onde o processo roda): regras `Read(...)` e
  `Write(...)` de negação. O worktree entra com `--add-dir`.
- **OpenCode** (`opencode.json` próprio da sessão, apontado por `OPENCODE_CONFIG`): `permission.bash` com os
  comandos negados, `permission.read`/`edit` com as pastas negadas e `external_directory: deny`. Os padrões de
  caminho são relativos à raiz do git acima da pasta da sessão (a fábrica), e `*` cobre subpastas; o que fica
  fora da fábrica (os segredos do home) é negado pelo `external_directory`.
- **Gate:** no nível `sandbox`, roda sob o sandbox do sistema.
  - **Linux** (`bwrap`): o sistema fica só leitura. Escrevem só o worktree, o temporário e os caches
    (`~/.cache`). Os caminhos negados ficam escondidos com tmpfs.
  - **macOS:** `sandbox-exec`, com um perfil gerado com a mesma fronteira.

## Spike com as CLIs reais (2026-12-24)

Feito com o Claude Code 2.1.357 e o Cursor CLI 2026.12.15, numa pasta de rascunho com um "segredo" fora do
worktree.

| Teste | Claude Code (`bypassPermissions`) | Cursor (`--force`) |
|---|---|---|
| Ferramenta de leitura dentro do worktree | lê | lê |
| Ferramenta de leitura na pasta negada | **bloqueada** | **bloqueada** |
| Ferramenta de leitura fora do worktree (`/etc/hostname`) | **bloqueada** (`blockReadsOutsideWorkingDirectories`) | lê |
| `cat` da pasta negada pelo shell | **bloqueado** (a regra de leitura vale para o Bash) | lê |
| `--sandbox enabled` | (não testado: sem bubblewrap) | não restringiu nem leitura nem escrita |

Consequências:

- As regras do Claude valem em `bypassPermissions`, como diz a documentação, e cobrem até o `cat` pelo Bash.
  Isso não impede um comando que leia o arquivo por outro caminho (por exemplo `python -c`); o nível
  `sandbox` é o que fecha isso.
- O Cursor aplica as negações à ferramenta de arquivos, mas não ao shell. O `--sandbox enabled` dele não
  restringiu nada nesta máquina (sem bubblewrap). Por isso, no nível `sandbox`, **o Cursor fica no nível
  `regras`**, e o `doctor` mostra isso. O spike será refeito com o bubblewrap instalado.
- O `.cursor/cli.json` só vale na pasta onde o processo do Cursor roda, não na `--workspace`. O adaptador já
  roda o Cursor na pasta da sessão.

### OpenCode (2026-12-24)

Feito com o OpenCode 1.17.7 e o modelo `anthropic/claude-haiku-5-5`, com a pasta da sessão dentro de um git.

| Teste | OpenCode (`--dangerously-skip-permissions`) |
|---|---|
| Comando negado (`cat *`) pelo bash | **bloqueado**, com a mensagem da regra |
| Ferramenta de leitura ou escrita numa pasta negada (padrão relativo) | **bloqueada** |
| Ferramenta de leitura ou escrita fora da raiz do projeto | **bloqueada** (`external_directory: deny`) |
| Padrão de caminho absoluto em `read`/`edit` | não vale (por isso os padrões são relativos) |
| Comando permitido no bash lendo fora da pasta (`head`) | lê |
| Retomada com `--session` | mantém a conversa |

Consequências:

- O OpenCode sustenta o nível `regras` como o Cursor: ferramentas de arquivo presas, comandos negados pelo
  bash, mas um comando permitido ainda lê fora da pasta. Sem sandbox próprio, **no nível `sandbox` ele fica em
  `regras`**, e o `doctor` mostra isso.
- Com o stdin aberto, o `opencode run` espera entrada e trava; os adaptadores por turno rodam com o stdin
  fechado.
- O `opencode.json` da sessão se soma à configuração global do usuário (`~/.config/opencode`): MCPs que você
  tenha configurado lá também aparecem para a persona.

## Sandbox no Linux e no WSL

```bash
sudo apt-get install bubblewrap socat
dark-factory doctor            # "sandbox do sistema: disponível"
```

No Ubuntu 24.04 ou mais novo, o AppArmor pode impedir o bubblewrap de criar namespaces
(`kernel.apparmor_restrict_unprivileged_userns=1`). O `doctor` mostra o erro. Para liberar, há duas saídas:
- criar um perfil do AppArmor para o `bwrap`;
- ou, por sua conta, `sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0`.

A fábrica nunca cai em silêncio para menos isolamento: com `isolamento: sandbox` e sem sandbox disponível, o
`serve` recusa subir e diz o que instalar.

## Fora do escopo

Isolar a rede. A CLI precisa da API do provedor e do MCP da fábrica.
