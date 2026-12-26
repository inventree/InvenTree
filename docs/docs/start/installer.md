---
title: InvenTree Installer
---

## Installer

The InvenTree installer automates the installation procedure for a production InvenTree server.

The installer supports the following Linux distributions:

- Debian 13
- Ubuntu 24.04 LTS, 26.04 LTS

Support for other OS versions is not currently planned. If you are using a different distribution, you can still follow the [docker](./docker.md) or [bare metal](./install.md) installation instructions.

### Quick Script

```bash
wget -qO install.sh https://get.inventree.org && bash install.sh
```

This script does all manual steps without any input. The installation might take up to 5-10 minutes to finish.

#### Permission Denied Error

The above command may need to be run with `sudo` permissions, depending on the system configuration. So, if the script fails with a permission error, try:

```bash
sudo wget -qO install.sh https://get.inventree.org && sudo bash install.sh
```

#### Frequently Asked Questions

If you encounter any issues during the installation process, please refer first to the [FAQ](../faq.md) for common problems and solutions.

### File Locations

The installer creates the following directories:

| Directory | Description |
| --- | --- |
| `/etc/inventree/` | Configuration files |
| `/opt/inventree/` | InvenTree application files |
| `/opt/inventree/data/` | InvenTree data files |

#### Performed Steps

The installer script performs the following functions:

- Checks if the current OS is supported
- Installs packages needed for getting the packages keys
- Executes the manual steps listed below

#### Script Options

The install script installs the latest release, from the `stable` package channel.

The following options are available:

