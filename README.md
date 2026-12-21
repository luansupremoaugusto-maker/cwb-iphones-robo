# Robô de atendimento WhatsApp

Serviço FastAPI para a CWB.IPHONES, com Z-API, Mercado Phone somente leitura,
preços de lacrados vindos do Google Sheets, cálculo de parcelamento no cartão da
máquina física, OpenAI Agents SDK, PostgreSQL e processamento assíncrono por worker.

## Fontes de dados

- Mercado Phone: estoque, disponibilidade, informações do catálogo e anexos/fotos
  dos produtos por `POST` de listagem, sem nenhuma operação de alteração.
- Google Sheets: aba `BOT` para preços de aparelhos novos lacrados.
- `app/installments.py`: cálculo interno do parcelamento de 1x a 18x na máquina física.
- `data/faq.yaml`: endereço, horários, entrega, pagamento, garantia e política
  de atendimento.

A planilha e o endpoint de arquivos são consultados somente com leitura. O robô
não cria, edita ou altera registros no Mercado Phone nem na planilha.

## Mensagens agrupadas

O webhook grava cada evento imediatamente e o worker espera dez segundos após a
última mensagem daquele contato. Mensagens recebidas nesse intervalo são
juntadas em um único contexto, geram uma única chamada ao agente e uma única
resposta.
O prazo pode ser ajustado por `MESSAGE_BATCH_WAIT_SECONDS`.

Quando a Z-API estiver configurada para notificar mensagens enviadas pelo
próprio número, as mensagens manuais do atendimento também entram no histórico
como saídas e no contexto das respostas seguintes. Elas não acionam uma resposta
do robô; se responderem uma mensagem do cliente ainda pendente na mesma janela,
a resposta automática daquela rodada é retida.

## Desenvolvimento local

Com Python 3.11+ instalado:

~~~powershell
uv sync --locked --extra dev
uv run python -m pytest
~~~

O console offline não chama OpenAI, Google, Mercado Phone ou Z-API:

~~~powershell
uv run python scripts/test_console.py
~~~

Para consultar APIs em homologação, use explicitamente:

~~~powershell
uv run python scripts/test_console.py --live
~~~

A API web inicia com:

~~~powershell
$env:PORT = "8000"
uv run python main.py
~~~

## Google Sheets na VPS

A opção mais simples é publicar somente a aba `BOT` como CSV e configurar
`GOOGLE_SHEETS_PUBLIC_CSV_URL` no `.env.local`. Isso não exige chave, conta de
serviço ou projeto no Google Cloud. Como a URL publicada é acessível, use-a
apenas se for aceitável tornar esses preços públicos.

Se a planilha precisar permanecer privada, use uma conta de serviço com acesso de
leitor somente à planilha, salve o JSON em
`secrets/google-service-account.json` e siga
[docs/google-sheets.md](docs/google-sheets.md). A organização precisa permitir a
criação de chaves; caso contrário, peça uma exceção ao administrador ou use a
opção CSV.

O worker atualiza o cache de preços a cada hora. O preço do lacrado vem da aba
`BOT`; o estoque não é deduzido da planilha e continua sendo conferido no
Mercado Phone. Os valores de parcelamento são calculados pelo robô e não dependem
da planilha.

## Fotos dos produtos

Quando o cliente pede a foto de um aparelho, o robô identifica o ID do item no
estoque do Mercado Phone e consulta:

~~~text
POST https://app.mercadophone.tech/api.php?class=ArquivoApiController&method=index
~~~

com `origem=1` (Estoque) e `objetoId` igual ao ID do produto. As URLs HTTPS são
extraídas da resposta, sem salvar ou expor IDs, IMEI, serial ou outros metadados.
Não existe cadastro manual de fotos no projeto. Para não fazer uma chamada por
cada item, os anexos são buscados sob demanda, somente quando o cliente solicita
um modelo.

## Painel administrativo

O painel privado fica em `/admin` no mesmo domínio HTTPS do robô. Configure
`ADMIN_USERNAME`, `ADMIN_PASSWORD` e `ADMIN_CSRF_SECRET` no `.env.local`; se
qualquer uma estiver ausente, o painel permanece desabilitado. Não versione
essas credenciais.

