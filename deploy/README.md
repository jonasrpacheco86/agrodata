# Deploy — demo público na OCI (VM Always Free)

Uma VM Ampere A1 do Always Free da Oracle roda **Postgres (com pgvector) + servidor MCP + Caddy**.
Só o MCP é exposto, em `https://agrodata.agilit.me`, com bearer token e conexão `mcp_ro`
(só-leitura) — ver [ADR-008](../docs/adr/ADR-008-exposicao-publica.md) e
[ADR-011](../docs/adr/ADR-011-deploy-oci.md). Airflow e Metabase **não** vão ao ar: a ingestão roda
local e escreve por túnel SSH; o dashboard continua como prints no README.

```
Local (você)                              VM Ampere A1 (Always Free)
DAGs (Airflow) ──túnel SSH──────────────▶ Postgres + pgvector  (sem porta pública)
index_metadados.py ──túnel SSH──────────▶        ▲ mcp_ro (só-leitura)
                                                 │ rede interna do compose
Internet ──443──▶ Caddy (TLS automático) ────────┴─▶ servidor MCP (bearer)
```

## 1. Provisionar a infraestrutura (Terraform)

```bash
cd deploy/oci
cp terraform.tfvars.example terraform.tfvars   # preencha; o .tfvars está no .gitignore
terraform init
terraform apply
```
Anote a saída `ip_publico`.

> **Ampere A1 vive em falta de capacidade.** Se o apply falhar com `Out of host capacity`, não é
> erro de configuração: tente outra região/AD ou repita mais tarde.

**DNS:** crie um **A record** de `agrodata.agilit.me` para o `ip_publico`. Subdomínio com A record
direto — nada de CNAME intermediário, que atrapalharia a emissão do certificado. Espere propagar
(`dig +short agrodata.agilit.me`) **antes** de subir o Caddy: ele pede o certificado no start e o
Let's Encrypt limita tentativas falhas.

## 2. Publicar a imagem

O CI publica no GHCR, no `main`, **depois** de non-root + smoke + trivy — o artefato que roda é o
que foi varrido (ADR-009) — e atesta o SBOM dele no digest publicado ([ADR-013](../docs/adr/ADR-013-sbom-atestado.md)). Pegue a tag do job `imagem-mcp`:
`ghcr.io/<owner>/agrodata-mcp:<sha>`. Publicar não é promover: a VM só muda de versão quando você
fixa o digest novo no passo seguinte.

**Só depois do primeiro push:** o pacote nasce **privado** no GHCR, mesmo com o repositório público. Torne-o
público em *Package settings → Change visibility*; sem isso, o `docker pull` da VM falha. O `GH_TOKEN` do
passo 3 não resolve: ele serve à conferência da atestação, não ao login no registro.

## 3. Subir a aplicação

```bash
ssh ubuntu@<ip_publico>
git clone https://github.com/jonasrpacheco86/agrodata.git /opt/agrodata/agrodata
cd /opt/agrodata/agrodata
```

Crie `/opt/agrodata/deploy.env` (fora do repositório clonado, para não haver chance de commitá-lo). Ele
guarda todas as senhas e os dois tokens, então nasce legível só por você:

```bash
install -m 600 /dev/null /opt/agrodata/deploy.env   # antes de escrever qualquer segredo
stat -c '%a %U' /opt/agrodata/deploy.env             # 600 ubuntu
```

```bash
POSTGRES_USER=agrodata
POSTGRES_PASSWORD=<forte>
POSTGRES_DB=agrodata
AIRFLOW_DB_PASSWORD=<forte>       # papel airflow_rw, usado pela ingestão via túnel
METABASE_DB_PASSWORD=<forte>      # papel criado e não usado; mantém o db/init idêntico ao local
MCP_DB_PASSWORD=<forte>           # papel mcp_ro
MCP_IMAGEM=ghcr.io/<owner>/agrodata-mcp@sha256:<digest>   # o digest conferido abaixo, não a tag
MCP_DOMINIO=agrodata.agilit.me
MCP_AUTH_TOKEN=<openssl rand -hex 32>
GH_TOKEN=<token do GitHub, só leitura de repositório público>   # confere a atestação (ADR-013)
```
O `GH_TOKEN` é um *fine-grained token* com acesso "Public repositories (read-only)", sem nenhuma
permissão extra. O compose não o repassa a nenhum container.

VM criada antes do ADR-013 não tem o `gh`: instale-o à mão, com as linhas do `deploy/oci/cloud-init.yaml`.
**Não use `terraform apply` para isso:** o cloud-init só roda na criação, e mudar o `user_data` pode levar
o Terraform a recriar a instância, com o banco dentro. Leia o `terraform plan` antes.

Senhas **URL-safe** (sem `@ : / ? #`): elas viram parte de URIs de conexão.

