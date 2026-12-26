---
title: Bare Metal Setup
---

## Bare Metal Setup

A *bare metal* installation runs InvenTree directly on a Linux server, without using docker or the package installer. The information on this page describes the components of a bare metal installation, and how they fit together.

!!! tip "Bare Metal Install"
    To jump right into the installation process, refer to the [bare metal installation guide](./install.md)

!!! info "Alternative Methods"
    A bare metal installation provides the most control, but also requires the most administration. The [docker](./docker.md) and [package installer](./installer.md) methods are simpler to install and maintain.

!!! info "Development Setup"
    This is a production installation method. To set up a development environment, refer to the [devcontainer guide](../develop/devcontainer.md).

## Architecture

A production installation consists of multiple processes, which work together:

```mermaid
flowchart LR
    user([User]) --> proxy[Proxy Server]
    proxy --> web[Web Server]
    proxy --> files[(Static and Media Files)]
    web --> db[(Database)]
    worker[Background Worker] --> db
    web -.-> cache[(Cache)]
    worker -.-> cache
```

| Component | Software | Setup |
| --- | --- | --- |
| [Web server](./processes.md#web-server) | [Gunicorn](https://gunicorn.org/) | [Installation guide](./install.md#start-server-processes) |
| [Background worker](./processes.md#background-worker) | [django-q2](https://django-q2.readthedocs.io/en/master/) | [Installation guide](./install.md#start-server-processes) |
| [Database](./processes.md#database) | PostgreSQL, MySQL / MariaDB or SQLite | [Installation guide](./install.md#create-database) |
| [Proxy server](./processes.md#proxy-server) | [nginx](https://nginx.org/) | [Installation guide](./install.md#configure-proxy-server) |
| [Cache server](./processes.md#cache-server) (optional) | [Redis](https://redis.io/) | [Installation guide](./install.md#configure-proxy-server) |

### Web Server

The InvenTree web server is hosted using [Gunicorn](https://gunicorn.org/), a Python WSGI server which uses multiple worker processes to handle simultaneous requests. Gunicorn is installed into the Python virtual environment, along with the other InvenTree packages.

InvenTree provides a gunicorn configuration file, which is shared with the other installation methods. To change the server settings, use the [web server options](./config.md#web-server-options) rather than editing the file.

### Background Worker

The background worker performs [tasks](../settings/tasks.md) which are not suitable for the web server, such as sending emails and generating reports. It runs as a separate process, using the same source code, virtual environment and configuration as the web server.

### Process Manager

[systemd](https://systemd.io/) is the service manager included with most Linux distributions. It ensures that the web server and background worker are started automatically, and restarted if something goes wrong.

InvenTree provides the following systemd services:

| Service | Purpose |
| --- | --- |
| `inventree.service` | Groups all InvenTree processes - start, stop or restart everything |
| `inventree-web.service` | Gunicorn web server |
| `inventree-worker.service` | Background worker |

The `inventree` service name matches the [package installer](./installer.md), so the same `systemctl` commands work for both.

### Proxy Server

The InvenTree web server does *not* deliver static files or uploaded media files in a production environment. A [proxy server](./processes.md#proxy-server) is required to serve these files, and to forward all other requests to the web server. It should also provide HTTPS support.

The [installation guide](./install.md#configure-proxy-server) uses nginx, with an example configuration file provided in the `contrib/deploy/nginx` directory of the source code. A [different proxy server](./install.md#other-proxy-servers), such as Caddy, can be used instead.

### Configuration and Data

InvenTree reads its settings from a [configuration file](./config.md#configuration-file), or from environment variables. The configuration file, secret keys and data directories are created by the `invoke setup` command, as part of the [installation process](./install.md#run-first-time-setup).

## Other Deployment Methods

InvenTree is a Django application, so other deployment methods are possible - see the [Django documentation]({% include "django.html" %}/howto/deployment/). There are also many online tutorials which describe how to deploy a Django application.
