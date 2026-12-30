# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Estado atual

**V1 completa (Fase 4, `v1.0.0`) — documentada e publicada. Fase 5 (deploy) em andamento.** Fonte de verdade, ler antes
de trabalhar: `../AgroData-privado/Portfolio_AgroData_Plano.md` (arquitetura, stack, fases, critérios de "pronto",
pilar de segurança — prevalece sobre este CLAUDE.md em conflito) e `IDEIAS.md`. **Atenção:** os
dois `Portfolio_*.md` são documentos de estratégia **locais e privados**, numa pasta irmã, fora do
repositório. Se você clonou o repo público, não os terá: use este CLAUDE.md e `docs/adr/`. Nada
daquela pasta se copia para cá.

Fases 0–4 publicadas (`v0.1.0`–`v1.0.0`; tags `v0.1.0`, `v0.2.0`, `v0.3.0`, `v0.4.0`, `v1.0.0`) em github.com/jonasrpacheco86/agrodata.
- **DAGs** (`dags/`, todas `schedule=None`, idempotentes, conn `agrodata_dw` = `airflow_rw`):
  `ibge_sidra_producao`, `clima_openmeteo`, `precos_ipeadata`. Transforms em `dags/sql/*.sql`.
- **Modelo** em `db/init/` (03 = produção; 04 = clima+preços; 05 = views MCP + dicionário RAG):
  `raw.*` → `mart.dim_*`, `mart.fato_*` + views `vw_producao`, `vw_chuva_rendimento`,
  `vw_receita_hectare`, `vw_preco_sazonal`, `vw_clima_safra`, `vw_preco_mensal`, e
  `mart.dicionario_dados` (`vector(384)`).
- **Servidor MCP** (`mcp_server/`): SDK oficial `mcp` (FastMCP), 5 tools tipadas sobre views,
  conexão `mcp_ro`, sem text-to-SQL (ADR-004); `busca_metadados` faz RAG com `fastembed`
  (MiniLM multilíngue) sobre `dicionario_dados` (ADR-007). Roda em venv local via stdio (Claude
  Desktop); `index_metadados.py` popula os embeddings como `airflow_rw`.
- **Segurança**: papéis em `02-security.sh` (ADR-002); CI em `.github/workflows/ci.yml`
  (gitleaks + ruff + pip-audit em `dags/` e `mcp_server/`, ADR-003; mais `testes-borda` e
  `imagem-mcp`, Fase 5); imagem derivada do Airflow
  pina `requests 2.33.0`.