Na primeira subida não há versão anterior, então o `atualizar.sh` ainda não serve: confira a atestação à
mão e grave em `MCP_IMAGEM` o digest que passou.

```bash
docker pull ghcr.io/<owner>/agrodata-mcp:<sha>          # imprime "Digest: sha256:..."
GH_TOKEN=<token> gh attestation verify oci://ghcr.io/<owner>/agrodata-mcp@sha256:<digest> \
  --repo <owner>/agrodata --predicate-type https://cyclonedx.org/bom \
  --signer-workflow <owner>/agrodata/.github/workflows/ci.yml \
  --source-ref refs/heads/main --source-digest <sha>
```

```bash
docker compose -f deploy/compose.yaml --env-file /opt/agrodata/deploy.env up -d
docker compose -f deploy/compose.yaml --env-file /opt/agrodata/deploy.env logs -f caddy
```
O MCP demora alguns segundos a mais para abrir a porta: ele carrega o modelo de embeddings **antes**
de escutar, de propósito (ver `_run` em `mcp_server/server.py`).

### Promover uma versão nova (depois da primeira vez)

```bash
sudo install -m 755 deploy/atualizar.sh /opt/agrodata/atualizar.sh   # uma vez
/opt/agrodata/atualizar.sh <sha-do-commit>
```

Use o sha completo. Antes de mexer em qualquer coisa, o script baixa a imagem, resolve o digest e
confere a atestação do SBOM com `gh attestation verify`; se não conferir, sai com erro e a VM fica
como estava. Só então fixa o **digest** em `MCP_IMAGEM`.

O `<sha>` identifica as duas metades ao mesmo tempo: a imagem no GHCR **e** o commit de onde saem o
compose, o `Caddyfile` e os DDL — o script move o checkout junto, para nunca haver binário de uma
versão com configuração de outra. Ele sobe e **verifica** (`/healthz`, 401 sem token e o handshake
contra o domínio real); se falhar, imprime o comando de rollback e sai com erro, sem reverter
sozinho — quem está no terminal decide. Ver [ADR-012](../docs/adr/ADR-012-entrega-e-orquestracao.md).

## 4. Carregar os dados (Airflow local → VM)

Esta seção é a **carga inicial**. Para as atualizações seguintes — quando rodar cada DAG, com que
recorte e como conferir que o dado chegou — o procedimento está em
[`docs/runbook-ingestao.md`](../docs/runbook-ingestao.md).

A 5432 só escuta no loopback da VM, não na internet. Abra o túnel e rode as DAGs apontando para ele. A
porta local é a **15432**, porque a 5432 desta máquina é do Postgres da stack local:

```bash
ssh -N -L 15432:localhost:5432 ubuntu@<ip_publico>   # deixe rodando em outro terminal
```
```bash
export AIRFLOW_CONN_AGRODATA_DW="postgresql://airflow_rw:<senha>@host.docker.internal:15432/agrodata"
for d in ibge_sidra_producao clima_openmeteo precos_ipeadata; do
  docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
    airflow dags test $d
done
MCP_DB_URL="postgresql://airflow_rw:<senha>@localhost:15432/agrodata" \
  python mcp_server/index_metadados.py
```

## 5. Validar

```bash
URL=https://agrodata.agilit.me
curl -s -o /dev/null -w '%{http_code}\n' $URL/healthz                      # 200, certificado válido
curl -s -o /dev/null -w '%{http_code}\n' -X POST $URL/mcp                  # 401 (sem token)
# handshake: 200 — e NUNCA 421. Um 421 aqui é MCP_DOMINIO diferente do Host que chega;
# repare que o /healthz acima responde 200 de qualquer jeito, então é ESTA linha que prova o deploy:
curl -s -o /dev/null -w '%{http_code}\n' -X POST $URL/mcp \
  -H "Authorization: Bearer $MCP_AUTH_TOKEN" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
# Host fora da lista: 421
curl -s -o /dev/null -w '%{http_code}\n' -X POST $URL/mcp \
  -H 'Host: exemplo.invalido' -H "Authorization: Bearer $MCP_AUTH_TOKEN"   # 421
# Postgres não existe para a internet:
nc -zv -w 5 agrodata.agilit.me 5432                                        # recusado/timeout
```

Para exercitar as ferramentas, use o **MCP Inspector** apontando para `$URL/mcp` com o header
`Authorization: Bearer <MCP_AUTH_TOKEN>` (o conector nativo do Claude Desktop espera OAuth — ADR-008).

## 6. Backup

```bash
sudo install -m 755 deploy/backup-pg.sh /opt/agrodata/backup-pg.sh
sudo cp deploy/agrodata-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now agrodata-backup.timer
sudo systemctl start agrodata-backup.service && journalctl -u agrodata-backup -n 20
```

