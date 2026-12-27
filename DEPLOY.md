# Deploy da Kurumi

O repositório é público. Token, URL de banco e chave SSH não entram no git. Eles ficam nos secrets do GitHub, em **Settings → Secrets and variables → Actions** de `daknii/kurumi-bot`.

A Action `Publicar na VPS` (`.github/workflows/deploy.yml`) dispara no push da `main` e também por execução manual. Ela entra na VPS, o servidor grava o `.env` e sobe o container.

## Secrets

| Secret | Obrigatório | O que colocar |
| --- | --- | --- |
| `VPS_SSH_KEY` | sim | Chave privada OpenSSH em base64, numa linha só. O Ignacio envia o valor no privado. |
| `DISCORD_TOKEN` | sim | Token do bot no Discord Developer Portal. |
| `PRIMARY_GUILD_ID` | não | ID do servidor. Vazio sincroniza os comandos em todos os servidores. |
| `DATABASE_URL` | não | URL do Postgres `postgres-dani` na VPS, compartilhado com a Kira. Vazio usa SQLite. |
| `SYNC_COMMANDS_ON_STARTUP` | não | `true` ou `false`. Vazio vale `true`. |
| `LOG_LEVEL` | não | `DEBUG`, `INFO`, `WARNING` ou `ERROR`. Vazio vale `INFO`. |

`DB_PATH` não é secret. No deploy ele fica fixo em `/app/data/kurumi.db`, dentro do volume Docker.

Sem `VPS_SSH_KEY` ou sem `DISCORD_TOKEN`, a Action para antes de mudar o servidor.

## O que a VPS já tem

A máquina `77.216.228.220` já aceita o comando `deploy:kurumi`.

- A chave desse secret só executa esse comando. Ela não abre shell e não publica os outros serviços.
- O clone fica em `/discord/bots/kurumi`, branch `main`.
- O `.env` é gravado nesse diretório, modo `600`, e não volta para o git.
- O script recusa variável fora da lista e recusa token vazio.
- O Postgres de produção é o container `postgres-dani`, na rede Docker `dani_interna`. Ele não publica porta. Os dados ficam em `/discord/bots/dani-dados/postgres`.
- O backup diário grava o banco inteiro em SQL compactado em `/discord/bots/dani-dados/dumps` e apaga arquivos `dani-*.sql.gz` com mais de 30 dias.

## O que o Docker faz

`compose.yaml` sobe um serviço, `bot`.

- A imagem vem do `Dockerfile` (Python 3.12). O processo roda com o usuário `kurumi`.
- O ambiente sai do `.env` escrito no deploy.
- O volume `dados` monta em `/app/data`. O SQLite sobrevive a um rebuild.
- Com `DATABASE_URL` preenchida, o bot usa o Postgres e o volume fica sem uso.
- O bot entra na rede `dani_interna` para alcançar `postgres-dani`.
- O container reinicia sozinho, salvo parada manual. Não publica porta: o bot só fala com o Discord.

## Ordem

1. Criar os secrets na tabela acima. `VPS_SSH_KEY` e `DISCORD_TOKEN` antes do merge.
2. Fazer merge deste pull request na `main`.
3. Abrir a Action **Publicar na VPS** e esperar ela terminar sem erro.
4. Conferir o bot online no Discord.

Cada push seguinte na `main` repete o deploy. Dá para rodar de novo em **Actions → Publicar na VPS → Run workflow** sem um commit novo.

## O que não commitar

- `.env` e qualquer cópia com valor real
- token do Discord
- `DATABASE_URL`
- a chave privada, mesmo em base64
