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

## Produção

- Use um proxy com HTTPS na frente e `ENVIRONMENT=production`. A API não inicia com HTTP ou chaves locais.
- Defina `FORWARDED_ALLOW_IPS` com o IP do proxy. Não publique `/api` na internet.
- Troque a senha do Postgres. Copie o volume `backups` para outro lugar.
- O limite de requisições fica em memória: rode um processo da API.
- Migração nova: `alembic revision --autogenerate -m "..."`.
