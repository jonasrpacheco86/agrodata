"""Roda os dois braços sobre o mesmo conjunto de perguntas e calcula as métricas.

Braço A (RAG sobre os fatos): recupera top-k de `mart_eval.fatos_rag`. A métrica central é o
recall@k, que é o TETO de acurácia do braço: se a linha que contém a resposta não foi recuperada,
nenhum modelo de linguagem pode acertar o número, só adivinhar. Mede-se também a densidade de
distratores, isto é, quantos fatos do mesmo tipo mas de chave diferente vêm no contexto — é o
mecanismo pelo qual o erro silencioso acontece.

Braço B (ferramenta tipada): o roteamento é feito por `mart.dicionario_dados` (o mesmo RAG da tool
`busca_metadados`) e a resposta factual vem de SQL parametrizado. Mede-se a acurácia de roteamento;
a acurácia factual é verificada executando a consulta contra o gabarito.

Uso:
    MCP_DB_HOST=localhost AIRFLOW_DB_PASSWORD=... \
      python eval/avaliar.py eval/perguntas.json > eval/resultados.json
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time

import psycopg
from fastembed import TextEmbedding

MODELO = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
KS = (1, 3, 5, 10)
K_MAX = max(KS)
TOL = 1e-6  # tolerância de igualdade numérica


def _dsn() -> str:
    return (
        f"host={os.environ.get('MCP_DB_HOST', 'localhost')} "
        f"port={os.environ.get('MCP_DB_PORT', '5432')} "
        f"dbname={os.environ.get('MCP_DB_NAME', 'agrodata')} "
        f"user=airflow_rw password={os.environ['AIRFLOW_DB_PASSWORD']}"
    )


def _vec(emb) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in emb) + "]"


# ── Braço B: consultas determinísticas (o que a tool tipada executa) ─────────────
SQL_TOOL = {
    "rendimento": ("SELECT rendimento_medio_kg_ha FROM mart.vw_producao "
                   "WHERE municipio = %(municipio)s AND cultura = %(cultura)s AND ano = %(ano)s"),
    "producao":   ("SELECT quantidade_produzida_t FROM mart.vw_producao "
                   "WHERE municipio = %(municipio)s AND cultura = %(cultura)s AND ano = %(ano)s"),
    "area":       ("SELECT area_colhida_ha FROM mart.vw_producao "
                   "WHERE municipio = %(municipio)s AND cultura = %(cultura)s AND ano = %(ano)s"),
    "chuva_ciclo": ("SELECT chuva_ciclo_out_mar_mm FROM mart.vw_clima_safra "
                    "WHERE municipio = %(municipio)s AND ano_safra = %(ano)s"),
    "preco_saca": ("SELECT preco_rs_saca FROM mart.vw_preco_mensal "
                   "WHERE cultura = %(cultura)s AND ano = %(ano)s AND mes = %(mes)s"),
    "receita_ha": ("SELECT receita_ha_rs FROM mart.vw_receita_hectare "
                   "WHERE municipio = %(municipio)s AND cultura = %(cultura)s AND ano = %(ano)s"),
}


def braco_a(cur, emb, q: dict) -> dict:
    t0 = time.perf_counter()
    cur.execute(
        "SELECT tipo, chave, round((1 - (embedding <=> %s::vector))::numeric, 4) AS score "
        "FROM mart_eval.fatos_rag ORDER BY embedding <=> %s::vector LIMIT %s",
        (emb, emb, K_MAX),
    )
    linhas = cur.fetchall()
    ms = (time.perf_counter() - t0) * 1000

    posicao = None
    distratores = 0
    for i, (tipo, chave, _score) in enumerate(linhas, start=1):
        acerto = tipo == q["tipo"] and chave == q["chave"]
        if acerto and posicao is None:
            posicao = i
        if tipo == q["tipo"] and not acerto and i <= 5:
            distratores += 1
    return {"posicao": posicao, "distratores_top5": distratores, "ms": ms}


def braco_b(cur, emb, q: dict) -> dict:
    t0 = time.perf_counter()
    cur.execute(
        "SELECT objeto FROM mart.dicionario_dados ORDER BY embedding <=> %s::vector LIMIT %s",
        (emb, K_MAX),
    )
    objetos = [r[0] for r in cur.fetchall()]
    ms_rota = (time.perf_counter() - t0) * 1000

    rota_pos = objetos.index(q["objeto_esperado"]) + 1 if q["objeto_esperado"] in objetos else None

    # Executa a consulta tipada e confere contra o gabarito.
    t1 = time.perf_counter()
    cur.execute(SQL_TOOL[q["metrica"]], q["chave"])
    linha = cur.fetchone()
    ms_tool = (time.perf_counter() - t1) * 1000
    valor = float(linha[0]) if linha and linha[0] is not None else None
    exato = valor is not None and abs(valor - q["valor_esperado"]) <= TOL

    return {"rota_pos": rota_pos, "exato": exato, "ms": ms_rota + ms_tool}


def main() -> None:
    caminho = sys.argv[1] if len(sys.argv) > 1 else "eval/perguntas.json"
    perguntas = json.load(open(caminho, encoding="utf-8"))

    print(f"Carregando modelo {MODELO}...", file=sys.stderr)
    modelo = TextEmbedding(model_name=MODELO)
    vetores = [_vec(e) for e in modelo.embed([q["pergunta"] for q in perguntas])]

    a_res, b_res = [], []
    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        for q, v in zip(perguntas, vetores):
            a_res.append(braco_a(cur, v, q))
            b_res.append(braco_b(cur, v, q))

    n = len(perguntas)
    met = {
        "n_perguntas": n, "semente": 42, "modelo_embeddings": MODELO,
        "braco_a": {}, "braco_b": {},
    }

    for k in KS:
        met["braco_a"][f"recall@{k}"] = round(
            sum(1 for r in a_res if r["posicao"] and r["posicao"] <= k) / n, 4)
    rr = [1 / r["posicao"] if r["posicao"] else 0.0 for r in a_res]
    met["braco_a"]["mrr"] = round(sum(rr) / n, 4)
    met["braco_a"]["teto_de_acuracia"] = met["braco_a"]["recall@5"]
    met["braco_a"]["distratores_medios_top5"] = round(
        statistics.mean(r["distratores_top5"] for r in a_res), 2)
    met["braco_a"]["latencia_ms_mediana"] = round(statistics.median(r["ms"] for r in a_res), 1)

    for k in KS:
        met["braco_b"][f"roteamento@{k}"] = round(
            sum(1 for r in b_res if r["rota_pos"] and r["rota_pos"] <= k) / n, 4)
    met["braco_b"]["acuracia_exata"] = round(sum(1 for r in b_res if r["exato"]) / n, 4)
    met["braco_b"]["latencia_ms_mediana"] = round(statistics.median(r["ms"] for r in b_res), 1)

    # Recorte por tipo de pergunta — mostra onde o braço A degrada mais.
    por_tipo: dict[str, dict] = {}
    for q, a, b in zip(perguntas, a_res, b_res):
        d = por_tipo.setdefault(q["tipo"], {"n": 0, "a_recall5": 0, "b_exato": 0})
        d["n"] += 1
        d["a_recall5"] += 1 if a["posicao"] and a["posicao"] <= 5 else 0
        d["b_exato"] += 1 if b["exato"] else 0
    for t, d in por_tipo.items():
        d["a_recall5"] = round(d["a_recall5"] / d["n"], 4)
        d["b_exato"] = round(d["b_exato"] / d["n"], 4)
    met["por_tipo"] = por_tipo

    met["detalhe"] = [
        {"pergunta": q["pergunta"], "tipo": q["tipo"], "metrica": q["metrica"],
         "a_posicao": a["posicao"], "a_distratores_top5": a["distratores_top5"],
         "b_rota_pos": b["rota_pos"], "b_exato": b["exato"]}
        for q, a, b in zip(perguntas, a_res, b_res)
    ]

    print(json.dumps(met, ensure_ascii=False, indent=2))
    ba, bb = met["braco_a"], met["braco_b"]
    print(
        f"\nn={n}\n"
        f"Braço A (RAG nos fatos): recall@1={ba['recall@1']:.1%} recall@5={ba['recall@5']:.1%} "
        f"MRR={ba['mrr']:.3f} distratores_top5={ba['distratores_medios_top5']}\n"
        f"Braço B (tool tipada):   roteamento@1={bb['roteamento@1']:.1%} "
        f"acuracia_exata={bb['acuracia_exata']:.1%}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
