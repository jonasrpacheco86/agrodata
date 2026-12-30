# ADR-011: deploy numa VM Always Free da OCI, com o Postgres junto

- **Status**: aceito
- **Data**: 2026-07-29
- **Fase**: 5
- **Função NIST CSF**: Protect (com Recover)
- **Relação**: substitui a topologia decidida no [ADR-008](ADR-008-exposicao-publica.md) (Neon +
  Render); os princípios de exposição daquele ADR continuam valendo integralmente.

## Contexto e risco
O ADR-008 escolheu Neon + Render por eliminação: a Oracle havia travado no cadastro e nenhuma outra
nuvem oferecia VM gratuita grande o suficiente. Três fatos derrubaram esse desenho, e o primeiro só
apareceu porque foi **medido**:

1. **A ferramenta de RAG não cabia na instância.** `busca_metadados` carrega um MiniLM multilíngue;
   medido na imagem real, o processo chega a **621 MB** (amd64). O free do Render dá **512 MB**, e o
   que acontece não é a ferramenta falhar — o processo é morto por OOM. A primeira pergunta ao RAG
   derrubaria o MCP inteiro, repetidamente. Reduzir threads e desabilitar a arena do onnxruntime não
   mudam o número; não há modelo multilíngue menor no `fastembed`.
2. **Domínio próprio exige plano pago no Render**, e o Starter (US$ 7) tem os mesmos 512 MB. O menor
   plano que serviria custa **US$ 25/mês** — para um demo de portfólio.
3. **O acesso à OCI foi desbloqueado**, reabrindo o plano original.

Havia ainda um incômodo latente no desenho antigo: dois provedores para um demo, com um salto de
rede entre aplicação e banco, e um banco gratuito com política de exclusão (a Neon passa a excluir
projetos free inativos por 90 dias).

## Decisão
Uma **VM Ampere A1 (aarch64) do Always Free da OCI** roda o stack publicado: **Postgres com
pgvector, o servidor MCP e o Caddy**. Só o MCP é exposto, em `agrodata.agilit.me`, com TLS que o
Caddy obtém e renova sozinho. Airflow e Metabase continuam fora do ar.

- **Postgres na própria VM**, não gerenciado: remove o salto entre nuvens, remove a política de
  exclusão de terceiro e dá ao RAG a memória que ele precisa. Os papéis do ADR-002 valem iguais — o
  MCP conecta como `mcp_ro`, e o banco **só escuta no loopback da VM**; a ingestão entra por túnel SSH.
- **Airflow continua local e sem agenda** (`schedule=None` nas três DAGs). Não é omissão: é a
  cadência das fontes. A PAM do IBGE é **anual**, os preços do IPEADATA são **mensais**, e só o
  arquivo do Open-Meteo tem grão diário — e ainda assim com dias de defasagem, alimentando
  indicadores agregados por ciclo de safra. Um `@daily` refetcharia dado idêntico em 364 de 365
  dias para a fonte principal: seria custo de compute e de cota de API para produzir exatamente o
  mesmo `mart`. Some-se que o scheduler dividiria **1 OCPU** com o Postgres e o modelo de
  embeddings residente, e que subir o orquestrador contraria o ADR-008 sobre o que fica exposto.
  O que torna isso defensável, e não preguiça, é a ingestão ser **idempotente para os mesmos
  parâmetros** (cada DAG reescreve sua fatia e os `transform_*.sql` fazem `ON CONFLICT DO UPDATE`):
  repetir é seguro, então "quando a fonte publicar" é um gatilho tão bom quanto um cron — e mais
  barato. O procedimento está em [`docs/runbook-ingestao.md`](../runbook-ingestao.md), porque
  processo manual sem runbook é processo que não acontece.

  Escrever o runbook expôs um defeito que a ingestão manual vinha escondendo: `clima_openmeteo`
  apagava o município inteiro e `precos_ipeadata` a série inteira, de modo que o parâmetro de ano
  recortava o que se buscava na API **sem** recortar o que se apagava no banco — reduzir o
  intervalo destruía o histórico, e em silêncio, porque os transforms são upsert e o `mart` seguia
  exibindo o que o `raw` havia perdido. Corrigido: o `DELETE` das três DAGs agora cobre exatamente
  o intervalo reposto. Vale como lição de método — **um processo manual esconde defeitos que um
  agendamento transformaria em incidente**, e foi documentar o procedimento, não executá-lo, que
  revelou este. Se um dia entrar uma fonte de cadência diária, esta decisão cai.
