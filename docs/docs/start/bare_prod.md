---
title: Bare Metal Production Server
---

## Bare Metal Production Server

!!! warning "Installation"
    Before continuing, ensure that the [installation steps](./install.md) have been completed.

The following instructions provide a reasonably performant server, using [gunicorn](https://gunicorn.org/) as a webserver, and [systemd](https://systemd.io/) as a process manager.

For alternative deployment methods, django apps provide multiple deployment methods - see the [Django documentation]({% include "django.html" %}/howto/deployment/).

There are also numerous online tutorials describing how to deploy a Django application either locally or on an online platform.

### Gunicorn

The InvenTree web server is hosted using [Gunicorn](https://gunicorn.org/). Gunicorn is a Python WSGI server which provides a multi-worker server which is well suited to handling multiple simultaneous requests. Gunicorn is a solid choice for a production server which is easy to configure and performs well in a multi-user environment.

### Process Manager

[systemd](https://systemd.io/) is the service manager included with most Linux distributions. It is used in the InvenTree production setup to ensure that the [web server](./processes.md#web-server) and [background worker](./processes.md#background-worker) processes are always running. The [package installer](./installer.md) uses the same service names.

## Gunicorn

Gunicorn should have already been installed (within the python virtual environment) as part of the installation procedure.

InvenTree provides a gunicorn configuration file, which is shared with the other installation methods. To change the server settings, use the [web server options](./config.md#web-server-options) rather than editing the file.

### Test Gunicorn Server

First, let's confirm that the gunicorn server is operational.

!!! info "Virtual Environment"
    Don't forget to activate the python virtual environment

```
cd /opt/inventree
source ./env/bin/activate

cd src/backend/InvenTree
/opt/inventree/env/bin/gunicorn -c gunicorn.conf.py InvenTree.wsgi -b 127.0.0.1:8000
```

This should start the gunicorn server as a foreground process.

Check that you can access the InvenTree web server [in your browser](http://127.0.0.1:8000):

### Stop Gunicorn Server

Once the gunicorn server is operational, kill the server with <kbd>Ctrl</kbd>+<kbd>c</kbd>

## Systemd

We will use [systemd](https://systemd.io/) to ensure the web server and background worker processes are automatically started, and restarted if something goes wrong.

!!! info "Sudo Actions"
    Perform sudo actions from a separate shell, as 'inventree' user does not have sudo access

### Install Service Files

InvenTree provides systemd unit files in the `contrib/deploy/systemd` directory of the source code:

| Unit | Purpose |
| --- | --- |
| `inventree.service` | Groups all InvenTree processes - start, stop or restart everything |
| `inventree-web.service` | Gunicorn web server |
| `inventree-worker.service` | Background worker |

The `inventree` service name matches the [package installer](./installer.md), so the same `systemctl` commands work for both.

The unit files assume the paths from the [installation guide](./install.md): the `inventree` user, source code in `/opt/inventree` and the python virtual environment in `/opt/inventree/env`. If your installation uses different paths, edit the `inventree-web.service` and `inventree-worker.service` files after copying them.

Copy the unit files, then enable and start InvenTree:

```
sudo cp /opt/inventree/contrib/deploy/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now inventree
```

### Environment Variables

The services read their settings from the [configuration file](./config.md#configuration-file). To set [configuration options](./config.md) as environment variables instead, add them to a drop-in file for each process:

```
sudo systemctl edit inventree-web
sudo systemctl edit inventree-worker
```

For example:

```
[Service]
Environment=INVENTREE_DB_PASSWORD=mypassword
```

Systemd restricts drop-in files to root, so passwords placed there are not readable by other users.

### Check Server

Check that the InvenTree [web server is running](http://localhost:8000).

### Manage Services

```
# Status of all InvenTree processes
systemctl status 'inventree*'

# Stop, start or restart all InvenTree processes
sudo systemctl stop inventree
sudo systemctl start inventree
sudo systemctl restart inventree

# Follow the logs of the web server or background worker
sudo journalctl -u inventree-web -f
sudo journalctl -u inventree-worker -f
```

### Migrating from Supervisor

Earlier versions of this guide used [supervisor](http://supervisord.org/) to manage the InvenTree processes. To move an existing installation to systemd:

1. Stop the supervisor processes, so that port 8000 is free: `sudo supervisorctl stop inventree-server inventree-cluster`
1. Remove the `[program:inventree-server]` and `[program:inventree-cluster]` sections from `/etc/supervisor/supervisord.conf`, or stop supervisor entirely if InvenTree was the only program it managed
1. Install and start the systemd services as described above

Log files are no longer written to `/home/inventree/log` - use `journalctl` to view the logs instead.

!!! warning "Existing Installation Paths"
    Earlier versions of this guide installed InvenTree under `/home/inventree` (source code in `/home/inventree/src`, virtual environment in `/home/inventree/env`). If your installation uses these paths, there is no need to move it: edit the `WorkingDirectory` and `ExecStart` lines in `inventree-web.service` and `inventree-worker.service` to match, then run `sudo systemctl daemon-reload`.

## Production Ready

The InvenTree server (and background task manager) should now be running!

### Static and Media Files

In addition to the InvenTree server, you will need a method of delivering static and media files (this is *not* handled by the InvenTree server in a production environment).

!!! info "Read More"
    Refer to the [proxy server documentation](./processes.md#proxy-server) for more details

### Check your security posture

It is recommended to check the [threat modelling inputs](../concepts/threat_model.md) to ensure that your InvenTree installation is set up in the way that it is assumed in the software design.


### Next Steps

You (or your system administrator) may wish to perform further steps such as placing the InvenTree server behind a [reverse proxy](./processes.md#proxy-server) such as [caddy](https://caddyserver.com/), or [nginx](https://www.nginx.com/).

As production environment options are many and varied, such tasks are outside the scope of this documentation.

There are many great online tutorials about running django applications in production!

As a starting point, you can refer to the [docker guide](./docker.md) for a demonstration of running InvenTree behind a Caddy proxy.
