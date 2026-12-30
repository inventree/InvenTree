#!/bin/bash
#
# packager.io postinstall script
#

echo "# POI01| Running postinstall script - start - $(date)"
exec > >(tee ${APP_HOME}/log/setup_$(date +"%F_%H_%M_%S").log) 2>&1

PATH=${APP_HOME}/env/bin:${APP_HOME}/:/sbin:/bin:/usr/sbin:/usr/bin:

# import functions
echo "# POI01| Importing functions"
. ${APP_HOME}/contrib/packager.io/functions.sh
echo "# POI01| Functions imported"

# Envs that should be passed to setup commands
export SETUP_ENVS=PATH,APP_HOME,INVENTREE_MEDIA_ROOT,INVENTREE_STATIC_ROOT,INVENTREE_BACKUP_DIR,INVENTREE_PLUGINS_ENABLED,INVENTREE_PLUGIN_FILE,INVENTREE_CONFIG_FILE,INVENTREE_SECRET_KEY_FILE,INVENTREE_DB_ENGINE,INVENTREE_DB_NAME,INVENTREE_DB_USER,INVENTREE_DB_PASSWORD,INVENTREE_DB_HOST,INVENTREE_DB_PORT,INVENTREE_ADMIN_USER,INVENTREE_ADMIN_EMAIL,INVENTREE_ADMIN_PASSWORD,INVENTREE_SITE_URL,SETUP_NGINX_FILE,SETUP_ADMIN_PASSWORD_FILE,SETUP_NO_CALLS,SETUP_DEBUG,SETUP_EXTRA_PIP,SETUP_PYTHON,SETUP_ADMIN_NOCREATION,SETUP_INITIALIZING

# Get the envs
detect_local_env

# default config
export CONF_DIR=/etc/inventree
export DATA_DIR=${APP_HOME}/data
# Setup variables
export SETUP_NGINX_FILE=${SETUP_NGINX_FILE:-/etc/nginx/sites-enabled/inventree.conf}
export SETUP_ADMIN_PASSWORD_FILE=${CONF_DIR}/admin_password.txt
export SETUP_NO_CALLS=${SETUP_NO_CALLS:-false}
if [[ -n "${INVENTREE_SITE_URL}" ]] || [[ -n "$(inventree config:get INVENTREE_SITE_URL)" ]]; then
  # The public IP address is only required to determine a default site URL - not if provided, or already saved (update)
  export SETUP_NO_CALLS=true
fi
export SETUP_PYTHON=${SETUP_PYTHON:-python3.12}
export SETUP_ADMIN_NOCREATION=${SETUP_ADMIN_NOCREATION:-false}
# SETUP_DEBUG can be set to get debug info
# SETUP_EXTRA_PIP can be set to install extra pip packages
# SETUP_PYTHON can be set to use a different python version
export SETUP_INITIALIZING=1

# get base info
detect_ip
detect_envs
detect_docker
detect_initcmd
detect_python

# Check if we are updating and need to alert
echo "# POI08| Checking if update checks are needed"
if [[ -z "$2" ]]; then
  echo "# POI08| Normal install - no need for checks"
else
  update_checks $2
fi

# set up python environment and nginx
setup_environment "$2"
create_admin

# run updates
stop_inventree
update_or_install
# Write config file
if [[ "${SETUP_CONF_LOADED}" = "true" ]]; then
  set_env
fi
set_site
export SETUP_INITIALIZING=0
# create and start processes
start_inventree

# show info
final_message
echo "# POI17| Running postinstall script - done - $(date)"
