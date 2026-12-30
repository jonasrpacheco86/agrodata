"""Smoke do artefato publicado: importa o `server.py` com o SDK `mcp` **real** e confere as tools.

Existe por causa de um ponto cego do CI. O job `testes-borda` troca `mcp` e `psycopg` por stubs — de
propósito, para custar segundos e rodar em todo push — e o job da imagem construía o artefato sem
nunca carregar o módulo. Resultado: um bump de dependência que impede o `server.py` de sequer
importar passava com **todos os checks verdes** (foi o caso do `mcp` 2.0.0, que removeu o módulo
`mcp.server.fastmcp`). Um CI que aprova um serviço quebrado ensina a ignorar o CI.

O import **é** o teste; a contagem de tools é o que separa "importou" de "continua entregando o que
promete", já que uma mudança de assinatura no decorador silenciaria as ferramentas sem erro nenhum.
`fastembed` não é carregado: em `busca_metadados` o import é tardio, então isto roda em segundos
dentro da imagem já construída.

    docker run --rm --network none -e MCP_ALLOWED_HOSTS=localhost agrodata-mcp:ci \
        python mcp_server/smoke_import.py
"""
from __future__ import annotations

import asyncio
import sys

import server  # noqa: F401 — falhar aqui é o objetivo: SDK fora do contrato que o servidor assume

ESPERADAS = {"producao", "chuva_no_ciclo", "preco", "receita_por_hectare", "busca_metadados"}

registradas = {t.name for t in asyncio.run(server.mcp.list_tools())}
if registradas != ESPERADAS:
    print(
        f"tools registradas {sorted(registradas)} != esperadas {sorted(ESPERADAS)}",
        file=sys.stderr,
    )
    raise SystemExit(1)
print(f"ok: {len(registradas)} tools — {', '.join(sorted(registradas))}")