Após o login na tela do painel (Basic Auth também é aceito para integrações), o
site permite atualizar e baixar em CSV ou PDF a mesma lista completa usada pelo robô. Os dois formatos respeitam as categorias selecionadas e separam seminovos, lacrados em estoque para
pronta entrega e lacrados por encomenda. O estoque físico continua sendo
consultado no Mercado Phone; uma linha da planilha fornece preço de lacrado,
mas não prova estoque.

O painel também mostra um resumo das conversas e da saúde das integrações, uma
fila de atendimento humano com a última mensagem registrada e uma auditoria
recente de comandos e eventos. O catálogo pode ser filtrado por categoria,
capacidade, cor, condição, disponibilidade, faixa de preço e fotos.

Cada conversa recebe um protocolo temporário no formato `CWB-00000001`. Em
**Consultar conversa**, informe esse protocolo ou o telefone para abrir a
timeline completa, os contadores de mensagens/erros/handoffs e os eventos
técnicos registrados pelo agente, pela mídia e pelo worker. A consulta é somente
administrativa e fica protegida pela autenticação do painel.

A área de comandos permite assumir, retomar ou fechar uma conversa específica
e liberar todas as conversas em atendimento humano para o robô. O painel mostra
uma prévia do impacto, exige justificativa e confirmação no navegador, e audita
o resultado. `release_all` altera somente `human_pending` e `human_active`;
conversas `closed` permanecem encerradas. O perfil `ADMIN_ROLE=operator` não
pode executar ações em massa; `owner` também pode controlar pausa/manutenção,
revogar sessões e atualizar fontes individualmente. O painel não edita
estoque/preços.

A área **Recuperação pós-viagem** lista conversas humanas antigas e também
conversas `bot_active` antigas que têm histórico de mensagens do cliente, mesmo
quando o robô respondeu por último. A fila protege mensagens recentes por uma
janela configurável, mostra até 50 itens por vez e permite carregar mais. Em cada
conversa, o painel monta um rascunho com o histórico e os dados atuais do robô;
o operador revisa e confirma o envio de uma mensagem por vez. O envio exige
CSRF, verifica se surgiu uma mensagem nova antes de enviar, registra auditoria e
não dispara em massa. A busca consulta toda a fila e reconhece telefones
brasileiros com ou sem o nono dígito. Rascunhos que incluam fotos ficam
bloqueados nesta fila de texto para evitar prometer anexos ausentes.

## Docker na VPS

1. Instale Docker e Docker Compose.
2. Copie o projeto para a VPS.
3. Crie `.env.local` e defina `DOMAIN` e uma senha forte em `POSTGRES_PASSWORD`.
4. Se usar a opção privada, copie também
   `secrets/google-service-account.json`.
5. Aponte o DNS do domínio para o IP da VPS.
6. Valide a configuraÃ§Ã£o e execute usando explicitamente `.env.local` para que
   as variÃ¡veis do Compose tambÃ©m sejam interpoladas:

~~~bash
docker compose --env-file .env.local config
docker compose --env-file .env.local build
docker compose --env-file .env.local up -d
docker compose --env-file .env.local logs -f app worker
~~~

O Caddy termina HTTPS para o domínio configurado. O webhook a cadastrar na Z-API
é:

~~~text
https://SEU_DOMINIO/webhooks/zapi/SEU_WEBHOOK_SECRET
~~~

## Segurança e escopo

O cliente Mercado Phone usa `GET` para lojas/estoque/catálogo e o `POST` de
listagem de arquivos somente para leitura. O histórico, eventos e filas ficam no
banco, com limpeza após `RETENTION_DAYS` (padrão de 30 dias). O agente recebe
somente as mensagens das últimas 12 horas como contexto da conversa; mensagens
mais antigas continuam disponíveis no histórico até a limpeza. Áudios e imagens
recebidos do cliente são removidos após o processamento.