**O dump é conveniência, não é o plano de recuperação.** Todo o `mart` é derivado de três fontes
públicas por DAGs idempotentes, e os embeddings saem do `index_metadados.py`: a recuperação de
verdade é **reingerir** (passo 4), e ela é testada de graça porque é o mesmo caminho da carga
inicial. Restaurar:

```bash
gunzip -c /opt/agrodata/backups/agrodata-<data>.sql.gz | \
  docker compose -f deploy/compose.yaml --env-file /opt/agrodata/deploy.env exec -T postgres \
  psql -U agrodata -d agrodata
```

## Verificação dos controles

Prova local, sem depender da OCI (a imagem `agrodata-mcp:test` precisa ser **arm64** para valer
como prova do que roda na VM — `docker buildx build --platform linux/arm64`):

```bash
docker run --rm agrodata-mcp:test id -u                    # != 0 (non-root, ADR-009)
docker run --rm --network none -e MCP_ALLOWED_HOSTS=localhost agrodata-mcp:test \
  python mcp_server/smoke_import.py                        # importa com o SDK real, 5 tools
docker run --rm --network none agrodata-mcp:test python -c \
  "from fastembed import TextEmbedding; TextEmbedding(model_name='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')"
# sem rede e sem erro = o modelo está no cache da imagem, não é baixado no start
docker run --rm -e MCP_AUTH_TOKEN=teste123 agrodata-mcp:test || echo "^ esperado: exige a lista de hosts"

docker run -d --rm --name mcp-test -p 8123:8000 -e MCP_ALLOWED_HOSTS='localhost:*' \
  -e MCP_AUTH_TOKEN=teste123 -e MCP_DB_URL="postgresql://mcp_ro:...@127.0.0.1/agrodata" agrodata-mcp:test
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8123/healthz          # 200 (sem token)
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://localhost:8123/mcp      # 401
# header não-ASCII: 401 também, nunca 500 (o bearer é comparado em bytes)
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://localhost:8123/mcp \
  -H "$(printf 'Authorization: Bearer \xff')"                                   # 401
# Host fora da lista: 421 — e o /healthz acima continua 200, que é por que health check verde
# não prova deploy (testar só contra localhost não pega esta falha):
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://localhost:8123/mcp \
  -H 'Host: exemplo.invalido' -H 'Authorization: Bearer teste123'               # 421
# teto por IP (30/min) barra a enxurrada anônima; o 429 não realimenta a janela:
for i in $(seq 1 40); do curl -s -o /dev/null -w '%{http_code} ' \
  -X POST http://localhost:8123/mcp; done                                       # 401×30, depois 429
# e o teto global é só do tráfego autenticado — depois da rajada, quem tem token é atendido:
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://localhost:8123/mcp \
  -H 'Authorization: Bearer teste123' -H 'X-Forwarded-For: 203.0.113.9'         # != 429
docker stop mcp-test
```
O job `imagem-mcp` do CI repete non-root, smoke, trivy e a geração do SBOM **em runner arm64** a cada PR; o job
`testes-borda` verifica os invariantes do rate limit e do bearer a cada push, com stubs.

## Rotação de segredos

| Segredo | Como trocar | Impacto |
|---|---|---|
| `MCP_AUTH_TOKEN` | gerar novo, atualizar `deploy.env`, `docker compose up -d mcp` | quem usava o antigo passa a receber 401 |
| `GH_TOKEN` | revogar no GitHub, gerar outro igual, atualizar `deploy.env` | nenhum no serviço; sem ele não há promoção |
| senha de `mcp_ro` | `ALTER ROLE mcp_ro PASSWORD '...'` → atualizar `deploy.env` → subir o mcp | segundos de erro de conexão |
| senha de `airflow_rw` | `ALTER ROLE airflow_rw PASSWORD '...'` → atualizar a connection local | nenhum (a ingestão é sob demanda) |
| chave SSH | `terraform apply` com a nova `ssh_public_key` | recria a VM — o IP reservado permanece |

Nenhum deles aparece em log ou em arquivo versionado (ADR-001).

## O que muda por ser uma VM (e não uma PaaS)

- **Patch do SO é nosso.** O cloud-init liga `unattended-upgrades` para as atualizações de
  segurança; reinícios de kernel continuam manuais (`sudo reboot`, o compose sobe sozinho).
- **A instância pode ser recuperada.** A Oracle pode terminar instância Always Free ociosa por 7
  dias seguidos quando CPU, rede **e** memória ficam abaixo de 20% ao mesmo tempo. O sizing em
  4 GB e o modelo residente atacam o critério de memória, mas não há garantia — se acontecer,
  `terraform apply` recria e o **IP reservado** mantém o DNS válido. Depois, passos 3 e 4.
- **Nada hiberna.** Não há cold start como no free tier de PaaS; em compensação a VM está sempre
  de pé e sempre sendo alvo — daí SSH restrito por faixa e só 80/443 abertos.
