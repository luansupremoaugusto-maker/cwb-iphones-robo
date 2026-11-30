# Implantação na VPS

## Preparação

- DNS A/AAAA do domínio apontando para a VPS.
- Docker Engine e Docker Compose Plugin instalados.
- `.env.local` criado com permissão restrita e sem commit.
- `DOMAIN` definido para o domínio público.
- `ZAPI_WEBHOOK_SECRET` definido como segredo aleatório exclusivo, com pelo menos 32 caracteres.
- `POSTGRES_PASSWORD` forte definido no ambiente usado pelo Compose.
- Chave Mercado Phone limitada à loja `X-Unit-Id=2620` e credenciais Z-API configuradas.
- Conta de serviço Google criada, com a Sheets API ativa e acesso **Leitor** somente
  à planilha de preços.
- Arquivo da conta de serviço salvo em
  `secrets/google-service-account.json`.
- `ADMIN_USERNAME`, `ADMIN_PASSWORD` e `ADMIN_CSRF_SECRET` definidos no
  `.env.local` para habilitar o painel administrativo privado.

## Subida

~~~bash
docker compose build
docker compose up -d
docker compose ps
docker compose logs --tail=100 app worker caddy
~~~

Valide `https://SEU_DOMINIO/health` e `https://SEU_DOMINIO/ready`. O endpoint
`ready` só fica pronto quando banco, OpenAI, Mercado Phone, Google Sheets e Z-API
estiverem configurados.

Em produção, o workflow Deploy VPS usa `scripts/rollout-vps.sh` para atualizar
as duas instâncias web em sequência. O Caddy passa a preferir a instância de
reserva após ela passar no `/ready`, enquanto a principal é atualizada. Depois
volta a preferir a principal e atualiza o worker. Durante a troca do worker, os
webhooks continuam entrando na fila persistente. Para uma atualização manual
de uma VPS em operação, use o mesmo script a partir da raiz do projeto.

## Webhook

Cadastre na Z-API:

~~~text
https://SEU_DOMINIO/webhooks/zapi/SEU_WEBHOOK_SECRET
~~~

Use `ZAPI_EXPECTED_INSTANCE_ID` quando a conta tiver mais de uma instância.
O webhook não aceita segredo ausente ou o valor de exemplo. Cadastre na Z-API o
mesmo segredo aleatório configurado em `ZAPI_WEBHOOK_SECRET`; não reutilize esse
segredo em outras integrações. Corpos HTTP acima de `MAX_REQUEST_BODY_BYTES`
(1 MB por padrão) são rejeitados tanto pelo Caddy quanto pela aplicação, antes
do parse do JSON. A diretiva do Caddy requer a versão 2.10 ou superior.

Na configuração de webhook da instância, habilite também o envio de mensagens
**enviadas por mim** (a Z-API chama essa opção de notificar mensagens enviadas
pelo próprio número). Mantenha o mesmo endereço acima. No painel, essa opção fica
na configuração do webhook `Ao receber`; pela API, use o endpoint
`PUT /instances/{INSTANCE_ID}/token/{TOKEN}/update-webhook-received-delivery`,
com o header `Client-Token` e o corpo `{"value":"URL_DO_WEBHOOK"}`. Consulte a
[documentação da Z-API](https://z-api-docs.vercel.app/webhooks/on-message-received).

Mensagens manuais serão registradas no histórico como `Atendimento (manual)` e
usadas como contexto nas respostas seguintes; elas não iniciam uma resposta do
robô. Se uma mensagem do cliente ainda estiver aguardando na janela de
agrupamento quando você responder manualmente, o robô registra a mensagem do
cliente e segura a resposta automática daquela rodada. Ecos de mensagens
enviadas pela API do robô são ignorados para evitar duplicatas. Grupos,
newsletters e respostas a status continuam ignorados.

## Painel administrativo

Acesse `https://SEU_DOMINIO/admin` e informe as credenciais na tela de login
configuradas no `.env.local`. HTTP Basic Auth continua aceito para integrações.
A página consulta o catálogo pelo mesmo caminho
do robô, mostra seminovos, lacrados em pronta entrega e lacrados por encomenda,
e permite baixar `catalogo-disponiveis.csv` ou `catalogo-disponiveis.pdf`. Os dois
formatos respeitam as categorias selecionadas no painel.

O painel mostra ainda o resumo dos estados das conversas, a saúde do banco e das
integrações, a fila de atendimento humano com a última mensagem e uma auditoria
recente. Os botões da fila apenas preparam o comando correspondente; a execução
continua exigindo confirmação no navegador.

O painel também oferece `Assumir conversa`, `Retomar conversa para o robô`,
`Fechar conversa` e `Liberar todos os clientes`. Os três primeiros exigem o
telefone da conversa; o último libera apenas `human_pending` e `human_active` e
preserva `closed` (`release_all`). Antes da execução, o painel mostra a prévia
do impacto, pede justificativa e exige confirmação; tudo fica auditado.

O perfil definido em `ADMIN_ROLE` pode ser `owner` (controle completo) ou
`operator` (comandos individuais). O proprietário também pode pausar o robô,
ativar manutenção, revogar sessões de navegador, acompanhar falhas recentes e
atualizar Mercado Phone/Google Sheets separadamente. Enquanto o estado global
estiver pausado ou em manutenção, as mensagens recebidas são armazenadas e
aguardam processamento; nenhuma resposta automática é enviada.

Mantenha o domínio atrás de HTTPS e nunca coloque as credenciais administrativas
na URL ou no repositório. Se as três variáveis não estiverem preenchidas, as
rotas `/admin` ficam desabilitadas.

## Operação segura

- Mantenha `OUTBOUND_MODE=disabled` durante os testes.
- Use `test_only` e preencha `TEST_PHONES` antes do primeiro teste de envio.
- Só use `live` depois de revisar o FAQ e o fluxo de handoff.
- Os comandos de atendente são enviados por um telefone em `ADMIN_PHONES`:
  `#assumir 5511999999999`, `#retomar 5511999999999`, `#fechar 5511999999999`.
- Para reativar de uma vez todas as conversas em `human_pending` ou `human_active`,
  use `#retomar_todos` (alias: `#liberar_todos`). Conversas `closed` permanecem
  encerradas.
- O comando em massa só funciona para telefones cadastrados em `ADMIN_PHONES`.
- Faça backup do PostgreSQL e monitore os logs de erro, os refreshes da planilha
  e os callbacks da Z-API.
