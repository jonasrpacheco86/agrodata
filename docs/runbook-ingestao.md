# Runbook — atualizar os dados do AgroData

O `deploy/README.md` cobre a **carga inicial**. Este documento cobre o depois: quando rodar cada
DAG, como, e como saber se funcionou.

Ele existe porque a ingestão é **manual e sem agenda**, por decisão registrada no
[ADR-011](adr/ADR-011-deploy-oci.md): as fontes publicam em cadência anual e mensal, e um cron
diário refetcharia dado idêntico quase todo dia. Processo manual sem procedimento escrito é
processo que não acontece — é o mesmo argumento que o ADR-009 usa para a rotação de segredos.

## Segurança de repetir

As três DAGs são **idempotentes e recortáveis**: cada uma apaga exatamente o intervalo que vai
repor, e nada além dele.

| DAG | O que o `DELETE` apaga |
|---|---|
| `ibge_sidra_producao` | `WHERE ano = %s`, dentro do laço de anos |
| `clima_openmeteo` | `WHERE cod_ibge = %s AND data BETWEEN <início> AND <fim>` |
| `precos_ipeadata` | `WHERE serie_cod = %s AND data >= <ano_inicio>-01-01` |

Rodar duas vezes com os mesmos parâmetros produz o mesmo resultado, e rodar um intervalo **menor**
atualiza só aquele intervalo, deixando o histórico anterior intacto. Não existe cenário em que
"rodar de novo por via das dúvidas" perca dado.

> Nem sempre foi assim: até 2026-07-30, `clima_openmeteo` apagava o município inteiro e
> `precos_ipeadata` a série inteira, então o parâmetro de ano recortava o que se buscava na API sem
> recortar o que se apagava no banco — e o estrago era silencioso, porque os `transform_*.sql` são
> upsert e o `mart` seguia exibindo os anos que o `raw` tinha perdido. Fica registrado porque é o
> tipo de armadilha que volta se alguém "simplificar" o `DELETE`.

**Ainda assim, uma ressalva sobre o `mart`:** os transforms são `ON CONFLICT DO UPDATE` puros, sem
remoção. Se uma fonte **retirar** um dado que já havia publicado, o `raw` reflete a retirada e o
`mart` mantém a linha órfã. Não é hipótese de laboratório — revisão de série histórica acontece.
Comparar as contagens da seção "como saber se funcionou" é o que detecta isso.

## Quando rodar

| DAG | Fonte | Publica | Quando rodar |
|---|---|---|---|
| `ibge_sidra_producao` | IBGE/SIDRA (PAM) | **anual**, com meses de defasagem | quando o IBGE divulgar a PAM do ano novo — é a única atualização que muda a história do dashboard |
| `precos_ipeadata` | IPEADATA (DERAL-PR) | **mensal** | quando quiser o mês fechado mais recente; trimestral basta para o demo |
| `clima_openmeteo` | Open-Meteo (arquivo) | diária, com dias de defasagem | junto com a PAM, para fechar o ciclo da safra nova |

Na prática são **duas janelas por ano**: a divulgação da PAM (que exige rodar as três) e um
refresh de preços quando interessar.

## Como rodar

A porta 5432 da VM não existe para a internet. Abra o túnel e deixe rodando em outro terminal. A porta
local é a **15432**, porque a 5432 desta máquina é do Postgres da stack local:

```bash
ssh -N -L 15432:localhost:5432 ubuntu@<ip_publico>
```

Com a stack local no ar (`docker compose up -d`), aponte a connection do DW para o túnel. Do
container do Airflow o túnel está no **host**, não no `localhost` do container:

```bash
export AIRFLOW_CONN_AGRODATA_DW="postgresql://airflow_rw:<senha>@host.docker.internal:15432/agrodata"
```

**Caso comum — refresh sem mudar a extensão.** Rode sem `-c`: cada DAG usa os defaults, que são a
extensão vigente do dataset. É o que você quer em 9 de 10 vezes.

```bash
for d in ibge_sidra_producao clima_openmeteo precos_ipeadata; do
  docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
    airflow dags test $d
done
```

**Ano novo da PAM — só o que mudou.** Como o `DELETE` acompanha o intervalo pedido, dá para rodar
o recorte estreito sem medo. Suponha que 2024 entrou:

```bash
# SIDRA: só o ano novo
docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
  airflow dags test ibge_sidra_producao -c '{"ano_inicio": 2024, "ano_fim": 2024}'

# Clima: o ciclo da safra 2024 começa em out/2023, então o recorte precisa dos dois anos
docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
  airflow dags test clima_openmeteo -c '{"ano_inicio": 2023, "ano_fim": 2024}'

# Preços: `ano_inicio` é o começo da janela reescrita — 2024 repõe de 2024 em diante e preserva o
# resto. Não desça abaixo de 2012: antes disso a série vem em moedas antigas (cruzeiro etc.).
docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
  airflow dags test precos_ipeadata -c '{"ano_inicio": 2024}'
```

Se a extensão vigente mudou de vez, **atualize os defaults** nas DAGs (`params={...}`) e commite:
assim o refresh sem `-c` já traz o ano novo, e a definição do dataset fica no código, não na
memória de quem rodou por último.

Se o dicionário de dados mudou (descrições novas de views/tools), reindexe os embeddings — este
roda como `airflow_rw`, direto pelo túnel:

```bash
MCP_DB_URL="postgresql://airflow_rw:<senha>@localhost:15432/agrodata" \
  python mcp_server/index_metadados.py
```

## Como saber se funcionou

A DAG terminar verde diz que ela rodou, não que o dado chegou. Confira o `mart`, que é o que o MCP
lê:

```bash
psql "postgresql://airflow_rw:<senha>@localhost:15432/agrodata" -c "
  SELECT 'producao' AS fato, max(ano)::text AS ate, count(*) FROM mart.fato_producao
  UNION ALL SELECT 'preco', max(ano)::text, count(*) FROM mart.fato_preco_mensal
  UNION ALL SELECT 'clima', max(ano_safra)::text, count(*) FROM mart.fato_clima_safra;"
```

O teste que vale mais que a contagem é o de ponta a ponta — perguntar ao MCP publicado, que é o
caminho que um terceiro usa:

```bash
curl -s -X POST https://agrodata.agilit.me/mcp \
  -H "Authorization: Bearer $MCP_AUTH_TOKEN" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
# depois, com o mcp-session-id devolvido, um tools/call em `producao` para o ano novo
```

## Se algo falhar

- **`FATAL: no pg_hba.conf entry` ou conexão recusada** — o túnel caiu. Ele não reconecta sozinho.
- **API pública fora do ar** (SIDRA, Open-Meteo, IPEADATA): não há o que fazer além de repetir mais
  tarde. Nenhuma das três tem SLA, e é por isso que o pilar 7 do
  [`secdevops-finops.md`](secdevops-finops.md) declara a dependência externa como limite conhecido.
- **Dado parcial** (a DAG gravou metade e caiu): rode de novo, com os mesmos parâmetros ou com o
  recorte que faltou. Os dois funcionam, e nenhum perde o que já estava lá.
- **`raw` e `mart` divergentes** (contagens que não batem): o `transform` é upsert e **não remove**
  órfãos, então isso aparece quando uma fonte retira um dado que já havia publicado. Apague as
  linhas órfãs no fato correspondente e rode a DAG de novo.
- **IPEADATA:** a API não suporta `contains()`/`$select`; o filtro é feito no cliente (ADR-006).
  Se a resposta vier vazia mas com HTTP 200, suspeite de mudança no formato da série, não da rede.
