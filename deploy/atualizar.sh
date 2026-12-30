#!/usr/bin/env bash
# AgroData — promove uma versão nova do MCP na VM (ADR-012).
#
#   ./atualizar.sh <sha-do-commit>
#
# O <sha> é o mesmo que o CI usa para taggear a imagem no GHCR. Ele identifica **as duas metades ao
# mesmo tempo**: a imagem que vai rodar e o commit de onde saem o compose, o Caddyfile e os DDL.
# Fixar a tag sem mover o checkout deixaria binário de um commit e configuração de outro — duas
# fontes de verdade para a mesma versão.
#
# Publicar não é promover: o CI publica a cada merge no main, e nada muda na VM até alguém rodar
# isto. É a promoção deliberada do ADR-009, agora com verificação em vez de memória.
set -euo pipefail

REPO=${REPO:-/opt/agrodata/agrodata}
ENV_FILE=${ENV_FILE:-/opt/agrodata/deploy.env}
REGISTRO=${REGISTRO:-ghcr.io/jonasrpacheco86/agrodata-mcp}
REPO_GH=${REPO_GH:-jonasrpacheco86/agrodata}
COMPOSE_FILE=${COMPOSE_FILE:-$REPO/deploy/compose.yaml}
# URL_BASE existe para **ensaiar este script fora da VM**, onde não há Caddy nem TLS. Na VM deixe
# sem definir: o padrão aponta para o domínio público, que é o único alvo cuja verificação prova
# alguma coisa. Apontar isto para localhost e promover em produção validaria o alvo errado.
URL_BASE=${URL_BASE:-}

erro() { echo "ERRO: $*" >&2; exit 1; }

