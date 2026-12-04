#!/bin/sh
# Cria o .env.prod com chaves aleatórias.
# Uso: sh deploy/gerar-env.sh <domínio do site> <domínio da API>
set -eu
[ $# -eq 2 ] || { echo "Uso: $0 orcai.exemplo.com.br api.orcai.exemplo.com.br" >&2; exit 1; }
[ ! -e .env.prod ] || { echo ".env.prod já existe. Nada foi alterado." >&2; exit 1; }
umask 077
chave() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
cat > .env.prod <<FIM
SITE_DOMAIN=$1
API_DOMAIN=$2
# Deixe vazio se o servidor já tem um proxy com HTTPS.
COMPOSE_PROFILES=proxy

POSTGRES_PASSWORD=$(chave)
INTERNAL_KEY=$(chave)
SIGNING_KEY=$(chave)

# true: todo visitante entra na mesma conta. false: exige login.
AUTO_LOGIN=true
AUTO_LOGIN_PASSWORD=$(chave)

# Opcionais
CONTACT_EMAIL=
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
MAIL_FROM=
FIM
echo ".env.prod criado. Guarde uma cópia em lugar seguro."
