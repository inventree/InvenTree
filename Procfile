# Web process: gunicorn
# Only accepts local connections (via nginx) by default - set INVENTREE_WEB_ADDR to change this
web: env/bin/gunicorn --chdir $APP_HOME/src/backend/InvenTree -c src/backend/InvenTree/gunicorn.conf.py InvenTree.wsgi -b ${INVENTREE_WEB_ADDR:-127.0.0.1}:$PORT
# Worker process: qcluster
worker: env/bin/python src/backend/InvenTree/manage.py qcluster
# Invoke commands
invoke: echo "" | echo "" && . env/bin/activate && invoke
# CLI: Provided for backwards compatibility
cli: echo "" | echo "" && . env/bin/activate && invoke
