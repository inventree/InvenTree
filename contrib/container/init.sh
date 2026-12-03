#!/bin/bash

# exit when any command fails
set -e
# Default values if env vars not set
PUID=${PUID:-1000}
PGID=${PGID:-1000}

# Update existing IDs if they differ
groupmod -o -g "$PGID" inventree
usermod -o -u "$PUID" -g "$PGID" inventree

# Required to suppress some git errors further down the line
if command -v git &> /dev/null; then
    gosu inventree git config --global --add safe.directory /home/***
fi

# Create required directory structure (if it does not already exist)
if [[ ! -d "$INVENTREE_STATIC_ROOT" ]]; then
    echo "INFO: Creating directory $INVENTREE_STATIC_ROOT"
    gosu inventree mkdir -p $INVENTREE_STATIC_ROOT
fi

if [[ ! -d "$INVENTREE_MEDIA_ROOT" ]]; then
    echo "INFO: Creating directory $INVENTREE_MEDIA_ROOT"
    gosu inventree mkdir -p $INVENTREE_MEDIA_ROOT
fi

if [[ ! -d "$INVENTREE_BACKUP_DIR" ]]; then
    echo "INFO: Creating directory $INVENTREE_BACKUP_DIR"
    gosu inventree mkdir -p $INVENTREE_BACKUP_DIR
fi

# Check if "config.yaml" has been copied into the correct location
if [[ ! -f "$INVENTREE_CONFIG_FILE" ]]; then
    echo "INFO: Copying config file from $INVENTREE_BACKEND_DIR/InvenTree/config_template.yml to $INVENTREE_CONFIG_FILE"
    gosu inventree cp $INVENTREE_BACKEND_DIR/InvenTree/config_template.yaml $INVENTREE_CONFIG_FILE
fi

# Ensure ownership of data directory unless user is root
if [ -n "$PUID" ]; then
    chown -R "$PUID:$PGID" "${INVENTREE_DATA_DIR}"
fi
echo "Running InveTree as Docker user '$(id inventree)'"

# Setup a python virtual environment
# This should be done on the *mounted* filesystem,
# so that the installed modules persist!
if [[ -n "$INVENTREE_PY_ENV" ]]; then

    if [[ -d "$INVENTREE_PY_ENV" ]]; then
        # venv already exists
        echo "INFO: Using Python virtual environment: ${INVENTREE_PY_ENV}"
        source ${INVENTREE_PY_ENV}/bin/activate
    else
        # Setup a virtual environment (within the provided directory)
        echo "INFO: Running first time setup for python environment"
        python3 -m venv ${INVENTREE_PY_ENV} --system-site-packages --upgrade-deps

        # Ensure invoke tool is installed locally
        source ${INVENTREE_PY_ENV}/bin/activate
        python3 -m pip install --ignore-installed --upgrade invoke
    fi

fi

cd ${INVENTREE_HOME}

# Launch the CMD *after* the ENTRYPOINT completes
exec gosu inventree "$@"
