-- AgroData — tetos do papel público `mcp_ro`, no servidor (ADR-004/ADR-009/ADR-011).
-- Roda no 1º init, depois dos DDL 03/04/05 que criam as views e concedem o SELECT.
-- Aplicado também no ambiente local de propósito: teto que só existe em produção é teto que
-- ninguém testa.
\connect agrodata

-- Teto de tempo por consulta, no servidor. O servidor MCP já manda um `SET LOCAL
-- statement_timeout` por transação; este vale mesmo que o cliente esqueça — os dois juntos,
-- nenhum dependendo do outro. Numa VM com 6 GB, uma consulta travada não é fatura, é RAM e CPU
-- que o Postgres deixa de ter para o resto.
ALTER ROLE mcp_ro SET statement_timeout = '15s';

-- Teto de conexões do papel exposto: limite de dano se o bearer vazar. 20, e não 5, porque o
-- `_query()` abre uma conexão por consulta e o FastMCP roda as tools em threadpool — 5
-- estrangularia o uso legítimo (`FATAL: too many connections for role`) muito antes de conter
-- abuso. Quem contém abuso é o rate limit da borda; este número é teto de dano, não de vazão.
ALTER ROLE mcp_ro CONNECTION LIMIT 20;
