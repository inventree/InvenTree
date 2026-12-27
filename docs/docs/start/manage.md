---
title: Managing InvenTree
---

## Managing InvenTree

This page describes how to start, stop and restart an existing InvenTree installation, how to check that it is working correctly, and where to find the logs and other files. Select your installation method in the tabs below.

An InvenTree installation consists of a number of [processes](./processes.md), which are managed differently for each installation method:

=== "Docker"

    Each process runs in a separate container, managed by [docker compose](./docker.md#containers).

    !!! tip "Docker Directory"
        All `docker compose` commands must be performed in the same directory as the [docker-compose.yml file](./docker_install.md#required-files)

=== "Package Installer"

    The web server and background worker run as [system services](./installer.md#services), which are created by the installer. The proxy server is provided by `nginx`.

=== "Bare Metal"

    The web server and background worker run as [systemd services](./bare_metal.md#process-manager). The proxy server is provided by `nginx`.

    !!! info "Service Manager"
        The commands on this page assume that you are using the provided [systemd service files](./install.md#install-service-files). If you manage the InvenTree processes in a different way, refer to the documentation for your process manager.

## Check Status

Check whether the InvenTree processes are running:

=== "Docker"

    ```
    docker compose ps --all
    ```

=== "Package Installer"

    ```
    systemctl status 'inventree*'
    ```

=== "Bare Metal"

    ```
    systemctl status 'inventree*'
    ```

If a process is not running, check the [server logs](#server-logs) for errors.

## Health Checks

The [status commands](#check-status) show whether each process is *running*, but a running process is not necessarily working correctly. Use the following health checks to confirm that InvenTree is responding.

### Web Server

=== "Docker"

    ```
    docker compose exec inventree-server {{ invoke("server-health") }}
    ```

=== "Package Installer"

    The web server uses port 6000, so the address must be specified:

    ```
    {{ invoke("server-health --address http://localhost:6000", "installer") }}
    ```

=== "Bare Metal"

    As the `inventree` user, with the virtual environment activated:

    ```
    {{ invoke("server-health") }}
    ```

By default, this command checks the address `http://localhost:8000`. If the web server uses a different port, specify it with the `--address` option.

### Background Worker

{# Do not use the "invoke_tabs" macro here: for Docker, the command must run inside the existing container (exec), not a new one (run) #}

=== "Docker"

    ```
    docker compose exec inventree-worker {{ invoke("worker-health") }}
    ```

    !!! info "Running Container"
        This command uses `docker compose exec`, as it must run inside the *existing* worker container. A new container (started with `docker compose run`) cannot access the status of the worker.

=== "Package Installer"

    ```
    {{ invoke("worker-health", "installer") }}
    ```

=== "Bare Metal"

    ```
    {{ invoke("worker-health") }}
    ```

    !!! info "Virtual Environment"
        Run this command as the `inventree` user, from the InvenTree source directory, with the Python virtual environment activated.

The `{{ invoke("worker-health") }}` command checks that the background worker has recently completed a scheduled task (which runs every minute). This detects a worker which has stalled, even if the process is still running.

Both health check commands exit with status code `0` when healthy, or `1` when unhealthy, so they can be used in scripts.

### External Monitoring

External monitoring tools can use the `/api/system/health/` address of your InvenTree server (e.g. `https://inventree.example.com/api/system/health/`), which does not require a login. It returns status code `200` when the web server is ready, or `503` while it is still loading. This address does not check the background worker.

## Start InvenTree

=== "Docker"

    ```
    docker compose up -d
    ```

=== "Package Installer"

    ```
    sudo systemctl start inventree
    ```

=== "Bare Metal"

    ```
    sudo systemctl start inventree
    ```

InvenTree is also started automatically when the machine is started.

## Stop InvenTree

=== "Docker"

    ```
    docker compose down
    ```

    This stops all containers, including the database. To stop InvenTree but leave the database running, use `docker compose stop inventree-server inventree-worker` instead.

=== "Package Installer"

    ```
    sudo systemctl stop inventree
    ```

=== "Bare Metal"

    ```
    sudo systemctl stop inventree
    ```

## Restart InvenTree

Restart the web server and background worker:

=== "Docker"

    ```
    docker compose restart inventree-server inventree-worker
    ```

    !!! warning "Environment Variables"
        This command does not apply changes to the `.env` or `docker-compose.yml` files. After editing these files, run `docker compose up -d` instead.

=== "Package Installer"

    ```
    sudo systemctl restart inventree
    ```

=== "Bare Metal"

    ```
    sudo systemctl restart inventree
    ```

A restart is required after:

- Changing the [InvenTree configuration](./config.md#changing-configuration-options)
- Making some [changes to plugins](../plugins/install.md#restart-required)

!!! info "Updating InvenTree"
    Restarting InvenTree does not install a new version. To update InvenTree, refer to the [update guide](./update.md).

### Restart a Single Process

To restart only the web server:

=== "Docker"

    ```
    docker compose restart inventree-server
    ```

=== "Package Installer"

    ```
    sudo inventree restart web
    ```

=== "Bare Metal"

    ```
    sudo systemctl restart inventree-web
    ```

To restart only the background worker:

=== "Docker"

    ```
    docker compose restart inventree-worker
    ```

=== "Package Installer"

    ```
    sudo inventree restart worker
    ```

=== "Bare Metal"

    ```
    sudo systemctl restart inventree-worker
    ```

## Version Information

### User Interface

Open the [user menu](../concepts/ui/index.md#user-menu) in the top-right corner of the screen, and select *About InvenTree*. This displays the InvenTree version, and shows whether an update is available.

To copy the full version details (for example, to include in a bug report), select *Copy version information*. Refer to [version information](./advanced.md#version-information) for a description of each item.

!!! info "Restricted Access"
    If the *Restrict version display* [setting](../settings/global.md) is enabled, only superusers can view this information.

### Command Line

To display the version information from the command line, even if InvenTree is not running:

{{ invoke_tabs("version") }}

This also displays the [file locations](#file-locations) used by your installation.

## Server Logs

The InvenTree [web server](./processes.md#web-server) and [background worker](./processes.md#background-worker) write log messages to the console. To view the logs, use the commands below.

!!! tip "Error Logs"
    Critical server errors are also recorded in the database, and can be viewed in the web interface. Refer to the [error logs](../settings/logs.md) documentation for more information.

!!! warning "Sensitive Information"
    Logs may contain sensitive information. Check the log output, and remove any private details, before sharing it (for example, in a GitHub issue).

### View Logs

To view the logs for all InvenTree processes:

=== "Docker"

    ```
    docker compose logs
    ```

=== "Package Installer"

    ```
    sudo inventree logs
    ```

=== "Bare Metal"

    ```
    sudo journalctl -u inventree-web -u inventree-worker
    ```

### Follow Logs

To follow the logs in real time (press <kbd>Ctrl</kbd>+<kbd>c</kbd> to stop):

=== "Docker"

    ```
    docker compose logs -f
    ```

=== "Package Installer"

    ```
    sudo inventree logs -f
    ```

=== "Bare Metal"

    ```
    sudo journalctl -u inventree-web -u inventree-worker -f
    ```

### Recent Logs

To view only the most recent log messages:

=== "Docker"

    ```
    docker compose logs --tail 100
    ```

=== "Package Installer"

    ```
    sudo inventree logs -n 100
    ```

=== "Bare Metal"

    ```
    sudo journalctl -u inventree-web -u inventree-worker -n 100
    ```

### View Logs for a Single Process

To view the logs for a single process:

=== "Docker"

    Specify the name of the [container](./docker.md#containers):

    ```
    # Web server
    docker compose logs inventree-server

    # Background worker
    docker compose logs inventree-worker
    ```

    The logs for the other containers (`inventree-db`, `inventree-proxy` and `inventree-cache`) can be viewed in the same way.

=== "Package Installer"

    The `inventree logs` command displays the logs for all InvenTree processes together. To view a single process, use `journalctl` instead:

    ```
    # Web server
    sudo journalctl -u 'inventree-web*'

    # Background worker
    sudo journalctl -u 'inventree-worker*'
    ```

=== "Bare Metal"

    Specify the name of the [service](./bare_metal.md#process-manager):

    ```
    # Web server
    sudo journalctl -u inventree-web

    # Background worker
    sudo journalctl -u inventree-worker
    ```

### Logging Options

The [logging options](./config.md#debugging-and-logging-options) control which messages are logged, and how they are formatted. For example, to display more detailed messages, set the `INVENTREE_LOG_LEVEL` option to `INFO` or `DEBUG` (the default is `WARNING`), and then [restart InvenTree](#restart-inventree). Refer to [changing configuration options](./config.md#changing-configuration-options) for instructions.

### Log Files

InvenTree does not write log messages to a file by default. To enable this, set the `INVENTREE_WRITE_LOG` option to `True`. Messages are written to a file named `logs.log` (or `logs.json`, if `INVENTREE_JSON_LOG` is enabled) in the `src/backend/InvenTree` directory of the source code.

!!! warning "Docker"
    When running under docker, this file is stored inside the container, and is lost when the container is removed. We recommend using the `docker compose logs` command instead.

## File Locations

The *default* location of each file is shown below. These locations may have been changed when InvenTree was installed, or in the [InvenTree configuration](./config.md).

=== "Docker"

    The following locations are relative to the external data volume, which is set by the `INVENTREE_EXT_VOLUME` variable in the `.env` file (`./inventree-data` by default):

    | File | Default Location |
    | --- | --- |
    | [Configuration file](./config.md#configuration-file) | `config.yaml` |
    | [Plugins file](../plugins/install.md#plugin-installation-file-pip) | `plugins.txt` |
    | [Secret key](./config.md#secret-key-material) | `secret_key.txt` |
    | [OIDC private key](./config.md#secret-key-material) | `oidc.pem` |
    | [Media files](./config.md#uploaded-file-storage) | `media/` |
    | [Static files](./config.md#static-file-storage) | `static/` |
    | [Backups](./backup.md) | `backup/` |
    | [Database](./config.md#database-options) | `pgdb/` (PostgreSQL) |

    The following files are stored in the same directory as the [docker-compose.yml file](./docker_install.md#required-files):

    | File | Default Location |
    | --- | --- |
    | [Environment variables](./docker_install.md#edit-environment-variables) | `.env` |
    | [Proxy server](./processes.md#proxy-server) configuration | `Caddyfile` |

=== "Package Installer"

    | File | Default Location |
    | --- | --- |
    | [Configuration file](./config.md#configuration-file) | `/etc/inventree/config.yaml` |
    | [Plugins file](../plugins/install.md#plugin-installation-file-pip) | `/etc/inventree/plugins.txt` |
    | [Secret key](./config.md#secret-key-material) | `/etc/inventree/secret_key.txt` |
    | [OIDC private key](./config.md#secret-key-material) | `/etc/inventree/oidc.pem` |
    | [Media files](./config.md#uploaded-file-storage) | `/opt/inventree/data/media/` |
    | [Static files](./config.md#static-file-storage) | `/opt/inventree/data/static/` |
    | [Backups](./backup.md) | `/opt/inventree/data/backup/` |
    | [Database](./config.md#database-options) | `/opt/inventree/data/database.sqlite3` (SQLite) |
    | [Proxy server](./processes.md#proxy-server) configuration | `/etc/nginx/sites-enabled/inventree.conf` |

=== "Bare Metal"

    | File | Default Location |
    | --- | --- |
    | [Configuration file](./config.md#configuration-file) | `/opt/inventree/config/config.yaml` |
    | [Plugins file](../plugins/install.md#plugin-installation-file-pip) | `/opt/inventree/config/plugins.txt` |
    | [Secret key](./config.md#secret-key-material) | `/opt/inventree/config/secret_key.txt` |
    | [OIDC private key](./config.md#secret-key-material) | `/opt/inventree/config/oidc.pem` |
    | [Media files](./config.md#uploaded-file-storage) | `/opt/inventree/data/media/` |
    | [Static files](./config.md#static-file-storage) | `/opt/inventree/data/static/` |
    | [Backups](./backup.md) | `/opt/inventree/data/backup/` |
    | [Database](./config.md#database-options) | Depends on the selected database |
    | [Proxy server](./processes.md#proxy-server) configuration | `/etc/nginx/sites-enabled/inventree.conf` |

To display the locations used by your installation, run the [version command](#command-line). For Docker, this command displays the locations *inside* the container, where the external data volume is mounted at `/home/inventree/data`.

## Other Tasks

| Task | Documentation |
| --- | --- |
| Change configuration options | [Changing configuration options](./config.md#changing-configuration-options) |
| Run `invoke` commands | [Running invoke commands](./invoke.md#running-invoke-commands) |
| Create users and reset passwords | [User accounts](./accounts.md) |
| Install plugins | [Installing plugins](../plugins/install.md) |
| Backup and restore data | [Data backup](./backup.md) |
| Update to a new version | [Updating InvenTree](./update.md) |
| Move to a different database or machine | [Migrating data](./migrate.md) |
| Enable HTTPS | [Enable HTTPS](./processes.md#enable-https) |
| Change the port | [Change the port](./processes.md#change-the-port) |
