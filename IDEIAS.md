# IDEIAS.md — estacionamento de ideias do AgroData

> Regra: toda ideia nova entra AQUI, não no código. Se sobreviver duas semanas na lista e a V1 já estiver publicada, ela pode ser promovida a Issue. Nada daqui entra na V1.

## Fontes de dados
- Embrapa (dados de pesquisa, zoneamento agrícola)
- Mais estados além do RS
- NASA POWER / satélite (NDVI, índice de vegetação)

## Dados e análise
- Previsão/ML (safra, preço) — só depois do descritivo estar sólido
- Streaming/tempo quase real — sem caso de uso na V1
- Mapa geoespacial (PostGIS) nos dashboards
- CEPEA/RS (preços RS-específicos via XLS) — avaliar futuramente como alternativa ao proxy DERAL-PR usado na Fase 2 (ver ADR-006)

## IA
- Multi-agente / orquestração
- RAG documental (boletins Embrapa/CONAB como corpus)
- Scoring real de recomendação (lição do LocaAgro: nunca exibir percentual não calculado)

## Plataforma e infra
- Migrations idempotentes (alembic/sqitch) ou aplicar novo DDL com `psql -f` sem `down -v` — hoje cada fase recria o volume e apaga o Metabase/dashboards (dor recorrente nas fases 1–2). Com um passo de plano antes de aplicar, que lista as views e os dashboards afetados (raio de impacto). Ideia vinda do Open-ontologies, 21/12/2026
- Transform que remove órfãos — hoje os `dags/sql/transform_*.sql` são `ON CONFLICT DO UPDATE` puros, então dado retirado pela fonte some do `raw` e permanece no `mart` (detectável comparando contagens, ver `docs/runbook-ingestao.md`)
- ~~Kubernetes, Argo CD, Jenkins~~ — **resolvido: [ADR-012](docs/adr/ADR-012-entrega-e-orquestracao.md)**. Não é "complexo demais": 2 nós no Always Free consomem 97% da cota (a Oracle cortou o tier pela metade em 15/06/2026), Argo CD só entrega em K8s, e Jenkins seria mais um servidor para patchear
- Entrega pull-based (timer na VM lendo a tag fixada) — a mais segura das automatizadas, nenhuma credencial de entrada; hoje é peça a mais para um deploy manual de segundos (ADR-012)
- Pipeline GitHub → SSH para promover — só se a cadência de release mudar; hoje o custo é guardar credencial de produção em terceiro (ADR-012)
- Coroot/observabilidade avançada (3 containers, zero usuários — ADR "por que não")
- Interface web própria para o agente (o MCP + Claude Desktop é a interface da V1)
- App mobile

## Segurança
> Guarda-corpos do pilar de segurança: para este porte seriam teatro. Cada ausência é justificada por ADR (ver ADR-001 a ADR-005). Nada entra na V1.
- Cofre de segredos gerenciado (Vault, Secrets Manager, Doppler) — .env local basta (ADR-001)
- Assinatura de imagem com chave própria (cosign/Notary) — o SBOM atestado pelo GitHub cobre o caso (ADR-013)
- WAF (firewall de aplicação) — sem exposição pública de superfície web na V1
- SIEM / correlação de logs — 3 containers, zero usuários; log de chamada da ferramenta MCP basta (ADR-004)
- mTLS entre serviços — rede interna do Compose; desproporcional ao porte

## Produto
- Alertas por WhatsApp/e-mail (chuva anômala, preço fora do padrão)
- Multi-tenant / versão para cooperativas
