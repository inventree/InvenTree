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

This script does all [manual steps](#manual-install) without any input. The installation might take up to 5-10 minutes to finish.

To review the script before running it, refer to the [install script source code]({{ sourcefile("contrib/install.sh") }}).

#### Permission Denied Error

The above command may need to be run with `sudo` permissions, depending on the system configuration. So, if the script fails with a permission error, try:

```bash
sudo wget -qO install.sh https://get.inventree.org && sudo bash install.sh
```

#### Frequently Asked Questions

If you encounter any issues during the installation process, please refer first to the [FAQ](../faq.md) for common problems and solutions.

#### File Locations

Refer to [file locations](./manage.md#file-locations) for the default location of the configuration, data and other files.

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

The manual steps install the same package as the [quick script](#quick-script). Use them if you prefer not to run a downloaded script with root permissions, or if you manage package sources with your own tools (such as Ansible).

The steps below are for Ubuntu 24.04 LTS. For the other supported distributions, replace `ubuntu/24.04` with `ubuntu/26.04` or `debian/13`.

Add the key needed for validating the packages:

```bash
sudo apt-get install curl
sudo curl -fsSL https://go.packager.io/srv/deb/inventree/InvenTree/gpg-key.gpg -o /usr/share/keyrings/InvenTree.gpg
```

Add the package list to the package manager source list:

```bash
curl -fsSL https://go.packager.io/srv/inventree/InvenTree/stable/installer/ubuntu/24.04.list | sudo tee /etc/apt/sources.list.d/inventree.list
```

Update the local package index:

```bash
sudo apt-get update
```

Install the InvenTree package itself. This step might take multiple minutes:

```bash
sudo apt-get install inventree
```

### Installer Options

The options below customize how InvenTree is set up. They are environment variables, which are read while the `inventree` package is being installed. This is the final step of both the [quick script](#quick-script) and the [manual install](#manual-install), so the same options apply to both methods.

Set the options at the start of the install command, directly after `sudo`. Multiple options are separated by spaces, and any value which contains spaces must be quoted.

=== "Quick Script"

    ```bash
    sudo INVENTREE_SITE_URL=https://inventree.example.com INVENTREE_ADMIN_USER=myadmin bash install.sh
    ```

=== "Manual Install"

    Only the last command of the manual steps needs the options:

    ```bash
    sudo INVENTREE_SITE_URL=https://inventree.example.com INVENTREE_ADMIN_USER=myadmin apt-get install inventree
    ```

Most options are only used for the first installation, and have no effect when InvenTree is updated. The exceptions are `SETUP_NGINX_FILE` and `SETUP_DEBUG`, which are not saved and must be set again for each update.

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

By default, an admin user is automatically generated with username `admin`, mail `admin@example.com` and a random password that is saved to `/etc/inventree/admin_password.txt`. This file can only be read by the root user:

```bash
sudo cat /etc/inventree/admin_password.txt
```

These values can be customized with the environment variables `INVENTREE_ADMIN_USER`, `INVENTREE_ADMIN_EMAIL` and `INVENTREE_ADMIN_PASSWORD`. If you provide a password, it is not saved to the file.

To stop the automatic generation of an admin user, set the environment variable `SETUP_ADMIN_NOCREATION` to `true`, or create an empty file at `/etc/inventree/admin_password.txt` before running the installer.

#### Web Config

By default, InvenTree is served internally on port 6000 and then proxied via Nginx. The config is placed in `/etc/nginx/sites-enabled/inventree.conf` and overwritten on each update. The location can be set with the environment variable `SETUP_NGINX_FILE`.
This only serves an HTTP version of InvenTree. Refer to the instructions to [enable HTTPS](./processes.md#enable-https) (recommended for production). To customize any further, an additional config file should be used.

#### Extra Python Packages
Extra python packages can be installed by setting the environment variable `SETUP_EXTRA_PIP` when the installer is run. For an existing installation, refer to [additional packages](../plugins/install.md#additional-packages).

#### Database Options

By default, the installer uses a SQLite database, stored at `/opt/inventree/data/database.sqlite3`. For production use, we recommend that you select a different database. The database backend can be configured with environment variables (before the first setup) or in the config file after the installation. Check the [configuration section](./config.md#database-options) for more information.

!!! warning "SQLite Performance"
    SQLite is not recommended for production use, as it is not designed for high concurrency. Refer to the [database concurrency](../concepts/concurrency.md#sqlite-limitations) documentation for more information.

## Migrating Data

Refer to the [data migration guide](./migrate.md#migrating-data-to-a-different-database) for instructions on moving InvenTree data to a new installation or database.

## Updating InvenTree

Refer to the [update guide](./update.md) for instructions on updating InvenTree to a newer version.

## Controlling InvenTree

### Services

InvenTree installs multiple services that can be controlled with your local system runner (`service` or `systemctl`):

- `inventree` - The main InvenTree service that controls the web server and background worker(s)
- `inventree-web` - The InvenTree [web server](./processes.md#web-server) process(es)
- `inventree-worker` - The InvenTree [background worker(s)](./processes.md#background-worker) process(es)

Refer to [managing InvenTree](./manage.md) for instructions on starting, stopping and restarting these services, and viewing the logs.

### Scaling Workers

More instances of the worker can be instantiated from the command line. This is only meant for advanced users.

This sample script launches 3 services. By default, 1 is launched.

```bash
sudo inventree scale worker=3
```

### Environment Variables

The `inventree config:set` command can be used to permanently modify the environment variables used by InvenTree. Refer to [changing configuration options](./config.md#using-environment-variables) for instructions.

Use the configuration file where possible, as it is kept on uninstall and can easily be synced across instances. Environment variables are a good place for passwords (but not the secret_key).

### Invoke

Many InvenTree administration operations run using the `invoke` tool. When installed via the package installer, all `invoke` commands need the `sudo inventree run` prefix - refer to [running invoke commands](./invoke.md#running-invoke-commands).

## Architecture

The packages are provided by [packager.io](https://packager.io/). They are built and published for each InvenTree release. The local package index must be updated to see the new release in the package manager.

The package sets up [services](#controlling-inventree) that run the needed processes as the unprivileged user `inventree`. This keeps the privileges of InvenTree as low as possible.

A CLI is provided to interface with low-level management functions like [variable management](#environment-variables), log access, commands, process scaling, etc.