- **VM de 1 OCPU / 4 GB**, e não os 2 OCPU / 12 GB do teto gratuito. O workload medido (743 MB para
  o MCP com o modelo residente em arm64, mais Postgres) cabe folgado, e o número menor ataca um
  risco específico: a Oracle pode **recuperar instância Always Free ociosa por 7 dias** quando CPU,
  rede **e** memória ficam abaixo de 20% ao mesmo tempo. Com 4 GB a barra de memória é 800 MB, que o
  serviço ultrapassa em operação normal. Pela mesma razão o modelo de embeddings é carregado **no
  start**, e não na primeira pergunta — o que também tira a espera da hora da demonstração.
- **IP público reservado**: é o que faz "recriar com `terraform apply`" ser mitigação inteira,
  porque o registro DNS não precisa ser tocado.
- **CI em runner arm64 nativo** e **imagem publicada no GHCR** depois de non-root + smoke + trivy.
  Isso fecha uma lacuna do ADR-009 que a topologia anterior tinha: o CI varria uma imagem que era
  descartada enquanto a plataforma construía a sua, então o artefato varrido não era o que rodava.

## O que ficou de fora (e por quê)
**Render Standard (US$ 25/mês)** e **Fly.io (~US$ 5/mês)**: ambos resolveriam, e o segundo com
operação bem mais simples que uma VM. Perderam para uma opção que entrega o mesmo por R$ 0,00 e sem
data de validade. **Azure Container Apps** foi a melhor alternativa gratuita — grant mensal
generoso, scale-to-zero e certificado gerenciado sem load balancer — e teria sido a escolha se a OCI
seguisse bloqueada. **Cloud Run** caiu por um detalhe de custo escondido: o mapeamento de domínio é
preview e o caminho de produção pede um load balancer de ~US$ 18/mês, mais caro que o resto junto.
**Kubernetes** continua fora (ADR-008): um serviço não vira frota por mudar de nuvem. **Backup para
Object Storage** ficou de fora por ora — ver abaixo.

## Consequências
O demo passa a ter domínio próprio, TLS, RAG funcionando e custo zero permanente, com uma
superfície pública menor do que antes (uma porta, um serviço, banco inalcançável de fora). O preço é
que **voltamos a ter um servidor**, e o ADR-008 elogiava justamente não ter um:

- **Patch de SO é nosso.** `unattended-upgrades` ligado pelo cloud-init cobre as atualizações de
  segurança; reinício de kernel continua manual.
- **A instância pode ser recuperada pela Oracle.** O sizing e o modelo residente atacam o critério
  de memória, mas a Oracle não documenta como mede — é mitigação declarada, não garantia. A
  recuperação de fato é `terraform apply`.
- **Ampere A1 vive em falta de capacidade** em várias regiões: provisionar pode exigir insistência.
- **Backup passa a ser assunto nosso**, e a resposta honesta é que o dado é **reprodutível**: todo o
  `mart` vem de três fontes públicas por DAGs idempotentes, e os embeddings saem do
  `index_metadados.py`. O plano de recuperação é reingerir — e ele é testado de graça, porque é o
  mesmo caminho da carga inicial. O `pg_dump` diário no disco da VM é conveniência para não esperar
  a reingestão, e está declarado como tal: ele não protege contra perder a instância, e não precisa.
- **Nada hiberna**, então some o cold start — e some também a ociosidade como defesa: a VM está
  sempre de pé e sempre sendo alvo. Daí SSH restrito por faixa de origem e apenas 80/443 abertos.
