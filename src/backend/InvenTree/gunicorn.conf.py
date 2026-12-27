"""Gunicorn configuration for InvenTree.

This single file is shared by all installation methods (docker, package and bare metal).
Settings can be adjusted with environment variables, so the file itself does not need to be edited.
"""

import logging
import multiprocessing
import os


def _env_flag(name: str):
    """Read a boolean environment variable."""
    value = os.environ.get(name, str(True))
    return value.strip().lower() in ['1', 'y', 'yes', 't', 'true', 'on']


# Logger configuration
GUNICORN_ACCESS_LOG = _env_flag('INVENTREE_GUNICORN_ACCESS_LOG')
GUNICORN_ERROR_LOG = _env_flag('INVENTREE_GUNICORN_ERROR_LOG')

logger = logging.getLogger('inventree')
accesslog = '-' if GUNICORN_ACCESS_LOG else None
errorlog = '-' if GUNICORN_ERROR_LOG else None
loglevel = os.environ.get('INVENTREE_LOG_LEVEL', 'warning').lower()
capture_output = GUNICORN_ERROR_LOG

# Default bind address - a '-b' / '--bind' argument on the command line takes precedence
bind = '{}:{}'.format(
    os.environ.get('INVENTREE_WEB_ADDR', '0.0.0.0'),
    os.environ.get('INVENTREE_WEB_PORT', '8000'),
)

# Worker configuration
#  TODO: Implement support for gevent
# worker_class = 'gevent'  # Allow multi-threading support
# Write temp file to RAM (faster) - where available
if os.path.isdir('/dev/shm'):
    worker_tmp_dir = '/dev/shm'
threads = 4


# Worker timeout (default = 90 seconds)
timeout = int(os.environ.get('INVENTREE_GUNICORN_TIMEOUT', '90'))

# Number of worker processes
workers = os.environ.get('INVENTREE_GUNICORN_WORKERS', None)

if workers is not None:
    try:
        workers = int(workers)
    except ValueError:
        workers = None

if workers is None:
    workers = multiprocessing.cpu_count() * 2 + 1

logger.info('Starting gunicorn server with %s workers', workers)

max_requests = 1000
max_requests_jitter = 50

# preload app so that the ready functions are only executed once
preload_app = True


def post_fork(server, worker):
    """Post-fork hook called after each worker process is forked."""
    from django.db import connections

    # Close any DB connections inherited from the master process — PostgreSQL
    # connections are not fork-safe, so each worker must open its own.
    connections.close_all()

    from django.conf import settings

    if not settings.TRACING_ENABLED:
        return

    # Instrument gunicorm
    from InvenTree.tracing import setup_instruments, setup_tracing

    # Run tracing/logging instrumentation
    setup_tracing(**settings.TRACING_DETAILS)
    setup_instruments(settings.DB_ENGINE)
