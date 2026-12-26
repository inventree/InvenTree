---
title: Install InvenTree
---

## Bare Metal Setup

!!! tip "Installer"
    There is an [installer](./installer.md) available - we recommend using that method.

!!! tip "Docker Guide"
    This guide is for a *bare metal* InvenTree installation. If you want to install using Docker refer to the [Docker Setup Guide](./docker.md)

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


## Create InvenTree User

!!! warning "Running as Root"
    It is highly recommended that the InvenTree server is not run under root. The deployment instructions assume that InvenTree is installed and run from a different user account.

Create a user account from which we will run the server, with `/opt/inventree` as its home directory:

```
sudo useradd --system --no-create-home --home-dir /opt/inventree --shell /bin/bash inventree
sudo mkdir /opt/inventree
sudo chown inventree:inventree /opt/inventree
```

InvenTree uses the same directory layout as the [package installer](./installer.md):

| Path | Contents |
| --- | --- |
| `/opt/inventree` | InvenTree source code |
| `/opt/inventree/env` | Python virtual environment |
| `/opt/inventree/config` | Configuration file and secret keys |
| `/opt/inventree/data` | Data files - static files, uploaded media files and backups |

Switch to the `inventree` user so commands are performed in the correct context:

```
sudo su inventree
```

## Download Source Code

Download InvenTree source code into the `/opt/inventree` directory:

```
cd /opt/inventree
git clone https://github.com/inventree/inventree .
```

The `env` and `data` directories are ignored by git, so they do not interfere with updating the source code.

!!! info "main / stable Branch"
    The "main" branch of the InvenTree code base represents the "latest" (development) code. If you would like to use most recent "stable" release, target the `stable` branch.


## Setup InvenTree Directory Structure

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

Refer to the sections below for more information on the [data directory](#data-directory) and [configuration directory](#configuration-directory) options.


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

site_url: 'http://localhost:8000'
```

The file already contains an entry for each of these options. Edit the existing entries (removing the leading `#` where required), rather than adding duplicates. The data directories have already been set by `invoke setup`.

!!! warning "Configure Database"
    Ensure that the database connection settings match the database you have created in the previous step.

!!! info "Site URL"
    Set `site_url` to the address which users will enter in their browser to access InvenTree.

## Initialize Database

The database has been configured above, but is currently empty.

### Schema Migrations

Run the following command to initialize the database with the required tables.

```
cd /opt/inventree
invoke update
```
NOTE: If you are on Debian, and get "No module named 'django', it might be that `/usr/bin/invoke` are used. Make sure that the python environment (`/opt/inventree/env/bin`) is ahead in the PATH variable.

### Create Admin Account

Create a superuser (admin) account for the InvenTree installation:

```
invoke superuser
```

!!! success "Ready to Serve"
    The InvenTree database is now fully configured, and ready to go.

## Start Server

The InvenTree database is now set up and ready to run. Refer to the [production server instructions](./bare_prod.md) to configure the web server and background worker processes.

!!! info "Development Setup"
    These instructions are for a production installation. To set up a development environment, refer to the [devcontainer guide](../develop/devcontainer.md).

## Updating InvenTree

Administrators wishing to update InvenTree to the latest version should follow the instructions below. The commands listed below should be run from the InvenTree root directory.

!!! info "Update Database"
	It is advisable to [backup the InvenTree database](./backup.md) before performing these steps. The particular backup procedure may depend on your installation details.

!!! danger "Updating from Pre 1.0.0"
    If your installation is running a version of InvenTree older than `1.0.0`, you cannot update directly to the current release. See [Updating from Pre 1.0.0](./migrate.md#updating-from-pre-100) for the required intermediate step.

### Stop InvenTree Server

Ensure the InvenTree server is stopped. This will depend on the particulars of your database installation.

!!! info "Stop Server"
    The method by which the InvenTree server is stopped depends on your particular installation! If you use the [systemd services](./bare_prod.md#systemd), run `sudo systemctl stop inventree`.

### Update Source Code

Update the InvenTree source code to the latest version (or a particular commit if required).

For example, pull down the latest InvenTree sourcecode using Git:

```
git pull origin master
```

!!! info "Release Versions"
    If you are using a particular version of InvenTree, you may wish to target a specific code branch or tag, instead of just pulling down latest master

### Perform Database Migrations

Updating the database is as simple as calling the `update` script:

```
invoke update
```

!!! info "Skip Backup"
    By default, the `invoke update` command performs a database backup. To skip this step, add the `--skip-backup` flag

This command performs the following steps:

* Ensure all required packages are installed and up to date
* Perform required database schema changes
* Run the user through any steps which require interaction
* Collect any new or updated static files

### Restart Server

Ensure the InvenTree server is restarted. This will depend on the particulars of your database installation. If you use the [systemd services](./bare_prod.md#systemd), run `sudo systemctl start inventree`.
