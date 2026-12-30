#!/bin/bash
set -e

echo "Running postCreateCommand.sh ..."

# Avoiding Dubious Ownership in Dev Containers for setup commands that use git
git config --global --add safe.directory /home/inventree

# create venv
VENV_DIR=/home/inventree/dev/venv
VENV_ARGS="--system-site-packages --upgrade-deps"

# If an existing venv was created with a different python version (e.g. after the base image was updated),
# it cannot be reused - recreate it from scratch
PY_VERSION=$(python3 -c 'import sys; print("{}.{}".format(*sys.version_info[:2]))')
if [[ -f "$VENV_DIR/pyvenv.cfg" ]] && ! grep -Eq "^version(_info)? = ${PY_VERSION//./\\.}\." "$VENV_DIR/pyvenv.cfg"; then
    echo "Existing venv does not match python ${PY_VERSION} - recreating"
    VENV_ARGS="$VENV_ARGS --clear"
fi

python3 -m venv "$VENV_DIR" $VENV_ARGS
. "$VENV_DIR/bin/activate"

# remove existing gitconfig created by "Avoiding Dubious Ownership" step
# so that it gets copied from host to the container to have your global
# git config in container
rm -f /home/vscode/.gitconfig

# Fix issue related to CFFI version mismatch
pip uninstall cffi -y
sudo apt remove --purge -y python3-cffi
pip install --only-binary :all: --no-cache-dir --force-reinstall --ignore-installed cffi

# Upgrade pip
python3 -m pip install --upgrade pip

# Ensure the correct invoke is available
pip3 install --only-binary :all: --ignore-installed --upgrade invoke Pillow

# Note: base level packages (contrib/container/requirements.txt) are installed when the image is built

# Run initial InvenTree server setup
invoke update -s

# Configure dev environment
invoke dev.setup-dev

# Install required frontend packages
invoke int.frontend-install
