# orcai-back

API, servidor MCP, autorização OAuth e compilador Typst do Orçaí. Python 3.13.

| Pasta | O que tem |
|---|---|
| `app/files.py` | Regras de negócio. A web e o MCP usam este módulo. |
| `app/document.py` | Formato e validação dos dados do orçamento. |
| `app/mcp_server.py` | Ferramentas MCP, em `/mcp` (Streamable HTTP). |
| `app/upload.py` | Link temporário para enviar imagens, criado pelo MCP. |
| `app/safefetch.py` | Download HTTPS que não acessa redes internas. |
| `app/oauth.py` | OAuth 2.1: CIMD, registro dinâmico, PKCE, `iss`, rotação de refresh token. |
| `app/api.py` | API interna do front (`/api`, com chave interna). |
| `compiler/` | Compilador: container sem rede, falado por socket Unix. |
| `templates/` | Templates: `main.typ` (design) e `dados.json` (conteúdo). |

Subir: `make up`. Testar (com tudo no ar): `make test`. E-mails locais: http://localhost:8025.

## Regras importantes

- Uma alteração só é salva se compilar. A prévia é sempre a última versão válida.
- Cada alteração gera uma versão automática (ficam as 100 últimas). As versões com nome não expiram.
- Imagens pertencem a um arquivo. O compilador recebe só os dados daquele arquivo.
- Trocar a versão do Typst: mude `TYPST_VERSION` e os hashes em `compiler/Dockerfile` e rode os testes.

## Login desligado

Com `AUTO_LOGIN=true` (padrão), o site entra sozinho em uma conta única, e a tela `/entrar` vem preenchida.
Todo visitante vê, altera e exclui os mesmos arquivos. Para exigir login, use `AUTO_LOGIN=false` no `.env`
e exclua a conta `AUTO_LOGIN_EMAIL` ou troque a senha dela.

## Produção com Docker

Precisa de um servidor Linux com Docker, as portas 80 e 443 livres e dois domínios apontados para ele.

```
git clone https://github.com/dcn-orcai/orcai-back.git
git clone https://github.com/dcn-orcai/orcai-front.git
cd orcai-back
sh deploy/gerar-env.sh orcai.exemplo.com.br api.orcai.exemplo.com.br
make prod-up
```

O `compose.prod.yaml` sobe tudo: site, API, compilador, banco, backup e Caddy (HTTPS automático).
O endereço MCP é `https://<domínio da API>/mcp`.

- **Atualizar:** `git pull` nos dois repositórios e `make prod-up`. As migrações rodam sozinhas.
- **Já tem proxy:** deixe `COMPOSE_PROFILES=` vazio. O site fica em `127.0.0.1:8800` e a API em `127.0.0.1:8801`
  (mude com `SITE_PORT` e `API_PORT`). O proxy deve manter o `Host`, enviar `X-Forwarded-For`, aceitar 8 MB
  e bloquear `/api` no domínio da API.
- **Imagens prontas:** defina `API_IMAGE`, `COMPILER_IMAGE` e `FRONT_IMAGE` para usar um registro.
- **Não mude `POSTGRES_PASSWORD` depois do primeiro início.** O banco guarda a senha inicial.
- O limite de requisições fica em memória: rode um container da API.
- Migração nova: `alembic revision --autogenerate -m "..."`.

### Backup

Um por dia, por 30 dias, no volume `orcai_backups`. Copie esse volume para outro lugar. Para restaurar
(troca todos os dados atuais):

```
C="docker compose -f compose.prod.yaml --env-file .env.prod"
$C stop api front
$C exec backup sh -c 'pg_restore --clean --if-exists -d orcai /backups/orcai-AAAA-MM-DD.dump'
$C start api front
```
