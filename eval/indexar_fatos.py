"""Braço A do experimento: serializa os fatos do `mart` em texto e indexa com pgvector.

É a arquitetura que o ADR-007 rejeita — construída aqui de boa-fé, com o mesmo modelo de
embeddings do braço B, para que a comparação meça a arquitetura e não a qualidade do modelo.

Uso:
    MCP_DB_HOST=localhost AIRFLOW_DB_PASSWORD=... python eval/indexar_fatos.py
"""
from __future__ import annotations

import json
import os
import sys

import psycopg
from fastembed import TextEmbedding

# Idêntico ao index_metadados.
MODELO = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
LOTE = 256

MESES = {
    1: "janeiro", 2: "fevereiro", 3: "março", 4: "abril", 5: "maio", 6: "junho",
    7: "julho", 8: "agosto", 9: "setembro", 10: "outubro", 11: "novembro", 12: "dezembro",
}


def _dsn() -> str:
    return (
        f"host={os.environ.get('MCP_DB_HOST', 'localhost')} "
        f"port={os.environ.get('MCP_DB_PORT', '5432')} "
        f"dbname={os.environ.get('MCP_DB_NAME', 'agrodata')} "
        f"user=airflow_rw password={os.environ['AIRFLOW_DB_PASSWORD']}"
    )


def _linhas(cur, sql: str) -> list[dict]:
    cur.execute(sql)
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def coletar(cur) -> list[tuple[str, dict, str]]:
    """Devolve (tipo, chave, texto) para cada fato do mart."""
    fatos: list[tuple[str, dict, str]] = []

    for r in _linhas(cur, """
        SELECT municipio, uf, cultura, ano, area_colhida_ha, quantidade_produzida_t,
               rendimento_medio_kg_ha
        FROM mart.vw_producao
    """):
        fatos.append((
            "producao",
            {"municipio": r["municipio"], "cultura": r["cultura"], "ano": r["ano"]},
            (f"Em {r['ano']}, no município de {r['municipio']} ({r['uf']}), a cultura "
             f"{r['cultura']} teve área colhida de {r['area_colhida_ha']} hectares, quantidade "
             f"produzida de {r['quantidade_produzida_t']} toneladas e rendimento médio de "
             f"{r['rendimento_medio_kg_ha']} kg por hectare."),
        ))

    for r in _linhas(cur, """
        SELECT municipio, ano_safra, chuva_ciclo_out_mar_mm, et0_ciclo_mm FROM mart.vw_clima_safra
    """):
        fatos.append((
            "clima",
            {"municipio": r["municipio"], "ano": r["ano_safra"]},
            (f"Na safra {r['ano_safra']}, no município de {r['municipio']}, a chuva acumulada no "
             f"ciclo de outubro a março foi de {r['chuva_ciclo_out_mar_mm']} milímetros e a "
             f"evapotranspiração do ciclo foi de {r['et0_ciclo_mm']} milímetros."),
        ))

    for r in _linhas(cur, """
        SELECT cultura, ano, mes, preco_rs_saca, kg_por_saca FROM mart.vw_preco_mensal
    """):
        fatos.append((
            "preco",
            {"cultura": r["cultura"], "ano": r["ano"], "mes": r["mes"]},
            (f"Em {MESES[r['mes']]} de {r['ano']}, o preço recebido pelo agricultor para "
             f"{r['cultura']} foi de {r['preco_rs_saca']} reais por saca de "
             f"{r['kg_por_saca']} quilos."),
        ))

    for r in _linhas(cur, """
        SELECT municipio, cultura, ano, rendimento_medio_kg_ha, preco_colheita_rs_saca,
               receita_ha_rs
        FROM mart.vw_receita_hectare
    """):
        fatos.append((
            "receita",
            {"municipio": r["municipio"], "cultura": r["cultura"], "ano": r["ano"]},
            (f"Em {r['ano']}, no município de {r['municipio']}, a cultura {r['cultura']} rendeu "
             f"{r['rendimento_medio_kg_ha']} kg por hectare a um preço de colheita de "
             f"{r['preco_colheita_rs_saca']} reais por saca, resultando em receita estimada de "
             f"{r['receita_ha_rs']} reais por hectare."),
        ))

    return fatos


def main() -> None:
    print(f"Carregando modelo {MODELO}...", file=sys.stderr)
    modelo = TextEmbedding(model_name=MODELO)

    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        fatos = coletar(cur)
        print(f"{len(fatos)} fatos coletados. Embedando em lotes de {LOTE}...", file=sys.stderr)
        cur.execute("DELETE FROM mart_eval.fatos_rag")
        for i in range(0, len(fatos), LOTE):
            lote = fatos[i:i + LOTE]
            vetores = list(modelo.embed([t for _, _, t in lote]))
            for (tipo, chave, texto), emb in zip(lote, vetores):
                vec = "[" + ",".join(f"{x:.6f}" for x in emb) + "]"
                cur.execute(
                    "INSERT INTO mart_eval.fatos_rag (tipo, chave, texto, embedding) "
                    "VALUES (%s, %s::jsonb, %s, %s::vector)",
                    (tipo, json.dumps(chave, ensure_ascii=False), texto, vec),
                )
            conn.commit()
            print(f"  {min(i + LOTE, len(fatos))}/{len(fatos)}", file=sys.stderr)
    print("Braço A indexado em mart_eval.fatos_rag.", file=sys.stderr)


if __name__ == "__main__":
    main()
