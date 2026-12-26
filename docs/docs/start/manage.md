---
title: Managing InvenTree
---

## Managing InvenTree

This page describes how to start, stop and restart an existing InvenTree installation. Select your installation method in the tabs below.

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

If a process is not running, check the [server logs](./logging.md) for errors.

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
