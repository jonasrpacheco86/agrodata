# ADR-008: exposição pública do demo (só MCP, autenticado)

- **Status**: aceito; **topologia superada pelo [ADR-011](ADR-011-deploy-oci.md)** (2026-07-29)
- **Data**: 2026-07-27
- **Fase**: 5
- **Função NIST CSF**: Protect

> **Leia junto com o ADR-011.** A escolha de *onde* hospedar (Neon + Render) não sobreviveu à
> medição: o RAG não cabia nos 512 MB do free tier e o domínio próprio exigia plano pago. O que
> sobrevive inteiro é o que este ADR decide de fato — **expor só o MCP, autenticado, só-leitura,
> sem SQL arbitrário, sem banco nem orquestrador na internet**. Esses princípios foram aplicados
> igualmente na VM da OCI; o que mudou foi o endereço.

## Contexto e risco
O demo ao vivo do portfólio expõe partes do sistema à internet. Cada serviço público é superfície de
ataque. A tentação seria subir tudo (Postgres, Airflow, Metabase, MCP) numa VM com subdomínios — o que
contradiz o pilar de segurança do próprio projeto (ADR-001/002/004). Some-se a isso a restrição de
custo: sem nuvem paga, e as VMs "always free" de GCP/AWS/Azure (~1 GB) não comportam o stack.

## Decisão
Topologia mínima e sem cartão: **Postgres gerenciado na Neon** (com `pgvector`) + **servidor MCP no
Render** (HTTPS gerenciado). Exposto **apenas o MCP**, e assim:
- **Bearer token** obrigatório (`MCP_AUTH_TOKEN`); rota `/healthz` é a única sem auth.
- Conexão **`mcp_ro`** (só-leitura, só as views + dicionário) — herda o menor privilégio do ADR-002.
- Sem text-to-SQL, consulta parametrizada, `LIMIT` por retorno (ADR-004 intacto).
- **Postgres e Airflow não são expostos**: a ingestão roda local e escreve na Neon; nada de porta de
  banco ou orquestrador na internet. Metabase fica como prints no README.

## O que ficou de fora (e por quê)
**Postgres da própria Render**, que evitaria o segundo provedor: descartado porque o banco free deles
**expira 30 dias após a criação** — 14 dias de carência e depois a Render exclui a base com os dados
(1 GB, um por workspace, sem backup). Um demo de portfólio precisa ficar de pé por meses sem
manutenção; um banco com data de autodestruição transforma "mostrar o projeto numa entrevista" em
"torcer para não ter passado do prazo". Vale registrar que **não** é limitação técnica: a Render
suporta `pgvector`, então o RAG rodaria lá. O critério é tempo de vida, não capacidade. A Neon cobra
esse mesmo espaço em outra moeda — 0,5 GB e 100 CU-hours/mês — e tem a **sua própria** política de
exclusão, que é diferente e mais branda: não expira por idade, mas projetos free **inativos por 90
dias** passam a ser excluídos (anunciado para 2026-10-05). Ou seja: um banco que morre no
calendário contra um que morre por abandono. Para um demo que é exercitado de vez em quando, o
segundo é administrável; o primeiro, não.
**VM própria + Caddy + Terraform/Ansible** (o plano original na Oracle): a Oracle travou no cadastro e
as outras nuvens não têm VM grátis grande o suficiente — a topologia gerenciada (Neon+Render) entrega
o mesmo demo sem VM para manter. Vai para o `IDEIAS.md` como evolução. **OAuth 2.1 no MCP**: o padrão
completo é pesado para um demo; o bearer basta e é demonstrável via **MCP Inspector**. Ressalva honesta:
o conector remoto do Claude Desktop espera OAuth, então o Inspector (com header bearer) é o caminho do
demo; OAuth fica como evolução.

## Consequências
A superfície pública é uma só (o MCP), autenticada, só-leitura, sem SQL arbitrário — o pior caso é ler
dados públicos que já são abertos. Custo zero e nada de VM para patch. O preço é a ergonomia dos free
tiers (cold start do Render, pausa da Neon) e o bearer em vez de OAuth — trade-offs aceitáveis e
declarados, coerentes com "expor só o necessário".

Fugir do banco que expira custa **dois provedores em vez de um**: duas contas para manter, dois
painéis para olhar e um salto de rede entre aplicação e banco em cada consulta. A mitigação é
banal e precisa estar no runbook para não ser esquecida — **criar os dois na mesma região**.
Colocar Neon e Render em costas opostas transformaria uma decisão de longevidade em latência
permanente.
