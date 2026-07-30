# Runbook — atualizar os dados do AgroData

O `deploy/README.md` cobre a **carga inicial**. Este documento cobre o depois: quando rodar cada
DAG, como, e como saber se funcionou.

Ele existe porque a ingestão é **manual e sem agenda**, por decisão registrada no
[ADR-011](adr/ADR-011-deploy-oci.md): as fontes publicam em cadência anual e mensal, e um cron
diário refetcharia dado idêntico quase todo dia. Processo manual sem procedimento escrito é
processo que não acontece — é o mesmo argumento que o ADR-009 usa para a rotação de segredos.

## Leia isto antes de mexer nos parâmetros

As DAGs são idempotentes **para os mesmos parâmetros**: rodar duas vezes seguidas com a mesma
configuração produz o mesmo resultado. Mas elas não são *incrementais*, e a diferença morde:

| DAG | O que o `DELETE` apaga | Recorte menor é seguro? |
|---|---|---|
| `ibge_sidra_producao` | `WHERE ano = %s`, dentro do laço | **sim** — particionado por ano |
| `clima_openmeteo` | `WHERE cod_ibge = %s` | **não** — apaga *todos* os anos do município |
| `precos_ipeadata` | `WHERE serie_cod = %s` | **não** — apaga a série inteira |

Em duas das três, o parâmetro de ano recorta **o que se busca na API**, não **o que se apaga no
banco**. Rodar `clima_openmeteo` com `ano_inicio: 2023` deletaria 2012–2022 e repovoaria só 2023 em
diante. E o estrago seria silencioso: os `dags/sql/transform_*.sql` são `ON CONFLICT DO UPDATE`
puros, então o `mart` **manteria** as linhas antigas enquanto o `raw` as perdeu — as duas camadas
divergem sem erro nenhum, e você só descobre comparando contagens.

**Regra prática:** trate os parâmetros como a *definição da extensão do dataset*, não como um
filtro de execução. Só mexa neles para **ampliar** (ano novo entrando), e nesse caso rode com o
intervalo **completo**, do início histórico até o ano novo. Os defaults declarados nas DAGs são a
extensão vigente.

> Isto é uma aspereza do desenho, não uma regra da natureza — está anotado no `IDEIAS.md` como
> candidato a correção (alinhar o `DELETE` ao recorte pedido nas três DAGs).

## Quando rodar

| DAG | Fonte | Publica | Quando rodar |
|---|---|---|---|
| `ibge_sidra_producao` | IBGE/SIDRA (PAM) | **anual**, com meses de defasagem | quando o IBGE divulgar a PAM do ano novo — é a única atualização que muda a história do dashboard |
| `precos_ipeadata` | IPEADATA (DERAL-PR) | **mensal** | quando quiser o mês fechado mais recente; trimestral basta para o demo |
| `clima_openmeteo` | Open-Meteo (arquivo) | diária, com dias de defasagem | junto com a PAM, para fechar o ciclo da safra nova |

Na prática são **duas janelas por ano**: a divulgação da PAM (que exige rodar as três) e um
refresh de preços quando interessar.

## Como rodar

A porta 5432 da VM não existe para a internet. Abra o túnel e deixe rodando em outro terminal:

```bash
ssh -N -L 5432:localhost:5432 ubuntu@<ip_publico>
```

Com a stack local no ar (`docker compose up -d`), aponte a connection do DW para o túnel. Do
container do Airflow o túnel está no **host**, não no `localhost` do container:

```bash
export AIRFLOW_CONN_AGRODATA_DW="postgresql://airflow_rw:<senha>@host.docker.internal:5432/agrodata"
```

**Caso comum — refresh sem mudar a extensão.** Rode sem `-c`: cada DAG usa os defaults, que são a
extensão vigente do dataset. É o que você quer em 9 de 10 vezes.

```bash
for d in ibge_sidra_producao clima_openmeteo precos_ipeadata; do
  docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
    airflow dags test $d
done
```

**Ano novo da PAM — ampliando a extensão.** Aqui os parâmetros mudam, e o intervalo tem de ser o
**completo** (ver a seção acima sobre o que cada `DELETE` apaga). Suponha que 2024 entrou:

```bash
# SIDRA: só o ano novo bastaria (é particionado por ano), mas o intervalo completo é mais barato
# de raciocinar do que lembrar qual das três é a exceção.
docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
  airflow dags test ibge_sidra_producao -c '{"ano_inicio": 2013, "ano_fim": 2024}'

# Clima: intervalo completo, obrigatoriamente. 2012 existe para dar out–dez à safra 2013.
docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
  airflow dags test clima_openmeteo -c '{"ano_inicio": 2012, "ano_fim": 2024}'

# Preços: só aceita ano_inicio e busca daí até o presente — deixe em 2012. Antes disso a série
# vem em moedas antigas (cruzeiro etc.), e por isso o corte existe.
docker compose exec -T -e AIRFLOW_CONN_AGRODATA_DW="$AIRFLOW_CONN_AGRODATA_DW" airflow \
  airflow dags test precos_ipeadata
```

Se a extensão mudou de vez, **atualize os defaults** nas DAGs (`params={...}`) e commite: assim o
próximo refresh sem `-c` já traz o ano novo, e a definição do dataset fica no código, não na
memória de quem rodou.

Se o dicionário de dados mudou (descrições novas de views/tools), reindexe os embeddings — este
roda como `airflow_rw`, direto pelo túnel:

```bash
MCP_DB_URL="postgresql://airflow_rw:<senha>@localhost:5432/agrodata" \
  python mcp_server/index_metadados.py
```

## Como saber se funcionou

A DAG terminar verde diz que ela rodou, não que o dado chegou. Confira o `mart`, que é o que o MCP
lê:

```bash
psql "postgresql://airflow_rw:<senha>@localhost:5432/agrodata" -c "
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
- **Dado parcial** (a DAG gravou metade e caiu): rode de novo **com os mesmos parâmetros**. Não há
  estado sujo a limpar à mão — mas não aproveite para "rodar só o pedaço que faltou", que é
  exatamente o caminho que apaga o resto nas duas DAGs de full refresh.
- **`raw` e `mart` divergentes** (contagens que não batem depois de um parâmetro errado): rode a
  DAG de novo com o intervalo completo. O `transform` é upsert, então ele **não remove** linhas
  órfãs do `mart`; se sobrarem anos que não existem mais no `raw`, apague-os à mão no fato
  correspondente antes de reprocessar.
- **IPEADATA:** a API não suporta `contains()`/`$select`; o filtro é feito no cliente (ADR-006).
  Se a resposta vier vazia mas com HTTP 200, suspeite de mudança no formato da série, não da rede.
