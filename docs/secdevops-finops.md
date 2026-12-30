# SecDevOps e FinOps na orquestração do AgroData

> Documento de referência da **Fase 5**. Descreve os controles que existem de fato neste
> repositório — cada afirmação aponta o arquivo onde o controle vive. O que não foi implementado
> está na tabela final, como ausência justificada, não como pendência disfarçada.
>
> Decisões correspondentes: [ADR-009](adr/ADR-009-secdevops-do-deploy.md) (segurança da entrega) e
> [ADR-010](adr/ADR-010-finops-free-tier.md) (custo como restrição de arquitetura).

## Por que este documento existe

Até a `v1.0.0` o AgroData rodava inteiro em `docker compose` na máquina do desenvolvedor. Segurança
ali é, em boa medida, uma propriedade do ambiente: não há porta na internet, não há terceiro
hospedando dado, não há nada que se atualize sozinho.

A Fase 5 quebrou as três premissas de uma vez. Passou a existir **uma superfície pública** (o
servidor MCP), **um servidor de verdade para manter** e **uma esteira que promove código para
produção**. Os ADR-001 a ADR-005 continuam válidos, mas foram escritos para o mundo local — não
respondem "quem pode publicar", "o que roda dentro do container publicado" nem "o que acontece se
alguém apontar um script na URL".

> **Onde isto roda mudou no meio da Fase 5.** O desenho original era Neon (Postgres gerenciado) +
> Render (MCP); hoje é uma VM Always Free da OCI com o Postgres junto ([ADR-011](adr/ADR-011-deploy-oci.md)).
> Os controles deste documento sobreviveram quase todos, porque tratam de superfície, privilégio e
> cadeia de entrega — não de fornecedor. Onde a mudança altera o raciocínio, está dito no ponto.

O recorte honesto a declarar de saída: **todas as fontes são dados públicos abertos**, então não há
dado pessoal em escopo e o pior caso de vazamento é alguém ler um dado que o IBGE já publica. O que
está de fato em risco é **disponibilidade** — e é por isso que, neste projeto, segurança e FinOps
são frequentemente o mesmo controle. Um limite de taxa não está lá para impedir roubo de dado: está
lá para que ninguém consiga derrubar o serviço numa tarde.

O formato de cada pilar é fixo: **risco → controle → pronto quando → custo/atrito**.

---

## 1. Identidade e menor privilégio

**Risco.** Uma credencial única e onipotente transforma qualquer falha em falha total. O serviço
exposto à internet é justamente o que menos precisa de poder — e o que mais tende a recebê-lo por
comodidade.

**Controle.** Três papéis com escopos disjuntos, herdados do [ADR-002](adr/ADR-002-menor-privilegio-no-banco.md).
Na VM eles vêm dos **mesmos** `db/init/*.sql` do ambiente local, sem um script paralelo para
manter — o que também significa que o menor privilégio é exercitado toda vez que alguém sobe o
projeto na própria máquina:

| Papel | Quem usa | Pode |
|---|---|---|
| `POSTGRES_USER` (dono) | só o bootstrap do container | DDL |
| `airflow_rw` | DAGs, rodando **local**, por túnel SSH | escrever em `raw` e `mart` |
| `mcp_ro` | servidor MCP **público** | `SELECT` nas views expostas, e só |

O `mcp_ro` ganhou ainda `CONNECTION LIMIT 20`. O número é teto de **dano**, não de vazão: como o
`_query()` abre uma conexão por consulta e o FastMCP executa as tools em threadpool, um limite
apertado demais (5, na primeira versão) recusaria uso legítimo antes de conter qualquer abuso —
conter abuso é trabalho do rate limit da borda. A única credencial que existe na internet é a do
papel que menos pode fazer. Do lado da aplicação, o acesso é um **bearer token único**
(`MCP_AUTH_TOKEN`) comparado com `hmac.compare_digest` em `mcp_server/server.py` — comparação em
tempo constante, para não vazar o token byte a byte por diferença de latência. É um detalhe
pequeno, mas é exatamente o tipo de coisa que um `!=` deixa passar.

