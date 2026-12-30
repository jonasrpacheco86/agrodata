# eval/ — avaliação empírica do ADR-007

Mede a afirmação central do ADR-007 ("RAG onde serve, determinismo onde a precisão manda"),
que até aqui estava argumentada e não medida. Artefato de pesquisa: **não** faz parte da
superfície do MCP e não concede nada a `mcp_ro` (ADR-004 segue valendo).

## Desenho

Dois braços respondem ao **mesmo** conjunto de perguntas, com o **mesmo** modelo de embeddings,
de modo que a diferença medida seja de arquitetura e não de modelo.

| | Braço A | Braço B (atual) |
|---|---|---|
| Roteamento | não há | RAG nos metadados (`mart.dicionario_dados`) |
| Resposta factual | trecho recuperado por similaridade sobre os fatos serializados | SQL parametrizado na view |
| Falha típica | número plausível e errado | ferramenta errada, sem número |

**Por que não há modelo de linguagem no laço.** O braço A é medido por `recall@k`: se a linha que
contém a resposta não foi recuperada, nenhum modelo pode acertar o número, apenas adivinhar. O
`recall@k` é, portanto, o **teto de acurácia** do braço A, independente do modelo escolhido. A
alternativa (plugar um LLM) mediria o modelo junto com a arquitetura e tornaria o resultado não
reproduzível. Mede-se também a **densidade de distratores**: quantos fatos do mesmo tipo, mas de
chave diferente, entram no contexto. É o mecanismo do erro silencioso, porque o modelo recebe
vários números da mesma forma e precisa escolher.

O gabarito não é anotado à mão: cada pergunta nasce de uma linha real do `mart`, então a resposta
correta é o valor da própria coluna.

## Rodar

Pré-requisito: stack no ar, `mart` populado (fases 1 e 2) e a venv do `mcp_server` ativa.

```bash
export MCP_DB_HOST=localhost
export AIRFLOW_DB_PASSWORD=<senha do airflow_rw>

psql "host=$MCP_DB_HOST dbname=agrodata user=airflow_rw" -f eval/ddl.sql   # 1. schema do experimento
python eval/perguntas.py > eval/perguntas.json                             # 2. perguntas + gabarito
python eval/indexar_fatos.py                                               # 3. indexa o braço A
python eval/avaliar.py eval/perguntas.json > eval/resultados.json          # 4. mede
```

O resumo sai no `stderr`; o detalhe pergunta a pergunta fica no `resultados.json`.

## Reprodutibilidade

Semente fixa (42) na amostragem das perguntas; modelo de embeddings pinado e idêntico ao do
`index_metadados.py`; consultas do braço B são as mesmas que as tools executam. Rodar de novo
sobre o mesmo `mart` devolve os mesmos números.

## Limitações

O braço A é uma implementação de boa-fé, não a melhor possível: não há reordenação por
*cross-encoder*, nem particionamento por tipo de fato, nem serialização alternativa. Um braço A
mais elaborado elevaria o `recall@k`. O que o experimento sustenta é que a arquitetura de
recuperação por similaridade **não oferece garantia** de exatidão numérica, ao passo que a
consulta parametrizada oferece por construção. O tamanho do `mart` (porte pequeno, por decisão
do projeto) limita a generalização para acervos de outra ordem de grandeza.