- **Dashboards**: `docs/dashboard-fase{1,2}.md` (montados na UI, data source `metabase_ro`).
- **`eval/`**: avaliação empírica do ADR-007 (mede "RAG onde serve, determinismo onde a precisão
  manda"). Artefato de pesquisa — **não faz parte do MCP** e não concede nada a `mcp_ro`.
- **`.env.example`** (único arquivo de variáveis versionado): `POSTGRES_*` (superusuário, só
  bootstrap), `AIRFLOW_DB_*` (`airflow_rw`), `METABASE_DB_*` (`metabase_ro`), `MCP_DB_*` (`mcp_ro`;
  `MCP_DB_URL` tem prioridade), `MCP_TRANSPORT`, `MCP_AUTH_TOKEN`, `MCP_ALLOWED_HOSTS`.
- **Checagens locais equivalentes ao CI** (`.github/workflows/ci.yml`), rodar antes de abrir PR:
  `python -m pytest mcp_server/ -q` · `ruff check .` (a action analisa o repo inteiro) ·
  `pip-audit -r requirements.txt -r mcp_server/requirements.txt --ignore-vuln CVE-2026-137940`
  (exceção do ADR-013, revisar em 2027-01-29).

**Convenções aprendidas:** APIs validadas na prática antes de codar (SIDRA/Open-Meteo OK; IPEADATA
não suporta `contains()`/`$select`, filtrar no cliente). Os scripts `db/init/*` só rodam em volume
novo → aplicar nova fase exige `docker compose down -v && up`, depois disparar as DAGs. As DAGs usam
`requests`+`psycopg2` da **imagem derivada** `docker/airflow/Dockerfile` (base 2.10.3 + `requirements.txt`,
que pina `requests 2.33.0` para o CVE que o pip-audit pegou). Preço é proxy PR, não RS (ADR-006).
DDL aditivo (ex.: `05-fase3.sql`) pode ser aplicado a volume existente com `psql -f` **sem `down -v`**
(evita apagar o Metabase). Servidor MCP: log em **stderr** (stdout é o transporte); modo `stdio` (local)
ou `http`+bearer (deploy).

**Fase 5 (deploy) — topologia atual: VM Always Free da OCI (ADR-011).** Ampere A1 aarch64 rodando
**Postgres+pgvector, MCP e Caddy** (`deploy/compose.yaml`); só o MCP exposto em
`https://agrodata.agilit.me`, `mcp_ro`, sem Postgres/Airflow públicos (ADR-008 continua valendo no
que decide *o que* expor). Infra em Terraform (`deploy/oci/`), runbook em `deploy/README.md`.
**A topologia anterior (Neon + Render) foi descartada por medição**, não por gosto:
`busca_metadados` carrega um MiniLM multilíngue e o processo chega a **621 MB** (amd64) / 743 MB
(arm64) — o free do Render dá 512 MB e o processo morre por **OOM**, derrubando o MCP inteiro na
primeira pergunta ao RAG. Domínio próprio ainda exigiria plano pago lá (Starter US$ 7 também tem
512 MB; o que serve é o Standard, US$ 25/mês).

**Decisões da VM que não são óbvias:** 1 OCPU/**4 GB** (não os 12 do teto) porque a Oracle recupera
instância Always Free ociosa por 7 dias quando CPU, rede **e** memória ficam <20% *simultaneamente*
— com 4 GB a barra é 800 MB, que o serviço ultrapassa; por isso também o modelo carrega **no start**
(`_carrega_embedder()` em `_run`), não na 1ª pergunta. **IP reservado** para o A record sobreviver a
recriação. `assign_public_ip=false` na VNIC (senão conflita com o reservado). O cloud-init precisa
abrir 80/443 **no iptables** da imagem Ubuntu da OCI — security list liberada não basta. Caddy
preserva o `Host` (upstream HTTP) e sobrescreve o `X-Forwarded-For`, o que torna o teto por IP
efetivo em vez de só dissuasivo.

**Endurecimento SecDevOps+FinOps (ADR-009/010/011, `docs/secdevops-finops.md`):** imagem non-root
(uid 10001 — criar usuário e caches `FASTEMBED_CACHE_PATH`+`HF_HOME` **antes** de baixar o modelo,
senão o build falha com "Permission denied" no xet); actions pinadas por SHA + Dependabot; job
`imagem-mcp` em **runner arm64** (`ubuntu-24.04-arm`, grátis em repo público) que prova `uid != 0`,
roda o `smoke_import.py` e o trivy, e só então **publica no GHCR** por SHA do commit — a VM puxa
essa tag fixa (publicar ≠ promover). Borda com `hmac.compare_digest` **em bytes** (com `str`, header
não-ASCII vira 500 em vez de 401); rate limit em memória com os dois tetos em lados opostos da auth
— 30/min por IP **antes** e 120/min global **depois** (senão um scanner nega o serviço a quem tem
token); requisição recusada não é contabilizada e o dicionário de IPs tem teto duro (2.000).
`statement_timeout` 15s + `CONNECTION LIMIT 20` no `mcp_ro` (`db/init/06-limites-mcp.sql`, também
no local: teto que só existe em produção ninguém testa).

**`MCP_ALLOWED_HOSTS` é obrigatória no modo http e o processo não sobe sem ela.** O SDK liga a
proteção contra DNS rebinding com `allowed_hosts=[]`, o que faz `/mcp` responder **421 a tudo**
enquanto `/healthz` (rota nossa, fora do middleware) segue 200 — serviço verde e inutilizável.
Roteiro que testa só `localhost` **não pega** isso: o `Host` bate por construção.

**SBOM (ADR-013):** o job `imagem-mcp` gera o CycloneDX da imagem varrida e, no `main`, atesta no
digest; `deploy/atualizar.sh` confere com `gh attestation verify` **antes** de mexer na VM e fixa o
digest em `MCP_IMAGEM`.

**Entrega (ADR-012):** Terraform só provisiona infra (**API key não exige OCI CLI**; só o método
Security Token exige). CI publica a imagem; promoção é `deploy/atualizar.sh <sha>` na VM, que move
o checkout para o **mesmo commit** da imagem e **verifica** (`/healthz`, 401 sem token e o handshake
contra o domínio real) antes de declarar sucesso. Sem Kubernetes/Argo CD/Jenkins: 2 nós no Always
Free consumiriam **97% da cota** (1.500 OCPU-h e 9.000 GB-h/mês, depois de a Oracle cortar o tier
pela metade em 15/06/2026 sem anúncio) contra 49% da VM única.

**Falta:** aplicar na OCI (terraform apply → DNS → passos 3-4 do runbook), verificar contra o
domínio real e taggear `v1.1.0`. V1 (`v1.0.0`) já publicada.

**Regras herdadas (valem para o próximo commit):** action nova no CI entra **pinada por SHA** com
`# vX` ao lado, nunca `@v4`. Dependência que o `server.py` importa direto entra pinada em
`mcp_server/requirements.txt` mesmo vindo transitiva do `mcp` (caso de `starlette`/`uvicorn`). A
imagem builda com contexto na **raiz**: `docker build -f mcp_server/Dockerfile -t agrodata-mcp:ci .`
(e `buildx --platform linux/arm64` para valer como prova do que roda na VM); o job `imagem-mcp` só
roda em PR e no `main`, então push de branch **não** prova non-root nem passa trivy.

## O que é o projeto

AgroData é a peça central de um **portfólio** (não um produto comercial): uma plataforma
open source que vai do dado público agro à decisão, com IA aterrada nos dados. Prova o fluxo
completo ETL → modelagem → BI → IA/RAG. Cada bloco é uma competência que o mercado reconhece.
Vocabulário de entrevista: é um **DW dimensional** (raw → mart, dimensões e fatos), não "big data".

## Regras invioláveis (anti-complexidade)

Estas regras existem para o projeto não inchar. Não as renegocie durante a execução.

1. **V1 de ponta a ponta primeiro.** Uma fonte, uma tabela, um gráfico, uma pergunta
   respondida pela IA. Só então adicionar.
2. **Toda ideia nova vai para `IDEIAS.md`, nunca direto para o código.** Só entra na V1 se
   sobreviver duas semanas na lista e a V1 já estiver publicada. Isso vale inclusive para
   arquiteturas de projetos de referência: copie a disciplina, nunca o stack.
3. **Pronto > perfeito.** Cada fase tem critério de pronto objetivo; atingiu, congela e passa.
4. **Se uma fase passar do dobro do prazo, corte escopo — não estique o prazo.**

## Stack fixa (não renegociar)

Python · Apache Airflow · PostgreSQL 16+ (com pgvector) · Metabase (dashboard, via Docker) ·
Claude API / Claude Code (agente) · **servidor MCP em Python com FastMCP** · Docker Compose ·
GitHub (código + docs, README com diagramas Mermaid).

**Explicitamente fora de escopo (ver `IDEIAS.md`; cada ausência vira ADR de "por que não"):**
Kafka, Spark, data lake, Kubernetes, Jenkins, AWS/Lambda/EventBridge, interface web própria,
multi-agente, memória longa, text-to-SQL livre, WAF, SIEM, cofre de segredos gerenciado, mTLS,
PostGIS/ML, streaming.

## Fontes de dados da V1 (três, e só três)

1. **IBGE / SIDRA** — API REST pública sem chave (`apisidra.ibge.gov.br`, tabelas da PAM). Recorte: RS, ~10 anos.
2. **Clima — Open-Meteo Historical** — gratuita, sem chave (`archive-api.open-meteo.com/v1/archive`, `daily=precipitation_sum`). **Citar a fonte no README (exigência da licença).**
3. **Preços agro** — rota principal IPEADATA (OData, sem chave); **validar o endpoint na Fase 0**. Fallback: CEPEA via XLS, com ADR registrando que nem toda fonte real é API limpa.

## Fases e critérios de "pronto"

Entregar por fase, com **tag + GitHub Release** ao concluir (versionamento semântico):

| Fase | Entrega | Pronto quando | Tag |
|---|---|---|---|
| 0 — Esqueleto | Repo + README + Docker Compose (Postgres+Airflow+Metabase) + `IDEIAS.md` na raiz | `docker compose up` sobe os 3 serviços; README explica em 10 linhas | v0.1.0 |
| 1 — Uma fonte ponta a ponta | 1 DAG (SIDRA) → `raw` → `mart` (dim: município/ano/cultura; fato: produção) + dashboard 2–3 gráficos | atualiza com 1 clique e o dashboard reflete; leigo entende | v0.2.0 |
| 2 — 3 fontes + 3 indicadores | DAGs de clima e preços; indicadores fechados em 3 (ver plano §Fase 2) | as 3 fontes atualizam pelo Airflow e os 3 indicadores contam a história | v0.3.0 |
| 3 — Servidor MCP | 3–5 ferramentas tipadas (FastMCP) sobre o mart; conecta no Claude Desktop | 10 perguntas de teste respondidas com os dados corretos do mart | v0.4.0 |
| 4 — Documentar e publicar | README completo, 3–5 ADRs, licença, post LinkedIn | um dev externo clona e roda; post no ar | **v1.0.0** |
| 5 (opcional) — Deploy público | MCP no ar (VM Always Free da OCI), endurecido e com custo controlado (ADR-008/009/010/011) | um terceiro consulta o `mart` pelo MCP autenticado em `agrodata.agilit.me`; `deploy/README.md` reconstrói do zero; promoção é manual (tag fixa no `deploy.env`) | v1.1.0 |

Os três indicadores da Fase 2 são fixos e seguem o fio **passado → impacto → decisão**:
chuva no ciclo × rendimento; receita estimada por hectare (cruza as 3 fontes — gráfico-vitrine);
sazonalidade do preço × calendário de colheita.

## Decisões de arquitetura a defender (viram ADRs em `docs/adr/`)

- **Ferramentas MCP tipadas com SQL controlado, não text-to-SQL livre** — confiabilidade e
  também controle preventivo de segurança (limita superfície de injeção de prompt).
- **RAG leve só onde serve** — pgvector sobre metadados/dicionário de dados (`busca_metadados`);
  o dado tabular vai por ferramenta tipada. "RAG onde serve, determinismo onde a precisão manda."
- **Compose + IaC (não Kubernetes)** para este porte; saber justificar a ausência é maturidade.

## Pilar de segurança (função Protect do NIST CSF)

Não é fase nova — são controles pequenos (20–40 linhas) distribuídos nas fases existentes.
**O entregável de verdade é o ADR, não a ferramenta.** Recorte honesto a declarar no README:
todas as fontes são dados públicos abertos, logo **não há dado pessoal/LGPD em escopo**.

- **Fase 0** — `.env` fora do git, `.env.example` versionado, `.gitignore` no 1º commit; imagens Docker com tag fixada (nunca `latest`), containers non-root. `ADR-001`.
- **Fase 1** — Menor privilégio no Postgres (o controle mais valioso): 3 papéis — Airflow escreve em `raw`+`mart`, Metabase lê só `mart`, MCP lê só as views que expõe; nada como superusuário. `ADR-002`.
- **Fase 2** — CI (GitHub Actions) com 3 verificações: varredura de segredo no histórico, análise estática Python, auditoria de dependências. `ADR-003`.
- **Fase 3** — MCP: consulta parametrizada sempre, limite de linhas por retorno, conexão só-leitura, log de qual ferramenta foi chamada com quais argumentos. `ADR-004`.
- **Fase 4** — Seção "Modelo de ameaças, versão curta" no README. `ADR-005`.

**Pronto quando:** os 5 ADRs existem, o CI falha de propósito num commit com segredo plantado,
e nenhum serviço conecta ao banco como superusuário.

## Automações Claude Code (`.claude/`)

- **Hook guardrail** (`PreToolUse` Edit|Write → `.claude/hooks/guardrail.sh`): bloqueia (exit 2,
  reconsiderar) duas coisas — (1) **anti-complexidade**: imports/dependências/serviços fora da
  stack fixa em `*.py`, manifests e `docker-compose` (Kafka, Spark, Kubernetes, AWS/boto3,
  LangChain, Mongo...); a mensagem manda registrar a ideia no `IDEIAS.md`. Não afeta `*.md`, então
  ADRs "por que não usei X" citam livremente. (2) **segredos**: edição de `.env`/`*.key`/`*.pem`/
  credenciais e vazamento de chave real (`sk-ant-…`, `AKIA…`, private key) em arquivo versionado.
  `.env.example` é liberado. Para liberar um caso legítimo, o humano ajusta o hook.
- **Skill `/novo-adr`** (user-only): cria um ADR curto e numerado em `docs/adr/` (risco → decisão
  → o que ficou de fora → função NIST CSF). `ADR-001`–`ADR-005` reservados ao pilar de segurança;
  arquitetura de `ADR-006` em diante (`006`–`012` já usados — o próximo é `ADR-013`).

## Segredos (ADR-001)

Segredos vivem **só em `.env` local**, que está no `.gitignore` e **nunca vai para o GitHub**.
O repositório versiona apenas `.env.example` (placeholders). Os papéis de banco de menor
privilégio (ADR-002) já estão parametrizados no `.env.example`. O hook guardrail reforça isso
automaticamente. Ao criar o repositório git na Fase 0, o `.gitignore` já deve estar no 1º commit.

## Idioma

Português brasileiro em UI, commits, documentação e comunicação. Commits pequenos e frequentes
(o histórico conta a história do projeto).
