# Exportação privada do estoque para Stories

O comando usa a mesma seleção e ordem do catálogo administrativo, apenas
seminovos e lacrados em estoque. Ele lê o Mercado Phone sem escrever na origem,
não consulta clientes ou WhatsApp, não envia fotos, não expõe nova rota HTTP e
não inclui encomendas, IMEI, números de série ou IDs internos. O destino é uma
aba dedicada e privada no Drive. Não use uma aba com edição manual: cada
exportação troca integralmente suas primeiras dez colunas, incluindo a linha de
data UTC e quantidade. A data é do estoque recém-consultado, não a data de um
cache anterior. Uma consulta bem-sucedida sem unidades produz um estoque vazio;
uma consulta que falha não atualiza a planilha.

## Configuração na VPS

1. Crie uma planilha exclusiva e privada. Habilite a Google Sheets API no
   projeto associado à identidade de automação. Conceda acesso de Editor
   **somente dessa planilha** a uma identidade dedicada, sem acesso ao restante
   do Drive ou à aba BOT.
2. Configure a identidade via federação de identidade de carga de trabalho
   com representação de uma conta de serviço, se o ambiente oferecer essa
   opção. Outra alternativa é uma conta de serviço dedicada cujo arquivo de
   credencial tenha sido provisionado pelo administrador conforme a política
   da organização. Não use a senha de um administrador, não compartilhe o
   arquivo em chat ou no GitHub, não publique a planilha e não altere a
   política da organização só para habilitar chaves.
3. Instale o arquivo de configuração ou credenciais no diretório protegido
   `secrets/` da VPS, já montado em modo leitura no container. No
   `.env.local`, use os valores aplicáveis à instalação:

   ```dotenv
   STORIES_EXPORT_SPREADSHEET_ID=<id do arquivo privado>
   STORIES_EXPORT_TAB_ID=<gid numérico da aba dedicada>
   STORIES_EXPORT_GOOGLE_CREDENTIALS_FILE=/run/secrets/stories-google.json
   ```

4. Após instalar o código na VPS, teste fora do processo que atende os clientes:

   ```bash
   cd /opt/cwb-iphones
   docker compose --env-file .env.local run --rm --no-deps -T worker python -m app.stories_stock_export
   ```

   Confira a data UTC, a quantidade e algumas linhas contra o painel; garanta
   que a aba continue privada. A identidade do conector que lê o arquivo precisa
   enxergar a planilha. A coluna de condição pode indicar cobertura Apple;
   datas de garantia não são fornecidas pelo catálogo e não devem ser inferidas.

5. Agende o mesmo comando no servidor para 21h55 em America/Sao_Paulo (00h55
   UTC do dia seguinte se o cron estiver em UTC). Use um agendador com timezone
   explícito ou confirme a timezone efetiva antes de instalar a regra. Não
   agende o renderizador até confirmar uma exportação real bem-sucedida.
   O renderizador deve rejeitar uma exportação anterior à janela do dia e
   confirmar que o número de linhas bate com a quantidade informada.
