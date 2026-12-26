---
title: Bare Metal Installation
---

## Bare Metal Installation

!!! tip "Installer"
    There is an [installer](./installer.md) available - we recommend using that method.

!!! tip "Docker Guide"
    This guide is for a *bare metal* InvenTree installation. If you want to install using Docker refer to the [Docker Setup Guide](./docker.md)

!!! tip "Bare Metal Architecture"
    Refer to the [bare metal introduction](./bare_metal.md) for an overview of how the components of a bare metal installation fit together

Follow the instructions below to install the required system packages, python modules, and InvenTree source code.

!!! warning "Experienced Users Only"
    The following instructions assume a reasonably advanced level of system administration knowledge for a linux based OS

## Install System Packages

Install required system packages (as superuser):

!!! warning "OS Specific Requirements"
    The following packages are required on a debian system. A different distribution may require a slightly different set of packages

!!! info "Python Version"
    InvenTree requires a modern Python version [check here]({{ sourcefile("CONTRIBUTING.md") }}) for the current minimums.

```
sudo apt-get update
sudo apt-get install \
    python3 python3-dev python3-pip python3-invoke python3-venv \
    git gcc g++ gettext gnupg \
    poppler-utils libpango-1.0-0 libpangoft2-1.0-0 \
    libjpeg-dev webp
```

!!! warning "Weasyprint"
    On some systems, the dependencies for the `weasyprint` package might not be installed. Consider running through the [weasyprint installation steps](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html) before moving forward.

## Setup InvenTree Data

### Create InvenTree User

!!! warning "Running as Root"
    It is highly recommended that the InvenTree server is not run under root. The deployment instructions assume that InvenTree is installed and run from a different user account.

Create a user account from which we will run the server, with `/opt/inventree` as its home directory:

```
sudo useradd --system --no-create-home --home-dir /opt/inventree --shell /bin/bash inventree
sudo mkdir /opt/inventree
sudo chown inventree:inventree /opt/inventree
```

Switch to the `inventree` user so that the commands are performed in the correct context:

```
sudo su inventree
```

### Download Source Code

Download InvenTree source code into the `/opt/inventree` directory:

```
cd /opt/inventree
git clone --branch stable https://github.com/inventree/inventree .
```

The `env` and `data` directories are ignored by git, so they do not interfere with updating the source code.

!!! info "Stable Branch"
    The `stable` branch contains the most recent release of InvenTree. The `master` branch contains the latest development code, and is not recommended for production use.


### Create Virtual Environment

The Python packages required by the InvenTree server must be installed into the virtual environment. Create a python virtual environment for installing required Python packages and binaries:

```
cd /opt/inventree
python3 -m venv env
source ./env/bin/activate
```

!!! info "(env) prefix"
    The shell prompt should now display the `(env)` prefix, showing that you are operating within the context of the python virtual environment

### Install invoke

InvenTree uses the [invoke](./invoke.md) task runner for various setup and maintenance tasks - install it now:

```
pip install --upgrade --ignore-installed invoke
```

### Run First-Time Setup

Run the first-time setup task:

```
invoke setup
```

This performs the first-time setup of the InvenTree installation:

- Installs the required Python packages
- Creates the [configuration file](./config.md#configuration-file) at `/opt/inventree/config/config.yaml`
- Creates the plugins file and secret key files, in the same directory
- Creates the data directories, for [static files](./config.md#static-file-storage), [uploaded media files](./config.md#uploaded-file-storage) and [backups](./config.md#backup-file-storage)

Existing files are never overwritten. The configuration and key files can only be read by the `inventree` user.

#### Setup Options

The available options can be displayed by running `invoke setup --help`:

```
{{ invoke_commands('setup --help') }}
```


## Create Database

As part of the initial setup, an empty database needs to be created, and the matching Python bindings installed. Select the database you are installing:

!!! info "Sudo Actions"
    Perform sudo actions from a separate shell, as the `inventree` user does not have sudo access. All other commands should be run as the `inventree` user.

!!! warning "Username / Password"
    Change the example username (`myuser`) and password (`mypass`) used below. You will need these values again, to configure the InvenTree database connection.

=== "PostgreSQL"

    !!! info "Minimum Version"
        InvenTree requires a minimum PostgreSQL version of {{ config.extra.min_postgres_version }}.

    **Install PostgreSQL**

    Install the required system packages:

    ```
    sudo apt-get install postgresql postgresql-contrib libpq-dev
    ```

    And start the PostgreSQL service:

    ```
    sudo service postgresql start
    ```

    **Create Database and User**

    Open an interactive database shell:

    ```
    sudo -u postgres psql
    ```

    Create a new user, and a database which is owned by that user:

    ```
    create user myuser with encrypted password 'mypass';
    create database inventree owner myuser;
    ```

    Exit the database shell:

    ```
    \q
    ```

    **Install Python Bindings**

    Install the Python bindings, as the `inventree` user (with the virtual environment activated):

    ```
    pip3 install psycopg pgcli
    ```

    **Separate Database Server**

    If PostgreSQL is installed on a separate server (or container), the PostgreSQL client must also be installed where InvenTree is running:

    ```
    sudo apt-get install postgresql-client
    ```

=== "MySQL / MariaDB"

    !!! info "Minimum Version"
        InvenTree requires a minimum MySQL version of {{ config.extra.min_mysql_version }}.

    **Install MySQL**

    Install the required system packages:

    ```
    sudo apt-get install mysql-server libmysqlclient-dev
    ```

    **Create Database and User**

    Open an interactive database shell:

    ```
    sudo mysql -u root
    ```

    Create a new database, and a user with complete access to the database:

    ```
    CREATE DATABASE inventree;
    CREATE USER 'myuser'@'%' IDENTIFIED BY 'mypass';
    GRANT ALL ON inventree.* TO 'myuser'@'%';
    FLUSH PRIVILEGES;
    ```

    Exit the database shell:

    ```
    EXIT;
    ```

    **Install Python Bindings**

    Install the Python bindings, as the `inventree` user (with the virtual environment activated):

    ```
    pip3 install mysqlclient mariadb
    ```

=== "SQLite"

    No setup is required, and no additional Python bindings are needed. The database file is created when the [database is initialized](#initialize-database).

    !!! info "Database Configuration"
        When you [edit the configuration file](#edit-configuration-file), set `engine` to `sqlite3`, and `name` to the path of the database file (e.g. `/opt/inventree/data/database.sqlite3`). The other database options are not required.

    !!! warning "Not Recommended for Production"
        SQLite should only be used for testing or development purposes. We recommend PostgreSQL or MySQL for production use. Refer to the [SQLite settings](./config.md#sqlite-settings) for more information.

## Configure InvenTree Options

Once the required software packages are installed and the database has been created, the InvenTree server options must be configured.

!!! tip "Configuration Options"
    InvenTree configuration can be performed using environment variables, or the `config.yaml` configuration file (or a combination of both).

!!! info "Config Guidelines"
    Refer to the [configuration guidelines](./config.md) for full details.

### Edit Configuration File

Edit `/opt/inventree/config/config.yaml`, and set (at least) the following options. InvenTree will not start if any of these are missing:

```yaml
database:
  engine: postgresql  # or 'mysql' / 'sqlite3'
  name: inventree
  user: myuser
  password: mypass
  host: localhost
  port: 5432  # 3306 for MySQL / MariaDB

site_url: 'http://localhost'
```

The file already contains an entry for each of these options. Edit the existing entries (removing the leading `#` where required), rather than adding duplicates. The data directories have already been set by `invoke setup`.

!!! warning "Configure Database"
    Ensure that the database connection settings match the database you have created in the previous step.

!!! info "Site URL"
    Set `site_url` to the address which users will enter in their browser to access InvenTree. This is the address of the [proxy server](#configure-proxy-server), so it does not include the port number of the InvenTree web server.

## Initialize Database

The database has been configured above, but is currently empty.

### Run Update Command

Run the following command to create the required database tables, install the user interface and collect the static files:

```
cd /opt/inventree
source env/bin/activate
invoke update --skip-backup
```

This command also downloads the user interface, which is provided as a pre-built file for each InvenTree release.

!!! warning "Release Versions Only"
    The pre-built user interface is only available for release versions (e.g. the `stable` branch). For any other version, you must [build the user interface](#build-user-interface) yourself, otherwise InvenTree displays an [INVE-E1](../settings/error_codes.md#inve-e1) error.

### Build User Interface

*This step is optional for release versions.*

If you prefer, you can build the user interface from the source code instead of downloading it. This requires [Node.js](https://nodejs.org/) (version {{ config.extra.node_version }}) and [Yarn](https://classic.yarnpkg.com/).

First, install the versions of Node.js and npm provided by your distribution:

```
sudo apt-get install curl nodejs npm
```

These versions are often too old to build the user interface. Use the [n](https://github.com/tj/n) version manager to install Node.js version {{ config.extra.node_version }}:

```
sudo npm install -g n --ignore-scripts
sudo n {{ config.extra.node_version }}
```

Then, install Yarn:

```
sudo npm install -g yarn
```

Check that both tools are available:

```
hash -r
node --version
yarn --version
```

Finally, run the update task again. If Node.js is installed, the user interface is built from the source code each time this command is run.

```
su inventree
cd /opt/inventree
source env/bin/activate
invoke update --skip-backup
```

### Create Superuser Account

Create an initial superuser account for the InvenTree installation:

```
invoke superuser
```

## Start Server Processes

The InvenTree database is now set up and ready to run. The next step is to start the [web server and background worker](./bare_metal.md#architecture), using [systemd](https://systemd.io/) to keep them running.

### Install Service Files

InvenTree provides [systemd service files](./bare_metal.md#process-manager) in the `contrib/deploy/systemd` directory of the source code. Copy these files, then enable and start InvenTree:

!!! info "Sudo Actions"
    Perform sudo actions from a separate shell, as the `inventree` user does not have sudo access

```
sudo cp /opt/inventree/contrib/deploy/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now inventree
```

!!! warning "Custom Paths"
    The service files assume the user and paths from this guide: the `inventree` user, source code in `/opt/inventree` and the Python virtual environment in `/opt/inventree/env`. If your installation is different, edit the copied `inventree-web.service` and `inventree-worker.service` files before starting InvenTree.

Check that all of the InvenTree services are running:

```
systemctl status 'inventree*'
```

The user interface cannot be used until the [proxy server](#configure-proxy-server) is configured. Until then, opening the web server address directly displays an [INVE-E23](../settings/error_codes.md#inve-e23) error.

### Service Environment Variables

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

Systemd restricts drop-in files to root, so passwords placed there are not readable by other users. Restart InvenTree to apply any changes.

### Manage Services

```
# Status of all InvenTree processes
systemctl status 'inventree*'

# Stop, start or restart all InvenTree processes
sudo systemctl stop inventree
sudo systemctl start inventree
sudo systemctl restart inventree
```

Refer to the [server logs](./logging.md) documentation for instructions on viewing the InvenTree logs.

## Configure Proxy Server

A [proxy server](./processes.md#proxy-server) is a **required** part of the InvenTree installation. The InvenTree web server does not deliver static files or uploaded media files, so the user interface will not work without one.

This guide uses [nginx](https://nginx.org/), which is also used by the [package installer](./installer.md). To use a different proxy server, refer to [other proxy servers](#other-proxy-servers).

### Install nginx

!!! info "Sudo Actions"
    Perform sudo actions from a separate shell, as the `inventree` user does not have sudo access

Install nginx, and copy across the example configuration file (`contrib/deploy/nginx/inventree.conf` in the source code):

```
sudo apt-get install nginx
sudo cp /opt/inventree/contrib/deploy/nginx/inventree.conf /etc/nginx/sites-enabled/inventree.conf
```

Disable the default nginx site, which also uses port 80:

```
sudo unlink /etc/nginx/sites-enabled/default
```

Check that the configuration is valid, and then restart nginx:

```
sudo nginx -t
sudo systemctl restart nginx
```

Open the `site_url` address from your [configuration file](#edit-configuration-file) in a browser, and check that the InvenTree login page is displayed.

!!! warning "Custom Paths"
    The example file assumes that the data directory is `/opt/inventree/data`, and that the InvenTree web server uses port 8000. If your installation is different, edit `/etc/nginx/sites-enabled/inventree.conf` to match.

!!! warning "Use HTTPS"
    The example file only provides an unencrypted (HTTP) connection, on port 80. If the server can be accessed from the internet, [configure nginx to use HTTPS](https://nginx.org/en/docs/http/configuring_https_servers.html), and update the `site_url` option to match.

!!! warning "Restrict Direct Access"
    By default, the web server accepts unencrypted connections from any address, on port 8000. If the proxy server runs on the same machine, set `INVENTREE_WEB_ADDR=127.0.0.1` as an [environment variable](#service-environment-variables) for the `inventree-web` service, so that InvenTree can only be accessed via the proxy server.

### Other Proxy Servers

If you prefer a different proxy server, such as [Caddy](https://caddyserver.com/), it must handle the following requests:

| Request | Action |
| --- | --- |
| `/static/` | Serve files from `/opt/inventree/data/static` |
| `/media/` | Serve files from `/opt/inventree/data/media`, for [authenticated users only](./processes.md#media-files) |
| All other requests | Forward to the InvenTree web server, at `http://127.0.0.1:8000` |

Refer to the [example configurations](./processes.md#example-configurations) as a starting point. The Caddy example is written for docker, so the paths and server address must be changed to match the table above.

## Next Steps

The InvenTree installation is now complete!

### Check Security Posture

Check the [threat modelling inputs](../concepts/threat_model.md), to ensure that your InvenTree installation is set up in the way that is assumed by the software design.

## Updating InvenTree

Refer to the [update guide](./update.md) for instructions on updating InvenTree to a newer version.