**Rotação.** Sem procedimento escrito, rotação não acontece. O runbook está em
[`deploy/README.md`](../deploy/README.md#rotação-de-segredos): trocar `MCP_AUTH_TOKEN` é editar o
`deploy.env` e subir o serviço de novo; trocar a senha de `mcp_ro` é um `ALTER ROLE` seguido da
mesma coisa. Ambos levam minutos e não têm janela de manutenção — é justamente o que torna a
rotação viável.

**Pronto quando.** Nenhum serviço conecta como superusuário; o token some do painel e volta
diferente sem editar código.

**Custo.** Dois `ALTER ROLE` a mais no bootstrap. O `CONNECTION LIMIT` pode virar erro sob carga —
que é o comportamento desejado, e por isso está documentado.

---

## 2. Cadeia de suprimentos

**Risco.** O código que roda em produção é minoritariamente nosso. Uma GitHub Action referenciada
por tag móvel (`@v4`) é código de terceiro com permissão de executar dentro do pipeline e que pode
**mudar sozinho** entre dois builds — foi assim que campanhas reais de comprometimento de CI
funcionaram.

**Controle.** Três verificações baratas já vinham do [ADR-003](adr/ADR-003-ci-supply-chain.md)
(gitleaks no histórico, `ruff`, `pip-audit`). A Fase 5 acrescenta:

- **Actions pinadas por SHA de commit** em `.github/workflows/ci.yml`, com a versão legível no
  comentário ao lado. Tag é ponteiro; SHA é conteúdo.
- **Dependências transitivas de runtime declaradas.** `starlette` e `uvicorn` são importados
  diretamente pelo `server.py`, mas vinham "de graça" pelo `mcp[cli]`. Agora estão pinadas em
  `mcp_server/requirements.txt` — o que também as coloca sob o olhar do `pip-audit`.
- **Build e varredura da imagem publicada** (job `imagem-mcp`), com `trivy` em `CRITICAL,HIGH` e
  `ignore-unfixed: true`. Falhar por CVE sem correção disponível não é sinal, é ruído que ensina o
  time a ignorar o CI.
- **Testes da borda pública** (job `testes-borda`, `mcp_server/test_borda.py`). A revisão desta
  fase encontrou os defeitos exatamente aqui — tetos que se realimentavam com o próprio `429`,
  contador global colidindo com chave de IP, dicionário sem limite, bearer que virava `500` diante
  de header não-ASCII. Cada um virou um teste: o controle de segurança que ninguém verifica é
  indistinguível de comentário. Os testes usam stubs no lugar de `psycopg`/`mcp`, então custam
  segundos e rodam em todo push, ao contrário do build de imagem.
- **Dependabot mensal** (`.github/dependabot.yml`). Este é o contrapeso indispensável do pin: pin
  sem atualização programada é só um jeito organizado de envelhecer com CVE. Atualizar vira PR
  revisado, não uma mudança silenciosa.

**Pronto quando.** Nenhum `uses:` aponta para tag móvel; o CI falha num commit com segredo plantado;
a imagem que vai ao ar é a mesma que passou pelo scanner.

**Custo.** Diffs de atualização ficam ilegíveis (SHA vs SHA) — mitigado pelo comentário de versão.
E o job de imagem consome minutos de CI, o que nos leva direto ao pilar 8.

---

## 3. Baseline do runtime publicado

**Risco.** Container rodando como root: qualquer execução de código arbitrária começa com o máximo
de privilégio dentro do container, e o kernel é o único obstáculo restante.

**Controle.** O `docker-compose.yml` local já respeitava o baseline do
[ADR-001](adr/ADR-001-gestao-de-segredos-e-baseline-de-container.md) — tags fixadas e
`user: "50000:0"` no Airflow. O `mcp_server/Dockerfile`, escrito depois, **não**: rodava como root.
Ou seja, o serviço mais exposto do projeto tinha o baseline mais fraco. Corrigido: usuário `10001`
sem shell, e o CI **prova** o invariante (`test "$uid" -ne 0`) em vez de confiar na leitura do
Dockerfile.

Detalhe que vale registrar porque é a armadilha clássica: o modelo de embeddings é baixado no build.
Se o `USER` entrar depois do download, o modelo fica de root e o processo não consegue lê-lo — e a
falha aparece tarde, no primeiro `busca_metadados`. A ordem correta é criar o usuário e o cache
(`FASTEMBED_CACHE_PATH`), dar posse, **e só então** baixar. O código da aplicação, por outro lado,
continua de root e somente-leitura para o processo: a aplicação não precisa poder reescrever a si
mesma.

Duas coisas se somaram ao baseline com a ida para a VM (ADR-011). A imagem é construída e validada
em **runner arm64**, porque é isso que roda no Ampere: validar amd64 provaria a arquitetura errada.
E o **sistema operacional passou a ser nosso** — em PaaS o host se atualizava sozinho, aqui o
cloud-init liga `unattended-upgrades` para os pacotes de segurança. Reinício de kernel continua
manual, e isso é uma dívida declarada, não um controle.

**Pronto quando.** `docker run --rm agrodata-mcp:ci id -u` devolve diferente de zero, e o job
`imagem-mcp` quebra se alguém regredir isso.

**Custo.** Cinco linhas no Dockerfile e a disciplina de ordem das camadas.

---

## 4. Superfície pública e borda

**Risco.** Um endpoint na internet recebe tráfego não solicitado desde o primeiro minuto. Sem
limite, uma enxurrada — hostil ou um agente de IA em laço — consome cota e derruba o demo.

**Controle.** A borda vive no middleware `BordaPublica` (`mcp_server/server.py`). Os dois tetos
ficam em **lados opostos da autenticação**, e essa é a decisão que importa:

1. `/healthz` passa livre (o host precisa dele) e responde estático.
2. **Antes da auth, teto por IP** (30 req/min, janela deslizante de 60 s em memória, sem
   dependência nova): faz uma enxurrada **sem token** custar quase nada. É dissuasivo, não uma
   garantia — o IP vem de `X-Forwarded-For`, que o cliente falsifica à vontade.
3. **Depois da auth, teto global** (120 req/min na instância): é o que protege a cota de compute,
   porque só quem passou no bearer chega ao banco. Colocá-lo antes da auth seria um autogol —
   qualquer scanner anônimo esgotaria o orçamento e o `429` cairia justamente sobre quem tem o
   token. Excedeu, `429` com `Retry-After`.

Duas propriedades que o limitador precisa ter, e que a primeira versão não tinha: requisição já
recusada **não** é contabilizada (contar o próprio `429` realimenta a janela e uma enxurrada
sustentada manteria o teto estourado para sempre), e o dicionário de IPs tem **teto duro** de
2.000 chaves com despejo do mais antigo (senão um `X-Forwarded-For` variável cria uma chave por
requisição e a instância free morre por OOM antes de qualquer teto disparar).

O bearer é comparado em **bytes**, não em `str`: `hmac.compare_digest` sobre `str` levanta
`TypeError` diante de qualquer caractere não-ASCII, e o header é do cliente — em `str` isso seria
um `500` acionável sem token, no lugar do `401`.

Antes dos tetos há um controle que **veio ligado do SDK e quase derrubou o deploy calado**: a
proteção contra DNS rebinding valida o `Host` de `/mcp` contra `allowed_hosts`, que por padrão é a
lista **vazia** — só o host de bind passa. Publicado atrás de um hostname, isso é `421 Invalid Host
header` em toda requisição, enquanto `/healthz` (rota nossa, fora do middleware do SDK) segue em
`200` e o host marca o serviço como saudável. Um serviço verde e inutilizável é pior que um serviço
fora do ar, porque ninguém vai olhar.

A correção é declarar os hosts aceitos em `MCP_ALLOWED_HOSTS` e **não subir** quando não houver
nenhum: desligar a proteção por omissão esconderia a perda do controle de quem esquecesse a
variável, e manter o padrão do SDK publicaria o 421. Falhar no start põe o erro onde alguém está
olhando.

Houve uma segunda metade nessa correção que hoje não existe mais no código, mas cuja lição fica.
Enquanto o destino era uma PaaS, a primeira versão trouxe o hostname **versionado no blueprint** — e
isso era um palpite, porque a Render sufixa o nome do serviço quando ele já está tomado
(`agrodata-mcp-a1b2.onrender.com`): o valor "configurado" republicaria o mesmo 421 com aparência de
resolvido. Lá a fonte correta era a variável que a plataforma injeta. Com o domínio próprio da VM o
hostname passou a ser **nosso**, e declarar virou o certo. A regra que resta é a de decidir entre os
dois casos: **identidade de runtime que o provedor atribui se lê da plataforma; a que nós
escolhemos se declara** — o que não se pode é adivinhar em arquivo o nome que outro sistema dá.

Atrás do Caddy há um efeito colateral favorável no teto por IP. O proxy escreve o
`X-Forwarded-For` com o endereço real e ignora o que veio na requisição (não há `trusted_proxies`
configurado), então o cliente deixa de escolher a própria chave de contagem — o teto por IP sai de
"dissuasivo" para efetivo. A ressalva de que o header é falsificável, escrita quando o serviço
recebia tráfego direto, vale hoje só para quem alcançar o container por dentro da VM.

O `Origin` correspondente é derivado com esquema (`https://<host>`): o host cru nunca casaria, e um
cliente de navegador levaria 421 pelo outro lado da mesma checagem.

Duas lições de processo ficaram junto: um roteiro de verificação que só testa `localhost` **não
consegue** ver essa classe de falha (o Host bate por construção), e um health check que não passa
pelo caminho real do serviço atesta menos do que parece.

Atrás disso permanece tudo do [ADR-004](adr/ADR-004-superficie-mcp.md), que a exposição pública não
enfraqueceu: sem text-to-SQL, consulta parametrizada fixa por ferramenta, `LIMIT 500`, conexão
somente-leitura. Somou-se `statement_timeout = 15 s` — uma consulta travada é compute faturado sem
ninguém esperando a resposta. Ele é aplicado **duas vezes, de forma independente**: `SET LOCAL` na
transação de cada consulta (`_query()`) e `ALTER ROLE mcp_ro SET statement_timeout` no servidor.
Não é redundância decorativa: como parâmetro de startup (`options=-c ...`, a primeira versão) o
teto seria descartado ou recusado por um pooler em modo transaction.

**Pronto quando.** `/healthz` responde 200 sem token; `/mcp` responde 401 sem token, com token
errado e com header não-ASCII (401, nunca 500); com token e o `Host` público, o `initialize`
responde **200 — nunca 421**, e com um `Host` fora da lista, 421; uma rajada anônima acima de
30/min termina em 429 **sem** consumir o teto de quem está autenticado; o modo `stdio` local segue
intacto.

**Custo.** Rate limit em memória **não sobrevive a restart nem se soma entre instâncias**. Há uma
instância só, então é correto hoje e vira insuficiente no dia em que houver duas — limitação
registrada de propósito, não descoberta depois.

---

## 5. Pipeline de entrega

**Risco.** Que o `git push` seja a operação mais poderosa do projeto — código indo para produção sem
revisão, sem CI verde obrigatório e sem decisão humana. Era o padrão da PaaS anterior
(`autoDeploy: true`); numa VM o risco muda de forma, mas não desaparece: vira o `docker compose up`
com uma tag flutuante, que republica sozinho o que o registro tiver naquele momento.

**Controle.** Duas metades. O CI publica no GHCR uma imagem identificada pelo **SHA do commit**, e
só depois de non-root + smoke + trivy — o artefato que roda é o que foi varrido, o que fecha uma
lacuna real do desenho anterior, onde o CI varria uma imagem descartada enquanto a plataforma
construía a sua. E a VM promove com `deploy/atualizar.sh <sha>`: publicar não é promover.

O script existe para que a promoção **se verifique** em vez de se supor. Ele move o checkout do
repositório para o mesmo commit da imagem (senão compose, `Caddyfile` e DDL podem ser de uma versão
e o binário de outra — duas fontes de verdade para a mesma release), sobe, e só declara sucesso
depois de `/healthz` 200, `/mcp` sem token 401 e o **handshake `initialize` contra o domínio real** —
a única checagem que pega o `421` que passaria por um health check verde. **Rollback** é o comando
que ele próprio imprime ao falhar: barato porque o serviço é sem estado e a imagem antiga continua
no registro. Ele não reverte sozinho de propósito — quem roda está olhando, e reverter automático
esconderia a causa. Ver [ADR-012](adr/ADR-012-entrega-e-orquestracao.md), que registra também por
que não há Kubernetes, Argo CD nem Jenkins nesta esteira.

A separação vale porque **as duas metades do sistema têm cadências diferentes**: a ingestão roda
local e escreve por túnel (dado novo não exige deploy), o MCP só muda quando o código muda.

**Pronto quando.** Um push no `main` não altera o que está no ar; publicar exige uma ação nomeada.

**Custo.** Uma edição manual a cada release. Para um demo de portfólio, é o ponto.

---

## 6. Observabilidade e detecção

**Risco.** Sem registro, um abuso é indistinguível de uso; e log demais em ambiente gerenciado vira
o próprio vazamento.

**Controle.** O servidor loga **em `stderr`** (o `stdout` é o transporte do protocolo MCP — logar
ali corrompe a sessão) cada chamada de ferramenta com seus argumentos, conforme o ADR-004, e agora
também `401` e `429` com o IP. Esses dois códigos são o sinal barato de varredura: `401` em série
significa que alguém achou a URL; `429` em série, que alguém insistiu. O que **não** entra no log:
token, string de conexão e linhas de resultado.

Não há SIEM nem agregação. São três containers e zero usuários reais: correlacionar logs aqui seria
teatro de segurança. `docker compose logs` na VM, lido quando há motivo, é proporcional ao porte — e
essa proporcionalidade é a decisão, não a preguiça. O Caddy soma a isso um log de acesso, que é
onde aparece quem bateu na porta antes mesmo de o MCP ser envolvido.

**Pronto quando.** Uma chamada de ferramenta e uma tentativa sem token aparecem no log do
container, sem nenhum segredo junto.

**Custo.** Detecção é manual e retroativa. Aceito para um demo; seria inaceitável com usuário real.

---

## 7. Resiliência e recuperação

**Risco.** Recurso gratuito não promete durabilidade, e o cenário deixou de ser hipotético: a Oracle
pode **recuperar instância Always Free ociosa por 7 dias** quando CPU, rede e memória ficam abaixo
de 20% ao mesmo tempo (ADR-011). Ou seja, o modo de falha mais provável deste sistema não é invasão
nem bug — é a máquina sumir por falta de uso. A resposta usual (backup gerenciado, PITR) custa
dinheiro.

**Controle.** Aqui o projeto tem uma propriedade que a maioria dos sistemas não tem: **o dado é
público e a ingestão é idempotente**. As três DAGs podem ser re-executadas a qualquer momento e
reconstroem `raw` e `mart` do zero, a partir de IBGE, Open-Meteo e IPEADATA; os embeddings saem do
`index_metadados.py`. Isso é o que permite tratar a perda da VM como aborrecimento e não como
desastre — e é o motivo de a infraestrutura estar em **Terraform**: recriar é um comando, e o **IP
reservado** mantém o DNS válido do outro lado. Logo:

- **RPO** — irrelevante para o dado analítico: a fonte da verdade é externa e permanente.
- **RTO** — o tempo de `terraform apply` mais os passos 3 e 4 do `deploy/README.md`; da ordem de
  dezenas de minutos, sem dado perdido.
- O `pg_dump` diário (`deploy/backup-pg.sh`) encurta esse RTO e **não** é o plano de recuperação:
  ele mora no disco da própria VM, então não sobrevive ao cenário principal. Está declarado assim
  no próprio script, para ninguém confundir conveniência com garantia.
- O que **não** se recupera automaticamente: dashboards do Metabase (montados na UI, documentados
  como passo a passo em `docs/dashboard-fase*.md`) e os segredos, que vivem no `.env` local.

A recuperação tem uma qualidade rara: **é testada de graça**, porque é exatamente o mesmo caminho
usado para carregar a VM na primeira vez. Não existe um procedimento de restore que só será
exercitado no dia ruim.

**Pronto quando.** A recuperação está escrita como sequência executável, e não como intenção.

**Custo.** Reprocessar depende de as APIs públicas estarem no ar e estáveis — dependência externa
declarada, não eliminada.

---

## 8. FinOps

FinOps não é "gastar pouco": é **tratar custo como propriedade de arquitetura**, com uma métrica
nomeada, tetos técnicos e trade-offs explícitos. Que a fatura aqui seja R$ 0,00 não dispensa nada
disso — muda a moeda.

### 8.1 Qual é a unidade de custo

A conta deste projeto não é paga em reais, é paga em **capacidade**:

| Recurso | Unidade escassa | O que a consome |
|---|---|---|
| VM Ampere A1 (Postgres + MCP + Caddy) | RAM e OCPU alocadas | o dimensionamento, não o tráfego — a VM está sempre ligada |
| Disco da VM | 200 GB do teto gratuito | volume do `mart`, imagens Docker e dumps de backup |
| GitHub Actions | minuto de runner | cada push que dispara build |

Nomear a métrica é o primeiro passo, e aqui ela mudou de natureza no meio do caminho: **saiu de
cota por uso e virou capacidade fixa**. Numa PaaS gratuita cada requisição gastava orçamento e o
número a vigiar era *frequência de acordar*; numa VM sempre ligada o custo é o mesmo com uma ou com
mil requisições, e o que aperta é a **RAM que se escolheu alocar**.

Nomear a unidade não dispensa conhecer o teto — e foi um teto **não medido** que derrubou a
topologia anterior. Vale registrar o episódio inteiro, porque a lição não é sobre preço:

> O demo ia para Neon + Render free. A ferramenta de RAG carrega um MiniLM multilíngue; medido na
> imagem real, o processo chega a **621 MB**, contra os **512 MB** da instância gratuita. E o modo
> de falhar é o pior possível: não é a ferramenta que retorna erro, é o processo que morre por OOM
> — a primeira pergunta ao RAG derruba o MCP inteiro. Ninguém tinha medido; o número estava a um
> `docker run --memory 512m` de distância. **Restrição de plano gratuito é requisito não-funcional,
> e requisito não-funcional que ninguém mediu é suposição.**

Os tetos que hoje restringem decisão são os da VM Always Free da OCI (ADR-011), e eles são de outra
natureza: **capacidade fixa**, não cota por uso. 1 OCPU e 4 GB alocados de um teto de 2 OCPU/12 GB,
200 GB de disco, 10 TB de saída por mês, sem expiração. O consumo medido — 743 MB do MCP com o
modelo residente, mais Postgres — cabe com folga larga.

E a troca de unidade inverteu um incentivo: no free tier de PaaS, ociosidade era o mecanismo que
zerava o custo. Na VM gratuita, **ociosidade é o risco** — a Oracle pode recuperar instância Always
Free parada por 7 dias (ver §8.3).

### 8.2 Guardrails que já existiam e agora são decisão registrada

Três escolhas certas já estavam no código por outros motivos. Registrá-las como controle de custo é
o que impede que alguém as desfaça sem perceber:

- **`/healthz` responde JSON estático, sem tocar no banco.** A justificativa original era de cota
  (um `SELECT 1` faria o health check acordar um banco serverless o dia inteiro). Numa VM o banco
  não dorme, então esse argumento caiu — e o controle **fica**, por um motivo melhor: um health
  check que consulta o banco reprova quando o banco está lento, derrubando um serviço que ainda
  responderia. Health check deve medir *este* processo, não a dependência dele.
- **`LIMITE = 500` linhas por ferramenta** (ADR-004): concebido como limite de superfície, funciona
  igualmente como teto de dado transferido e de trabalho do banco.
- **Nada hiberna mais, e isso é uma perda, não um ganho.** Some o cold start, mas some junto a
  ociosidade como defesa: a VM está de pé 24/7 e sempre sendo alvo. O que compensa é o inverso da
  mitigação antiga — em vez de "não divulgar a URL para não gastar cota", agora vale SSH restrito
  por faixa de origem e só 80/443 abertos (ADR-011).

### 8.3 Guardrails acrescentados na Fase 5

- **Rate limit com teto global sobre o tráfego autenticado** (pilar 4). Na PaaS ele protegia
  orçamento; na VM protege **RAM e CPU de 1 OCPU**, que é o que fica escasso primeiro. O controle é
  o mesmo, o bem protegido mudou.
- **`statement_timeout = 15 s` e `CONNECTION LIMIT 20` no `mcp_ro`** (`db/init/06-limites-mcp.sql`),
  aplicados também no ambiente local: teto que só existe em produção é teto que ninguém testa.
- **Dimensionar para baixo: 4 GB de um teto gratuito de 12.** O contraintuitivo do FinOps de
  capacidade fixa é que sobra não é lucro — é superfície de desperdício e, aqui, risco concreto: a
  Oracle pode **recuperar instância Always Free ociosa por 7 dias** quando CPU, rede **e** memória
  ficam abaixo de 20% ao mesmo tempo. Com 4 GB a barra de memória é 800 MB, que o serviço
  ultrapassa em operação; com 12 GB seriam 2,4 GB, inalcançáveis para este workload. Pela mesma
  razão o modelo de embeddings carrega **no start**: mantém ~750 MB residentes desde o primeiro
  minuto, em vez de só depois que alguém usa o RAG. **Mitigação declarada, não garantia** — a
  Oracle não documenta como mede; a recuperação de verdade é `terraform apply`.
- **Build de imagem restrito a PR e `main`** — a imagem embute ~120 MB de modelo; rodar o build em
  todo push de branch gastaria minutos de runner sem informação nova. FinOps se aplica ao CI
  também, não só ao runtime.

### 8.4 O trade-off que se assume

A escolha por custo zero **é** uma decisão de arquitetura e tem preço, e o preço mudou de endereço
junto com a topologia (ADR-011). Antes era ergonomia: cold start, pausa do banco. Agora é
**responsabilidade**: patch de sistema operacional, backup e uma instância que a Oracle pode
recuperar se ficar ociosa. Trocou-se um limite que incomodava o visitante por um trabalho que
recai sobre quem mantém.

O vocabulário maduro aqui não é "economizamos", é **otimizar para a restrição vigente** — e o valor
de escrever isso é que a restrição vigente muda. Ela mudou duas vezes em dois dias: de cota de
plano gratuito para memória mínima do RAG, e daí para capacidade fixa de uma VM. O desenho aguentou
porque o serviço é sem estado e o estado está no Postgres; foi só trocar onde o Postgres mora.

O anti-padrão evitado merece nome, e ele sobreviveu à mudança: agora que existe uma VM com 12 GB
disponíveis, a tentação é subir Airflow e Metabase "porque cabe". Cabe, e continua fora — pelo
mesmo motivo do ADR-008. Mais serviço público é mais superfície de ataque e mais coisa para
patchear, para entregar exatamente a mesma demonstração.

---

## 9. Adotado × deliberadamente fora

| Prática | Situação | Por quê |
|---|---|---|
| Menor privilégio no banco | **adotado** | ADR-002; os mesmos `db/init/*.sql` no local e na VM |
| Segredo fora do git | **adotado** | ADR-001 + gitleaks no CI |
| Varredura de segredo, lint, auditoria de dependência | **adotado** | ADR-003 |
| Actions pinadas por SHA + Dependabot | **adotado** (Fase 5) | tag móvel é código de terceiro que muda sozinho |
| Container non-root, tag fixada, scan de imagem | **adotado** (Fase 5) | ADR-009; invariante provado no CI |
| Rate limit, `statement_timeout`, `CONNECTION LIMIT` | **adotado** (Fase 5) | ADR-009/010; segurança e custo no mesmo controle |
| Promoção manual e verificada (`deploy/atualizar.sh`) | **adotado** (Fase 5) | push não deve ser a operação mais poderosa do projeto; e promoção sem verificação é suposição |
| Kubernetes / Argo CD / Jenkins | **fora** | ADR-012: 2 nós consumiriam 97% da cota Always Free; Argo só entrega em K8s; Jenkins é mais um servidor para patchear |
| Imagem varrida publicada e puxada por SHA | **adotado** (ADR-011) | o artefato que roda é o que o CI varreu, não um rebuild parecido |
| Infra em Terraform + IP reservado | **adotado** (ADR-011) | recriar a VM é um comando, e o DNS não precisa ser tocado |
| Patch automático de segurança do SO | **adotado** (ADR-011) | numa VM o host é nosso; `unattended-upgrades` no cloud-init |
| mTLS entre serviços | **fora** | não há malha: um serviço, TLS terminado no Caddy |
| WAF | **fora** | superfície é um endpoint JSON autenticado sem SQL arbitrário (ADR-004) |
| SIEM / agregação de logs | **fora** | 3 containers, zero usuários reais; log do host é proporcional |
| Cofre de segredos gerenciado | **fora** | 3 segredos, 1 operador; `.env` fora do git (ADR-001) |
| OAuth 2.1 no MCP | **fora, por ora** | bearer basta para o demo; ressalva declarada no ADR-008 |
| SBOM atestado no digest e conferido na promoção | **adotado** (ADR-013) | a imagem passou a ser publicada num registro (ADR-011); a VM só sobe o digest que o CI deste repositório assinou |
| Autoscaling | **fora** | uma VM fixa; teto global de taxa é o substituto honesto |
| Backup off-site | **fora, por ora** | o dump local encurta o RTO; a recuperação real é reingerir (pilar 7) |

## Como isto é verificado

Não vale afirmação sem verificação — os comandos estão em
[`deploy/README.md`](../deploy/README.md#verificação-dos-controles): provar `uid != 0` na imagem,
`200` no `/healthz`, `401` sem token, **`421` em `Host` fora da lista e `200` no handshake**, `429`
na rajada, e o modo `stdio` local intacto. O job `imagem-mcp` do CI executa a prova de non-root e o
smoke a cada PR, **em runner arm64**, para que o baseline não regrida de novo — que foi, afinal,
exatamente o que aconteceu entre a Fase 0 e a Fase 5.

Duas verificações desta rodada merecem nota porque foram o oposto de decorativas: um `docker run
--memory 512m` mostrou que a ferramenta de RAG não caberia no destino planejado, e um `curl -H
'Host: ...'` mostrou que o endpoint responderia `421` a todo mundo com o health check verde. **As
duas falhas eram invisíveis para o CI que existia**, e nenhuma teria aparecido em produção como
erro claro — uma derrubaria o processo, a outra fingiria saúde.
