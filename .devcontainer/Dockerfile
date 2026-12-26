# Dockerfile for the InvenTree devcontainer
# This container is used for development of the InvenTree project, and includes all necessary dependencies for both backend and frontend development.

# Python version should match the production image (contrib/container/Dockerfile)
FROM mcr.microsoft.com/devcontainers/python:3.14-trixie@sha256:80dc8003934b4b734ae187a979a357a1985bf95e2ea2ec23ae39006679e5882f

# InvenTree paths
ENV INVENTREE_HOME="/home/inventree"
ENV INVENTREE_DATA_DIR="${INVENTREE_HOME}/dev"
ENV INVENTREE_STATIC_ROOT="${INVENTREE_DATA_DIR}/static"
ENV INVENTREE_MEDIA_ROOT="${INVENTREE_DATA_DIR}/media"
ENV INVENTREE_BACKUP_DIR="${INVENTREE_DATA_DIR}/backup"
ENV INVENTREE_PLUGIN_DIR="${INVENTREE_DATA_DIR}/plugins"
ENV INVENTREE_CONFIG_FILE="${INVENTREE_DATA_DIR}/config.yaml"
ENV INVENTREE_SECRET_KEY_FILE="${INVENTREE_DATA_DIR}/secret_key.txt"
ENV INVENTREE_OIDC_PRIVATE_KEY_FILE="${INVENTREE_DATA_DIR}/oidc.pem"

# Required for running playwright within devcontainer
ENV DISPLAY=:0
ENV LIBGL_ALWAYS_INDIRECT=1

COPY contrib/container/init.sh ./
RUN chmod +x init.sh

# Install required base packages
RUN apt update && apt install -y \
   python3-dev python3-venv \
   postgresql-client mariadb-client \
   libpango-1.0-0 libcairo2 \
   poppler-utils weasyprint \
   # Build dependencies for python packages which do not provide binary wheels
   # (mysqlclient, mariadb, python-ldap) - matches the production image
   pkg-config build-essential \
   libldap2-dev libsasl2-dev libssl-dev \
   libmariadb-dev

# Install base python requirements (as per the production image)
# Some of these packages (mysqlclient, mariadb, python-ldap) are only available as source distributions,
# so they are compiled here (from hash-pinned sources) when the image is built.
# They are installed into the system site-packages, which the devcontainer venv inherits (--system-site-packages)
COPY contrib/container/requirements.txt /tmp/base_requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/base_requirements.txt && \
   rm /tmp/base_requirements.txt

# Install packages required for frontend development
RUN apt install -y nodejs npm

# Install the required node version - should match the production image (contrib/container/Dockerfile)
RUN npm install -g n --ignore-scripts && n 24

# Install yarn
RUN npm install -g yarn

# Ensure node and yarn are available at the command line
RUN node --version && yarn --version

RUN yarn config set httpTimeout 600000 --home

ENTRYPOINT ["/bin/bash", "./init.sh"]