Mantenha `OUTBOUND_MODE=disabled` durante a validaÃ§Ã£o estrutural. Depois use
`OUTBOUND_MODE=test_only` e preencha `TEST_PHONES` para testar um telefone
autorizado. Somente apÃ³s os testes de aceite mude para `OUTBOUND_MODE=live`.
NÃ£o execute simultaneamente outra versÃ£o do robÃ´ apontando para o mesmo webhook.
## Planejamento de respostas a ofertas

OFFER_PLANNING_ENABLED=true ativa a interpretação de pedidos sobre uma oferta recente de iPhone. Para voltar ao fluxo anterior, defina OFFER_PLANNING_ENABLED=false no ambiente do serviço e recrie os processos do aplicativo e do worker com essa configuração. Não há migração de banco. A opção controla somente o novo planejador.

O histórico já segregado por cliente fornece até 12 mensagens das últimas 12 horas. O contexto é reconstruído por turno. O planejador reconhece linhas completas do catálogo com modelo, cor, capacidade, condição e preço. Não recebe os preços antigos nem as URLs. Uma nova lista substitui a anterior. A entrada anterior só é usada mediante pedido explícito. Uma mensagem com imagem ou citação explícita continua nas rotas especializadas.

O modelo escolhe ações de catálogo, fotos e simulação para uma oferta por vez. A validação exige compatibilidade com o texto e com a unidade atual. Um plano ambíguo, inválido ou sem resposta em 12 segundos gera um pedido de confirmação. As regras de avaliação, transferência e parcelamento continuam no código.

O painel de uso mostra as etapas offer_plan_low e offer_plan_medium. Compare chamadas, duração média, falhas e tokens por modelo. O valor estimado em USD usa os preços padrão do GPT-6 Luna de US$ 0,10 para entrada, US$ 0,01 para entrada em cache e US$ 0,50 para saída por milhão de tokens. Não inclui custos de gravação de cache ou diferenças de faixa de serviço. Verifique as tarifas em [OpenAI](https://developers.openai.com/api/docs/models/gpt-6-luna). Outros modelos ou registros incompletos não recebem estimativa.

## Assistência contextual e consumo

As opções a seguir vêm habilitadas. Use false no ambiente do aplicativo e do worker e recrie os processos para desligar uma função. A mudança dispensa migração.

| Variável | Efeito |
| --- | --- |
| SERVICE_PLANNING_ENABLED | Ativa a seleção de políticas, recomendações e ficha por respostas parciais |
| DIRECT_EXECUTION_ENABLED | Reaproveita intenções validadas antes de chamar o agente geral |
| TRADE_PROFILE_ENABLED | Após o envio do formulário, identifica campos com evidências literais do cliente. A avaliação de preço permanece humana |
| STRUCTURED_IMAGES_ENABLED | Extrai atributos visíveis na própria chamada de visão |
| CONTEXT_PAYMENTS_ENABLED | Amplia o planejador de ofertas para divisão entre Pix e cartão. Requer OFFER_PLANNING_ENABLED |
| POLICY_PLANNING_ENABLED | Combina tópicos aprovados de FAQ, entrega, retirada e visita |
| SALES_ADVICE_ENABLED | Interpreta preferências e objeções para selecionar até três iPhones elegíveis |
| ADAPTIVE_USAGE_ENABLED | Reduz esforço e desativa planos opcionais ao atingir o limiar por atendimento |

CONVERSATION_SOFT_TOKENS tem valor inicial 12000. O cálculo soma tokens conhecidos dos lotes respondidos nas últimas 12 horas do mesmo protocolo e telefone e os tokens já observados no lote atual. O limiar não é um bloqueio financeiro. Uma chamada pode ultrapassá-lo. Chamadas sem contagem são registradas separadamente. O atendimento mantém as regras locais e pode recorrer ao agente com esforço baixo. O consumo por lote fica no evento agent_response (llm_tokens, llm_requests, llm_duration_ms, llm_unknown_calls, llm_session_tokens, llm_economy). Acompanhe custo estimado por etapa no painel. Para comparar com a meta de 20%, use janelas equivalentes de volume e perfil de atendimentos, normalizando o gasto por protocolo. A meta depende de medições reais.
