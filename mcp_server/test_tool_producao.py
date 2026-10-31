"""Testes da tool `producao`: o que o usuário digita vai em `params`, nunca no SQL (ADR-004).

Cobre a consulta montada, não o banco: `_query` é trocado por um capturador que guarda o SQL e
os parâmetros. O filtro opcional `ano` é o único ponto em que o texto do SQL varia.

    python -m pytest mcp_server/ -q
"""
from __future__ import annotations

import sys

import pytest
from test_borda import _carrega_server

# Módulos que `_carrega_server` troca por stub; a fixture devolve o estado anterior no teardown.
_STUBS = (
    "psycopg", "mcp", "mcp.server", "mcp.server.fastmcp", "mcp.server.transport_security",
    "server",
)


@pytest.fixture
def capturado(monkeypatch):
    """Módulo carregado com `_query` capturando (sql, params) em vez de ir ao banco."""
    # O import de server.py lê MCP_TRANSPORT: com `http` no shell, ele levantaria RuntimeError.
    monkeypatch.delenv("MCP_TRANSPORT", raising=False)
    antes = {k: sys.modules.get(k) for k in _STUBS}
    caminho = list(sys.path)
    srv = _carrega_server()
    chamadas: list[tuple[str, list]] = []

    def _query_fake(sql, params):
        chamadas.append((sql, list(params)))
        return []

    monkeypatch.setattr(srv, "_query", _query_fake)
    yield srv, chamadas
    for k, v in antes.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v
    sys.path[:] = caminho


def test_argumentos_vao_para_params_e_nao_para_o_sql(capturado):
    srv, chamadas = capturado
    srv.producao("Passo Fundo", "soja", 2020)
    sql, params = chamadas[0]
    assert params == ["%Passo Fundo%", "%soja%", 2020, srv.LIMITE]
    assert "Passo Fundo" not in sql
    assert "soja" not in sql
    assert "2020" not in sql


@pytest.mark.parametrize("ano", [None, 2020])
def test_sql_termina_no_teto_de_linhas(capturado, ano):
    srv, chamadas = capturado
    srv.producao("Passo Fundo", "soja", ano)
    sql, params = chamadas[0]
    assert sql.endswith("LIMIT %s")
    assert params[-1] == srv.LIMITE


@pytest.mark.parametrize("ano", [None, 2020])
def test_cada_placeholder_tem_um_parametro(capturado, ano):
    srv, chamadas = capturado
    srv.producao("Passo Fundo", "soja", ano)
    sql, params = chamadas[0]
    assert sql.count("%s") == len(params)


def test_ano_omitido_nao_filtra_por_ano(capturado):
    srv, chamadas = capturado
    srv.producao("Passo Fundo", "soja")
    sql, params = chamadas[0]
    assert "ano = %s" not in sql
    assert params == ["%Passo Fundo%", "%soja%", srv.LIMITE]


def test_ano_informado_entra_como_filtro(capturado):
    srv, chamadas = capturado
    srv.producao("Passo Fundo", "soja", 2020)
    sql, _ = chamadas[0]
    assert " AND ano = %s" in sql


def test_ano_zero_ainda_filtra(capturado):
    """O código testa `is not None`, não verdade: ano 0 não pode cair no caminho sem filtro."""
    srv, chamadas = capturado
    srv.producao("Passo Fundo", "soja", 0)
    sql, params = chamadas[0]
    assert " AND ano = %s" in sql
    assert params == ["%Passo Fundo%", "%soja%", 0, srv.LIMITE]


def test_aspas_e_porcento_vao_intactos_para_params(capturado):
    """Comportamento atual: o `%` digitado não é escapado e vira curinga do ILIKE."""
    srv, chamadas = capturado
    srv.producao("D'Oeste", "50% soja")
    sql, params = chamadas[0]
    assert params[:2] == ["%D'Oeste%", "%50% soja%"]
    assert "D'Oeste" not in sql
    assert "50% soja" not in sql