| Option | Description |
| --- | --- |
| `--site-url <url>` | Set the [site URL](#site-url), which is the address used to access InvenTree. Also disables [external calls](#external-calls) |
| `--no-call` | Disable [external calls](#external-calls) |
| `--dry-run` | Print but do not execute the commands that would change system files |
| `--help` | Show all options |
| `--version` | Print the version of the install script |

For example, to install InvenTree on a server which is accessed at `https://inventree.example.com`:

```bash
sudo bash install.sh --site-url https://inventree.example.com
```

### Manual Install

The steps below are for Ubuntu 20.04 LTS, the current instructions for Ubuntu and Debian  can be found [here](https://packager.io/gh/inventree/InvenTree).

Add the key needed for validating the packages.
```bash
wget -qO- https://dl.packager.io/srv/inventree/InvenTree/key | sudo apt-key add -
```

Add the package list to the package manager source list.
```bash
sudo wget -O /etc/apt/sources.list.d/inventree.list https://dl.packager.io/srv/inventree/InvenTree/stable/installer/ubuntu/20.04.repo
```

Update the local package index.
```bash
sudo apt-get update
```

Install the InvenTree package itself. This step might take multiple minutes.
```bash
sudo apt-get install inventree
```

### Options

#### Debug Outputs

Extra debug messages are printed if the environment variable `SETUP_DEBUG` is set. This exposes passwords.

#### Site URL

The [site URL](./config.md#site-url) is the address which is used to access InvenTree, including the `http://` or `https://` prefix. It is set with the `--site-url` option of the installer script, or the environment variable `INVENTREE_SITE_URL`. If both are provided, the `--site-url` option is used.

If no site URL is provided, the public IP address of the server is used. This is not correct if the server is accessed via a domain name or a local network address, so it is recommended to always set the site URL.

These options only apply to a new installation. To change the site URL of an existing installation, run the following commands:

```bash
inventree config:set INVENTREE_SITE_URL=https://inventree.example.com
inventree restart
```

!!! info "HTTPS"
    Setting a site URL which starts with `https://` does not enable HTTPS on the server. Refer to the [web config](#web-config) section.

#### External Calls

By default, a public AWS service is used to resolve the public IP address of the server, which is required to determine the default site URL. This external call is not made if any of the following apply:

- A [site URL](#site-url) is provided, via the `--site-url` option or the environment variable `INVENTREE_SITE_URL`
- The installer script is run with the `--no-call` option
- The environment variable `SETUP_NO_CALLS` is set to `true`
- An existing installation is updated, as the site URL is already saved

If external calls are disabled and no site URL is provided, the first local IP address of the server is used.

#### Admin User

By default, an admin user is automatically generated with username `admin`, mail `admin@example.com` and a random password. The password is not displayed by the installer - it is saved to `/etc/inventree/admin_password.txt`, which can only be read by the root user:

```bash
sudo cat /etc/inventree/admin_password.txt
```

These values can be customized with the environment variables `INVENTREE_ADMIN_USER`, `INVENTREE_ADMIN_EMAIL` and `INVENTREE_ADMIN_PASSWORD`. A password which is provided this way is not saved to the file.
To stop the automatic generation of an admin user, set the environment variable `SETUP_ADMIN_NOCREATION` to `true`.


#### Web Config

By default, InvenTree is served internally on port 6000 and then proxied via Nginx. The config is placed in `/etc/nginx/sites-enabled/inventree.conf` and overwritten on each update. The location can be set with the environment variable `SETUP_NGINX_FILE`.
This only serves an HTTP version of InvenTree, to use HTTPS (recommended for production) or customize any further an additional config file should be used.

##### Internal Port

If port 6000 is already used by another program, set a different port:

```bash
sudo inventree config:set PORT=7000
sudo sed -i 's/127.0.0.1:6000/127.0.0.1:7000/g' /etc/nginx/sites-enabled/inventree.conf
sudo inventree restart
sudo systemctl reload nginx
```

The Nginx config only has to be edited when the port is changed. Updates use the configured port.

##### Direct Access

Port 6000 only accepts connections from the server itself, so InvenTree can only be reached via Nginx. If a proxy on another machine has to connect directly to port 6000, set the environment variable `INVENTREE_WEB_ADDR`:

```bash
inventree config:set INVENTREE_WEB_ADDR=0.0.0.0
inventree restart
```

Use `0.0.0.0` (all network interfaces) rather than the address of a single interface, as Nginx connects via `127.0.0.1`. To return to the default, run `inventree config:unset INVENTREE_WEB_ADDR` and restart InvenTree.

!!! warning "Unencrypted Connections"
    Port 6000 does not use HTTPS, and requests to this port bypass Nginx - including any access rules configured there. If direct access is enabled, use a firewall to ensure that only the proxy server can connect to this port.

#### Extra Python Packages
Extra python packages can be installed by setting the environment variable `SETUP_EXTRA_PIP`.

#### Database Options

The used database backend can be configured with environment variables (before the first setup) or in the config file after the installation. Check the [configuration section](./config.md#database-options) for more information.

!!! warning "SQLite Performance"
    SQLite is not recommended for production use, as it is not designed for high concurrency. Refer to the [database concurrency](../concepts/concurrency.md#sqlite-limitations) documentation for more information.

## Moving Data

To change the data storage location, link the new location to `/opt/inventree/data`. A rough outline of steps to achieve this could be:

- Shut down the app service(s) `inventree` and webserver `nginx`
- Copy data to the new location
- Check everything was transferred successfully
- Delete the old location
- Create a symlink from the old location to the new one
- Start up the services again

## Updating InvenTree

!!! danger "Updating from Pre 1.0.0"
    If your installation is running a version of InvenTree older than `1.0.0`, you cannot update directly to the current release. See [Updating from Pre 1.0.0](./migrate.md#updating-from-pre-100) for the required intermediate step.

To update InvenTree run the following command, which updates the InvenTree package to the latest version:

```bash
apt install --only-upgrade inventree
```

Note that this command may need to be run as a sudo user.

## Controlling InvenTree

### Services

InvenTree installs multiple services that can be controlled with your local system runner (`service` or `systemctl`):

- `inventree` - The main InvenTree service that controls the web server and background worker(s)
- `inventree-web` - The InvenTree [web server](./processes.md#web-server) process(es)
- `inventree-worker` - The InvenTree [background worker(s)](./processes.md#background-worker) process(es)

#### Restarting Services

To restart the InvenTree services, use the following commands as necessary:

```bash
# Restart all InvenTree services
inventree restart

# Restart the web server only
inventree restart web

# Restart the worker only
inventree restart worker
```

### Scaling Workers

More instances of the worker can be instantiated from the command line. This is only meant for advanced users.

This sample script launches 3 services. By default, 1 is launched.

```bash
inventree scale worker=3
```

### Environment Variables

The CLI can be used to permanently modify the environment variables used while executing the app server or workers.

To set variables use
```bash
inventree config:set ENV_VAR=123
```

To read out all variables use
```bash
inventree config
```

!!! warning "Keep things repeatable"
    All CLI settings are lost when the package is uninstalled.
    Use the config file where possible as it is kept on uninstall and can easily be synced across instances. Environment variables are a good place for passwords (but not the secret_key).

### Invoke

Many InvenTree administration operations run using the `invoke` tool. When installed via the package installer, these commands can be called as follows:

```bash
inventree run invoke <command>
```

For example, to print InvenTree version information:

```bash
inventree run invoke version
```

### Viewing Logs

To view the logs of the InvenTree services, use the following commands:

```bash
inventree logs
```

To view just the tail of the logs, use:

```bash
inventree logs --tail
```

Or, to follow the logs in real-time:

```bash
inventree logs --follow
```

## Architecture

The packages are provided by [packager.io](https://packager.io/). They are built and published for each InvenTree release. The local package index must be updated to see the new release in the package manager.

The package sets up [services](#controlling-inventree) that run the needed processes as the unprivileged user `inventree`. This keeps the privileges of InvenTree as low as possible.

A CLI is provided to interface with low-level management functions like [variable management](#environment-variables), log access, commands, process scaling, etc.
