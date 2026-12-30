# ADR-012: entrega e orquestração — por que não Kubernetes, Argo CD nem Jenkins

- **Status**: aceito
- **Data**: 2026-07-30
- **Fase**: 5
- **Função NIST CSF**: Protect (governança da promoção)
- **Relação**: fecha as entradas "Kubernetes" e "Jenkins" do `IDEIAS.md`, que já previam este ADR.

## Contexto e risco
Com o demo indo para uma VM ([ADR-011](ADR-011-deploy-oci.md)), a pergunta natural é como o código
chega até ela. E a resposta esperada, num currículo, seria alguma combinação de **Kubernetes + Argo
CD + Jenkins** — as três ferramentas que um leitor associa a "entrega profissional".

O risco aqui não é técnico, é de julgamento: adotar orquestração por reconhecimento de marca. Um
portfólio tem incentivo real para isso, e é justamente o incentivo que este documento resiste. O
risco simétrico também existe e merece ser dito: recusar por preguiça e chamar de decisão.

## Decisão
A entrega é **imagem publicada pelo CI + promoção manual verificada na VM**. Sem cluster, sem
servidor de CI próprio, sem agente de GitOps.

- **Build e publicação**: GitHub Actions constrói em runner arm64, prova `uid != 0`, roda o smoke
  que importa o `server.py` com o SDK real, varre com trivy e só então publica no GHCR com o **SHA
  do commit** (ADR-009/011).
- **Promoção**: `deploy/atualizar.sh <sha>` na VM. Ele move o checkout do repositório para o
  **mesmo commit** da imagem — de modo que compose, `Caddyfile` e DDL nunca sejam de uma versão e o
  binário de outra —, fixa a tag, sobe, e **verifica**: `/healthz` 200, `/mcp` sem token 401 e o
  handshake `initialize` contra o domínio real. Falhou, imprime o caminho de volta.
- **Publicar ≠ promover.** O CI publica a cada merge; a VM só muda quando alguém roda o script.

### Por que não Kubernetes
Não é "complexo demais" — é que **não cabe**, com aritmética. A Oracle reduziu o Always Free A1 de
4 OCPU/24 GB para **2 OCPU/12 GB em 15/06/2026**, sem anúncio, e a cota passou a ser 1.500
OCPU-horas e 9.000 GB-horas por mês. Um cluster de dois nós de 1 OCPU/6 GB rodando o mês inteiro
consome **1.460 OCPU-horas (97%)** e 8.760 GB-horas (97%): não sobra margem nem para substituir um
nó, porque subir o novo antes de destruir o antigo — que é como o Terraform trabalha — estoura o
teto. A VM única de 1 OCPU/4 GB usa 49% e 32%.

E o corte silencioso é, por si, um dado sobre o tier: uma arquitetura que só fecha usando 97% da
cota é frágil de um jeito que uma que usa metade não é.

Some-se o que o cluster exigiria para entregar **o mesmo resultado**: ingress controller,
cert-manager no lugar do TLS automático do Caddy, storage class e um PersistentVolume preso a um
domínio de disponibilidade, e dois hosts para patchear em vez de um — para orquestrar um serviço
sem estado e um banco. Kubernetes resolve programação de carga em frota, tolerância a falha de nó e
escala elástica; nenhum dos três é problema deste sistema.

### Por que não Argo CD
Argo CD entrega **em Kubernetes**. Sem cluster, a pergunta não chega a existir. Registrado aqui
porque a alternativa foi levantada, e porque o raciocínio é útil: GitOps é uma boa resposta para
"quem mudou o cluster e quando", e aqui essa pergunta é respondida pelo `git log` mais o SHA fixado
no `deploy.env`.

### Por que não Jenkins
O GitHub Actions já faz o CI e roda no mesmo lugar onde o código vive. Jenkins seria **um servidor
a mais para manter e patchear** — num projeto cujo argumento central é ter poucos servidores
(ADR-011 já assumiu o custo de ter um). Trocar um CI gerenciado por um auto-hospedado é aceitar
manutenção e superfície de ataque em troca de nada que este projeto precise.

### Por que a promoção é manual, e não um pipeline GitHub → SSH
Um workflow `workflow_dispatch` que conectasse por SSH daria log auditável e um clique em vez de
dois comandos. O preço seria guardar no GitHub **uma credencial que alcança produção**. Dá para
mitigar (usuário dedicado, `command=` forçado no `authorized_keys`), mas o saldo não fecha: é a
mesma troca que o ADR-009 recusou em outros pontos, por um ganho de ergonomia num deploy que
acontece raramente. Fica registrado como o próximo passo natural **se** a cadência mudar.

## O que ficou de fora (e por quê)
**Watchtower ou qualquer atualização automática de container**: quebraria a promoção deliberada,
que é um controle e não um atrito. **Entrega pull-based** (timer na VM lendo a tag do repositório)
é a alternativa mais segura das automatizadas — nenhuma credencial de entrada — e fica anotada como
evolução; hoje seria uma peça a mais para um deploy manual que leva segundos.

## Consequências
A entrega tem uma propriedade que vale mais que a automação ausente: **ela se verifica**. O script
não declara sucesso por ter rodado `up -d` — ele exige o handshake contra o domínio real, que é a
única checagem capaz de pegar o `421 Invalid Host header` que passaria por um `/healthz` verde. As
duas metades foram ensaiadas contra uma stack local com registro próprio: promoção bem-sucedida, e
falha por Host divergente terminando em `exit 1` com o comando de volta impresso.

O preço é assumido: **um humano no caminho crítico de cada release** e nenhum registro automático de
quem promoveu — o que se sabe é qual SHA está no `deploy.env` da VM. Para um demo que muda pouco, o
humano é o ponto; para um sistema com plantão, seria uma lacuna.
