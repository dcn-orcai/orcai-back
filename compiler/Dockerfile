FROM python:3.13-slim-bookworm
# Versão fixa do Typst (RNF-25). Rode `make test` antes de trocar.
ARG TYPST_VERSION=0.15.1
ARG TARGETARCH=amd64
RUN apt-get update && apt-get install -y --no-install-recommends curl xz-utils fonts-liberation2 ca-certificates \
 && case "$TARGETARCH" in \
      amd64) A=x86_64;  H=a6d077d0a95eed5a2eba715b2dae06be954f624ccbf85758a03f389ded33118c ;; \
      arm64) A=aarch64; H=5aa8d74a3d906e60ea12a66ac2f37f8eef1b14cbad7182a745e393a10c23dcee ;; \
      *) echo "arquitetura sem suporte: $TARGETARCH"; exit 1 ;; esac \
 && curl -fsSL -o /tmp/t.tar.xz "https://github.com/typst/typst/releases/download/v${TYPST_VERSION}/typst-${A}-unknown-linux-musl.tar.xz" \
 && echo "$H  /tmp/t.tar.xz" | sha256sum -c - \
 && tar -xJf /tmp/t.tar.xz -C /tmp && mv /tmp/typst-*/typst /usr/local/bin/typst \
 && rm -rf /tmp/* && apt-get purge -y curl xz-utils && apt-get autoremove -y && rm -rf /var/lib/apt/lists/* \
 && useradd -u 10001 -M orcai && mkdir -p /run/orcai /opt/packages && chown orcai /run/orcai
COPY packages /opt/packages
COPY server.py /srv/server.py
USER orcai
CMD ["python", "-u", "/srv/server.py"]
