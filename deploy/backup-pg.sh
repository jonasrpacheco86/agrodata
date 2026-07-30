#!/usr/bin/env bash
# Dump do DW da VM, com retenção simples. Instalado pelo runbook em /opt/agrodata/.
#
# Leia isto antes de confiar no arquivo: **este backup é conveniência, não é o plano de
# recuperação.** Todo o conteúdo do `mart` é derivado de três fontes públicas (IBGE/SIDRA,
# Open-Meteo, IPEADATA) por DAGs idempotentes, e os embeddings saem do `index_metadados.py`. A
# recuperação de verdade é **reingerir**, e ela é testada de graça porque é o mesmo caminho usado
# para carregar a VM na primeira vez. O dump só evita esperar a reingestão.
#
# Consequência assumida: o arquivo fica no mesmo disco da VM. Isso protege contra "derrubei uma
# tabela", não contra perder a instância — e não precisa proteger, porque o dado é reprodutível.
set -euo pipefail

DESTINO=${DESTINO:-/opt/agrodata/backups}
RETER_DIAS=${RETER_DIAS:-14}
COMPOSE=${COMPOSE:-/opt/agrodata/agrodata/deploy/compose.yaml}
ENV_FILE=${ENV_FILE:-/opt/agrodata/deploy.env}

mkdir -p "$DESTINO"
arquivo="$DESTINO/agrodata-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"

# `pg_dump` de dentro do container: o Postgres não tem porta publicada (ADR-008), então não há
# como alcançá-lo do host a não ser assim.
docker compose -f "$COMPOSE" --env-file "$ENV_FILE" exec -T postgres \
  pg_dump -U "${POSTGRES_USER:-agrodata}" -d "${POSTGRES_DB:-agrodata}" \
  | gzip -9 > "$arquivo"

# Dump vazio é pior que dump nenhum: passa despercebido até a hora do restore.
if [ ! -s "$arquivo" ]; then
  echo "backup vazio, removendo: $arquivo" >&2
  rm -f "$arquivo"
  exit 1
fi

find "$DESTINO" -name 'agrodata-*.sql.gz' -mtime "+$RETER_DIAS" -delete
echo "backup ok: $arquivo ($(du -h "$arquivo" | cut -f1))"
