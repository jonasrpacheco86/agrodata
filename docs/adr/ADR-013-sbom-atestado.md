# ADR-013: SBOM atestado no digest e conferido na promoção

- **Status**: aceito
- **Data**: 2026-12-29
- **Fase**: 5
- **Função NIST CSF**: Protect (com Identify)
- **Relação**: substitui o item "Assinatura de imagem (cosign) e SBOM" do
  [ADR-009](ADR-009-secdevops-do-deploy.md) e o "SBOM assinado" do
  [ADR-003](ADR-003-ci-supply-chain.md); os demais itens deles continuam valendo.

## Contexto e risco
O ADR-009 deixou SBOM e assinatura de fora com um argumento certo para a época: a imagem não era
distribuída, só o Render a construía e a executava. O [ADR-011](ADR-011-deploy-oci.md) mudou a
premissa: a imagem passa por um registro público entre o CI e a VM. Dois riscos ficaram abertos:

1. **A VM confia na tag.** Quem conseguir gravar no registro troca o que a tag aponta, e o
   `atualizar.sh` subiria a imagem trocada com todos os testes de saúde verdes.
2. **"Estou exposto a esta CVE?" não tem resposta rápida.** Sem a lista de componentes do que está no
   ar, a resposta depende de baixar a imagem e varrê-la de novo.

## Decisão
- **SBOM em CycloneDX**, gerado pelo Trivy, que já está no pipeline, a partir da **mesma imagem** que
  passou na varredura. Roda também em PR, para a falha aparecer antes do merge.
- **Atestação do GitHub** (`actions/attest`, pinada por SHA) presa ao **digest** publicado, só no
  `main`. A assinatura usa a identidade do workflow: não há chave para guardar nem para vazar.
- **Conferência no `deploy/atualizar.sh`, antes de qualquer mudança na VM.** Exige que o SBOM do digest
  tenha sido assinado pelo `ci.yml` deste repositório, no `main`, no commit pedido. Se não conferir, o
  script para e a VM fica como estava. Conferindo, `MCP_IMAGEM` passa a guardar o digest, não a tag.

Sem a terceira parte, as duas primeiras seriam enfeite: assinatura que ninguém confere não barra nada.

## O que a assinatura não cobre, e o que fecha a lacuna
A atestação prova **de onde** a imagem veio, não que o CI estava verde. Por isso o job que publica depende
(`needs`) da varredura de segredos, do lint, dos testes e do pip-audit.

Ela também só cobre a imagem que nós construímos. O Caddy e o Postgres da VM são de terceiros: ficam
fixados por **digest** no `deploy/compose.yaml`, e o job `imagens-terceiros` os varre em PR e no `main`,
falhando em CVE crítica com correção. O binário `gosu` da imagem do Postgres fica fora da varredura: só
troca de usuário no start, sem rede. A lacuna era real: o Caddy 2.10 que estava no compose tinha 6 CVEs
críticas com correção quando foi varrido pela primeira vez, em 2026-12-29.

## Exceção aberta no pip-audit
`CVE-2026-137940` (média, `ImageMath` do pillow) não tem versão corrigida em 2026-12-29. O pillow entra
pelo `fastembed`, que não usa o `ImageMath`, e o MCP não recebe imagem. A exceção está no `ci.yml`, com
data de revisão em **2027-01-29**. Ela vale para uma CVE só: qualquer outra continua derrubando o CI.

## O que ficou de fora (e por quê)
**Chave própria com cosign**: mais um segredo para guardar e girar, para o mesmo resultado. **Provenance
SLSA** além do SBOM: a conferência já amarra o digest ao workflow, ao branch e ao commit. **VEX** (a
declaração formal de que uma CVE não afeta o produto): com uma exceção só, o comentário no `ci.yml`
basta. **Conferência no admission controller**: não há cluster (ADR-012).

A **Cyber Resilience Act** europeia não motivou esta decisão: o AgroData é um demo gratuito, sem produto
posto no mercado. O motivo é o registro no meio do caminho.

## Consequências
A VM passa a depender do `gh` e de um token do GitHub só de leitura para **promover**, não para rodar: se
o GitHub cair, o serviço segue no ar e só a troca de versão espera. O script passa a exigir o sha
completo. Imagem publicada antes deste ADR não tem atestação e não pode ser promovida por ele; o
rollback impresso continua funcionando, porque usa a imagem anterior já gravada.

A atestação só existe depois do primeiro push no `main`. Até lá, este controle está escrito e testado com
um `gh` simulado, **não provado contra o registro real**.
