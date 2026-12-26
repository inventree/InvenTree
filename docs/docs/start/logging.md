---
title: Server Logs
---

## Server Logs

The InvenTree [web server](./processes.md#web-server) and [background worker](./processes.md#background-worker) write log messages to the console. The way to view these messages depends on how you have installed InvenTree - select your installation method in the tabs below.

!!! tip "Error Logs"
    Critical server errors are also recorded in the database, and can be viewed in the web interface. Refer to the [error logs](../settings/logs.md) documentation for more information.

!!! warning "Sensitive Information"
    Logs may contain sensitive information. Check the log output, and remove any private details, before sharing it (for example, in a GitHub issue).

## View Logs

### All Processes

To view the logs for all InvenTree processes:

=== "Docker"

    ```
    docker compose logs
    ```

    !!! tip "Docker Directory"
        All `docker compose` commands must be performed in the same directory as the [docker-compose.yml file](./docker_install.md#required-files)

=== "Package Installer"

    ```
    sudo inventree logs
    ```

=== "Bare Metal"

    ```
    sudo journalctl -u inventree-web -u inventree-worker
    ```

    !!! info "Service Manager"
        This command assumes that you are using the [systemd services](./install.md#install-service-files). If you manage the InvenTree processes in a different way, refer to the documentation for your process manager.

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

### Single Process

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

## Logging Options

The [logging options](./config.md#debugging-and-logging-options) control which messages are logged, and how they are formatted. For example, to display more detailed messages, set the `INVENTREE_LOG_LEVEL` option to `INFO` or `DEBUG` (the default is `WARNING`), and then restart InvenTree. Refer to [changing configuration options](./config.md#changing-configuration-options) for instructions.

### Log Files

InvenTree does not write log messages to a file by default. To enable this, set the `INVENTREE_WRITE_LOG` option to `True`. Messages are written to a file named `logs.log` (or `logs.json`, if `INVENTREE_JSON_LOG` is enabled) in the `src/backend/InvenTree` directory of the source code.

!!! warning "Docker"
    When running under docker, this file is stored inside the container, and is lost when the container is removed. We recommend using the `docker compose logs` command instead.
