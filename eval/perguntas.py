"""Gera o conjunto de perguntas de avaliação e o gabarito, direto do `mart`.

O gabarito não é anotado à mão: cada pergunta nasce de uma linha real do mart, então a resposta
correta é o próprio valor da coluna. Isso elimina ambiguidade e custo de rotulagem.

Uso:
    MCP_DB_HOST=localhost AIRFLOW_DB_PASSWORD=... python eval/perguntas.py > eval/perguntas.json
"""
from __future__ import annotations

import json
import os
import random
import sys

import psycopg

SEMENTE = 42          # fixa para o experimento ser reproduzível
POR_TEMPLATE = 12     # perguntas sorteadas por template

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


def montar(cur, rng: random.Random) -> list[dict]:
    perguntas: list[dict] = []

    # ── Produção: três métricas distintas sobre a mesma linha ────────────────────
    prod = _linhas(cur, """
        SELECT municipio, cultura, ano, area_colhida_ha, quantidade_produzida_t,
               rendimento_medio_kg_ha
        FROM mart.vw_producao
        WHERE rendimento_medio_kg_ha IS NOT NULL AND quantidade_produzida_t IS NOT NULL
    """)
    for metrica, campo, unidade, molde in [
        ("rendimento", "rendimento_medio_kg_ha", "kg/ha",
         "Qual foi o rendimento médio de {cultura} em {municipio} em {ano}?"),
        ("producao", "quantidade_produzida_t", "t",
         "Quantas toneladas de {cultura} foram produzidas em {municipio} em {ano}?"),
        ("area", "area_colhida_ha", "ha",
         "Qual foi a área colhida de {cultura} em {municipio} em {ano}?"),
    ]:
        for r in rng.sample(prod, min(POR_TEMPLATE, len(prod))):
            cultura = r["cultura"].split(" (")[0].lower()
            perguntas.append({
                "pergunta": molde.format(cultura=cultura, municipio=r["municipio"], ano=r["ano"]),
                "tipo": "producao",
                "metrica": metrica,
                "objeto_esperado": "producao / vw_producao",
                "chave": {"municipio": r["municipio"], "cultura": r["cultura"], "ano": r["ano"]},
                "valor_esperado": float(r[campo]),
                "unidade": unidade,
            })

    # ── Clima ────────────────────────────────────────────────────────────────────
    clima = _linhas(cur, """
        SELECT municipio, ano_safra, chuva_ciclo_out_mar_mm
        FROM mart.vw_clima_safra WHERE chuva_ciclo_out_mar_mm IS NOT NULL
    """)
    for r in rng.sample(clima, min(POR_TEMPLATE, len(clima))):
        perguntas.append({
            "pergunta": f"Quanto choveu no ciclo da safra {r['ano_safra']} em {r['municipio']}?",
            "tipo": "clima",
            "metrica": "chuva_ciclo",
            "objeto_esperado": "chuva_no_ciclo / vw_clima_safra",
            "chave": {"municipio": r["municipio"], "ano": r["ano_safra"]},
            "valor_esperado": float(r["chuva_ciclo_out_mar_mm"]),
            "unidade": "mm",
        })

    # ── Preço ────────────────────────────────────────────────────────────────────
    preco = _linhas(cur, """
        SELECT cultura, ano, mes, preco_rs_saca
        FROM mart.vw_preco_mensal WHERE preco_rs_saca IS NOT NULL
    """)
    for r in rng.sample(preco, min(POR_TEMPLATE, len(preco))):
        cultura = r["cultura"].split(" (")[0].lower()
        perguntas.append({
            "pergunta": (f"Qual foi o preço da saca de {cultura} em "
                         f"{MESES[r['mes']]} de {r['ano']}?"),
            "tipo": "preco",
            "metrica": "preco_saca",
            "objeto_esperado": "preco / vw_preco_mensal",
            "chave": {"cultura": r["cultura"], "ano": r["ano"], "mes": r["mes"]},
            "valor_esperado": float(r["preco_rs_saca"]),
            "unidade": "R$/saca",
        })

    # ── Receita por hectare ──────────────────────────────────────────────────────
    rec = _linhas(cur, """
        SELECT municipio, cultura, ano, receita_ha_rs
        FROM mart.vw_receita_hectare WHERE receita_ha_rs IS NOT NULL
    """)
    for r in rng.sample(rec, min(POR_TEMPLATE, len(rec))):
        cultura = r["cultura"].split(" (")[0].lower()
        perguntas.append({
            "pergunta": (f"Qual foi a receita estimada por hectare de {cultura} em "
                         f"{r['municipio']} em {r['ano']}?"),
            "tipo": "receita",
            "metrica": "receita_ha",
            "objeto_esperado": "receita_por_hectare / vw_receita_hectare",
            "chave": {"municipio": r["municipio"], "cultura": r["cultura"], "ano": r["ano"]},
            "valor_esperado": float(r["receita_ha_rs"]),
            "unidade": "R$/ha",
        })

    return perguntas


def main() -> None:
    rng = random.Random(SEMENTE)
    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        perguntas = montar(cur, rng)
    print(json.dumps(perguntas, ensure_ascii=False, indent=2))
    print(f"{len(perguntas)} perguntas geradas (semente {SEMENTE}).", file=sys.stderr)


if __name__ == "__main__":
    main()
