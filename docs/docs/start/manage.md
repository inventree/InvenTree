---
title: Managing InvenTree
---

## Managing InvenTree

This page describes how to start, stop and restart an existing InvenTree installation, and how to view the server logs. Select your installation method in the tabs below.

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