[ $# -eq 1 ] || erro "uso: $0 <sha-do-commit>"
sha=$1
# A atestação guarda o sha completo do commit, e a tag da imagem também: abreviado não casa.
[[ $sha =~ ^[0-9a-f]{40}$ ]] || erro "use o sha completo (40 caracteres), não '$sha'"
command -v gh >/dev/null || erro "gh não instalado: sem ele não há como conferir a atestação (ADR-013)"
[ -f "$ENV_FILE" ] || erro "não achei $ENV_FILE"
cd "$REPO" || erro "não achei o repositório em $REPO"

# Promoção não é hora de descobrir uma edição local esquecida: o checkout abaixo a perderia em
# silêncio, ou pararia no meio deixando a VM entre duas versões.
[ -z "$(git status --porcelain)" ] || erro "working tree suja em $REPO — resolva antes de promover"

anterior_sha=$(git rev-parse --short HEAD)
anterior_img=$(grep -E '^MCP_IMAGEM=' "$ENV_FILE" | cut -d= -f2- || true)

# shellcheck disable=SC1090
. "$ENV_FILE"
: "${MCP_DOMINIO:?MCP_DOMINIO não está em $ENV_FILE}"
: "${MCP_AUTH_TOKEN:?MCP_AUTH_TOKEN não está em $ENV_FILE}"
: "${GH_TOKEN:?GH_TOKEN não está em $ENV_FILE}"

compose() { docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"; }

# Imprime o caminho de volta em vez de reverter sozinho: este script é rodado por alguém que está
# olhando o terminal, e uma reversão automática esconderia a causa justamente na hora de descobri-la.
# O serviço fica na versão nova e quebrada até o operador decidir — que é a diferença entre um
# deploy interativo e um pipeline desassistido.
rollback() {
  cat >&2 <<EOF

Para voltar à versão anterior:
  cd $REPO && git checkout $anterior_sha
  sed -i 's|^MCP_IMAGEM=.*|MCP_IMAGEM=$anterior_img|' $ENV_FILE
  docker compose -f $COMPOSE_FILE --env-file $ENV_FILE up -d
EOF
  exit 1
}

# --- Conferência da atestação, ANTES de tocar em qualquer coisa (ADR-013). ---------------------
# Falhou aqui, a VM segue na versão anterior, inteira: checkout, env e containers não mudaram.
# Baixar a imagem não a executa. A tag serve só para achar o digest; daqui em diante vale o digest,
# porque conferir a tag e subir a tag depois não prova que são a mesma imagem.
echo "==> conferindo a atestação de $sha"
docker pull --quiet "$REGISTRO:$sha" >/dev/null || erro "não consegui baixar $REGISTRO:$sha — o CI publicou este commit? o pacote no GHCR está público?"
imagem=$(docker image inspect "$REGISTRO:$sha" --format '{{range .RepoDigests}}{{println .}}{{end}}' \
  | grep "^$REGISTRO@sha256:" | head -1 || true)
[ -n "$imagem" ] || erro "não consegui resolver o digest de $REGISTRO:$sha"
# Exige que o SBOM deste digest tenha sido assinado pelo ci.yml deste repositório, no main e neste
# commit. O env do comando leva o token só a ele: o compose não o recebe.
GH_TOKEN="$GH_TOKEN" gh attestation verify "oci://$imagem" \
  --repo "$REPO_GH" \
  --predicate-type https://cyclonedx.org/bom \
  --signer-workflow "$REPO_GH/.github/workflows/ci.yml" \
  --source-ref refs/heads/main \
  --source-digest "$sha" >/dev/null \
  || erro "atestação não confere para $imagem — nada foi alterado na VM"

echo "==> promovendo $anterior_sha -> $sha"
git fetch --quiet origin
git checkout --quiet "$sha" || erro "sha desconhecido: $sha (o CI já publicou este commit?)"

# O env fica FORA do repositório de propósito (ADR-001): o checkout acima não pode tocá-lo, e não
# há como um segredo entrar num commit por descuido.
sed -i "s|^MCP_IMAGEM=.*|MCP_IMAGEM=$imagem|" "$ENV_FILE"
grep -q "^MCP_IMAGEM=$imagem$" "$ENV_FILE" || erro "não consegui fixar MCP_IMAGEM em $ENV_FILE"

compose pull mcp || { echo "imagem $imagem não existe no registro?" >&2; rollback; }
compose up -d

# --- Verificação. Sem isto o script só "acha" que promoveu. -----------------------------------
url=${URL_BASE:-https://$MCP_DOMINIO}
codigo() { curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$@"; }

echo "==> esperando o serviço responder (o MCP carrega o modelo antes de abrir a porta)"
for _ in $(seq 1 30); do
  [ "$(codigo "$url/healthz")" = "200" ] && break
  sleep 2
done

c=$(codigo "$url/healthz")
[ "$c" = "200" ] || { echo "/healthz respondeu $c" >&2; rollback; }

c=$(codigo -X POST "$url/mcp")
[ "$c" = "401" ] || { echo "/mcp sem token respondeu $c (esperado 401)" >&2; rollback; }

# A checagem que importa. `/healthz` é rota nossa, fora do middleware do SDK, e responde 200 mesmo
# quando TODO acesso a /mcp está voltando 421 por Host não declarado — foi assim que um deploy
# quebrado passaria por saudável. Só o handshake completo, contra o domínio real, prova o serviço.
c=$(codigo -X POST "$url/mcp" \
  -H "Authorization: Bearer $MCP_AUTH_TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"atualizar.sh","version":"1"}}}')
if [ "$c" = "421" ]; then
  echo "handshake respondeu 421: o Host enviado a $url não bate com MCP_ALLOWED_HOSTS" >&2
  echo "(o compose preenche MCP_ALLOWED_HOSTS a partir de MCP_DOMINIO=$MCP_DOMINIO)" >&2
  rollback
elif [ "$c" != "200" ]; then
  echo "handshake respondeu $c (esperado 200)" >&2
  rollback
fi

echo "==> ok: $sha no ar em $url (anterior: $anterior_sha)"
