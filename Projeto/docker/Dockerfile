# Backend (API, worker e migrate usam esta mesma imagem). Duas etapas: o
# mysqlclient precisa de compilador e dos headers do cliente MySQL para
# compilar, mas a imagem final só leva o resultado (o venv) e a biblioteca de
# runtime, sem build-essential. Menos pacote, menos CVE, imagem menor.
#
# Base fixada por digest: o build de hoje e o de daqui a seis meses partem da
# mesma imagem. Quem atualiza é o Dependabot (ecossistema docker).
FROM python:3.12.15-slim@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1 AS build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    pkg-config \
    default-libmysqlclient-dev \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
COPY requirements.txt .
RUN /opt/venv/bin/pip install --no-cache-dir -r requirements.txt


FROM python:3.12.15-slim@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1

# Vincula o pacote do GHCR ao repositório já no primeiro push.
LABEL org.opencontainers.image.source="https://github.com/AndreVinnisMacambira/Leitor-de-XML"

# Só a lib de runtime do cliente MySQL (Debian trixie: libmariadb3), a que o
# _mysql do mysqlclient carrega. Sem compilador na imagem final.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmariadb3 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# SHA do commit (o workflow de deploy passa --build-arg). Não é segredo.
# Nenhum segredo entra na imagem por ARG/ENV: a configuração de runtime chega
# pelo env_file/environment do compose.
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION

# Não-root, sem login e sem home. O uid fixo (10001) é o dono esperado do
# volume nfe_uploads. O diretório é criado e entregue ao `app` ANTES do USER:
# um volume nomeado novo herda o dono do diretório da imagem. Volume que já
# existia com dono root precisa de um chown único (ver o topo do
# docker-compose.yml).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /tmp/nfe_uploads \
    && chown app:app /tmp/nfe_uploads

WORKDIR /code

# Dono root de propósito: o código só precisa ser lido pelo processo.
COPY . .

USER app

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
