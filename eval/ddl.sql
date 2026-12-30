-- AgroData — DDL da avaliação empírica (braço A: RAG sobre os fatos).
-- Schema separado de propósito: o experimento não toca o `mart` nem a superfície do MCP.
-- Criado COMO airflow_rw, no mesmo padrão de 03/04/05. Não concede nada a mcp_ro: o braço A
-- é artefato de pesquisa, não superfície de produção (ADR-004 segue valendo).
SET ROLE airflow_rw;

CREATE SCHEMA IF NOT EXISTS mart_eval;

-- Uma linha por fato serializado em linguagem natural, com o mesmo modelo de embeddings do
-- dicionário (MiniLM multilíngue, 384 dims) — a comparação entre braços exige modelo idêntico.
CREATE TABLE IF NOT EXISTS mart_eval.fatos_rag (
    id        serial PRIMARY KEY,
    tipo      text  NOT NULL,          -- producao | clima | preco | receita
    chave     jsonb NOT NULL,          -- identificador do fato (municipio, cultura, ano, mes...)
    texto     text  NOT NULL,          -- a serialização que o RAG recupera
    embedding vector(384)
);

CREATE INDEX IF NOT EXISTS ix_fatos_rag_tipo ON mart_eval.fatos_rag (tipo);

RESET ROLE;
