---
title: Updating InvenTree
---

## Updating InvenTree

This guide describes how to update an existing InvenTree installation to a newer version. The process is the same for each installation method, but some of the commands are different - select your installation method in the tabs below.

!!! warning "Follow Every Step"
    Perform each step in the order shown. Skipping steps (in particular, the `{{ invoke("update") }}` command) is the most common cause of problems after an update.

## Before You Start

### Check the Current Version

Check which version of InvenTree is [currently installed](./manage.md#version-information).

!!! danger "Updating from Pre 1.0.0"
    If your installation is running a version of InvenTree older than `1.0.0`, you cannot update directly to the current release. See [Updating from Pre 1.0.0](./migrate.md#updating-from-pre-100) for the required intermediate step.

### Read the Release Notes

Check the [release notes](https://github.com/inventree/InvenTree/releases) for each version between your current version and the new version. Any *breaking changes* (changes which require user intervention) are clearly noted.

### Backup Your Data

The database and media files are backed up automatically as part of the update process. However, we recommend that you also [create a backup](./backup.md) before you start, and store a copy in a separate location.

## Update Process

### Stop InvenTree

Stop the InvenTree [web server](./processes.md#web-server) and [background worker](./processes.md#background-worker):

=== "Docker"

    ```
    docker compose down
    ```

    !!! tip "Docker Directory"
        All `docker compose` commands must be performed in the same directory as the [docker-compose.yml file](./docker_install.md#required-files)

=== "Package Installer"

    No action is required - InvenTree is stopped automatically when the package is updated.

=== "Bare Metal"

    ```
    sudo systemctl stop inventree
    ```

    !!! info "Service Manager"
        This command assumes that you are using the [systemd services](./install.md#install-service-files). If you manage the InvenTree processes in a different way, ensure that both processes are stopped.

### Update Software

Download the new version of InvenTree:

=== "Docker"

    ```
    docker compose pull
    ```

    !!! info "Tagged Version"
        To update to a particular version of InvenTree, edit the `INVENTREE_TAG` variable in the `.env` file before running this command.

    !!! info "Custom Image"
        If you use a [custom docker image](./docker_install.md#install-custom-packages), also run `docker compose build --pull` to rebuild it with the new version.

=== "Package Installer"

    ```
    sudo apt-get update
    sudo apt-get install --only-upgrade inventree
    ```

    This command performs the entire update process: it stops InvenTree, installs the new version, runs `{{ invoke("update") }}` and then starts InvenTree again. Check the output for any errors.

=== "Bare Metal"

    Switch to the `inventree` user, and download the latest source code for the current branch:

    ```
    sudo su inventree
    cd /opt/inventree
    git pull
    ```

    !!! info "Release Versions"
        To update to a particular version of InvenTree, check out the matching tag instead: `git fetch --tags` and then `git checkout <version>`

### Run the Update Command

Run the `{{ invoke("update") }}` command, to update the InvenTree database and other files to match the new version:

=== "Docker"

    ```
    {{ invoke("update", "docker") }}
    ```

=== "Package Installer"

    No action is required - this command is run automatically when the package is updated.

=== "Bare Metal"

    As the `inventree` user, activate the virtual environment and run the update command:

    ```
    cd /opt/inventree
    source ./env/bin/activate
    {{ invoke("update") }}
    ```

    !!! info "User Interface"
        For release versions, the matching user interface is downloaded automatically. For any other version, [Node.js and Yarn](./install.md#install-nodejs) must be installed to build it.

This command performs the following steps:

- Installs any new or updated Python packages (including plugins)
- Creates a backup of the database and media files
- Performs the required database migrations
- Updates the user interface and other static files

!!! info "Skip Backup"
    To skip the automatic backup, add the `--skip-backup` flag to the `{{ invoke("update") }}` command

!!! warning "Migration Errors"
    Never create or merge migration files on an InvenTree installation (e.g. with `makemigrations --merge`), even if an error message suggests it. If the update reports a migration conflict, or the error [INVE-E22](../settings/error_codes.md#inve-e22), follow the instructions for that error.

### Start InvenTree

Once the update command has completed successfully, start InvenTree again:

=== "Docker"

    ```
    docker compose up -d
    ```

=== "Package Installer"

    No action is required - InvenTree is started automatically once the package has been updated.

=== "Bare Metal"

    Close the `inventree` user shell to return to your own account, and then start InvenTree:

    ```
    exit
    sudo systemctl start inventree
    ```

### Check the Installation

Open InvenTree in your web browser, and check that the [new version is displayed](./manage.md#version-information).

If the update was not successful, check the [server logs](./manage.md#server-logs) for errors. Refer to the [update issues](../faq.md#update-issues) section of the FAQ for solutions to common problems.

## Migrating from Supervisor

*This section only applies to older bare metal installations.*

Earlier versions of the [bare metal installation guide](./install.md) used [supervisor](http://supervisord.org/) to manage the InvenTree processes. To move an existing installation to systemd:

1. Stop the supervisor processes, so that port 8000 is free: `sudo supervisorctl stop inventree-server inventree-cluster`
1. Remove the `[program:inventree-server]` and `[program:inventree-cluster]` sections from `/etc/supervisor/supervisord.conf`, or stop supervisor entirely if InvenTree was the only program it managed
1. Install and start the [systemd services](./install.md#install-service-files)

Log files are no longer written to `/home/inventree/log` - refer to the [server logs](./manage.md#server-logs) documentation instead.

!!! warning "Existing Installation Paths"
    Earlier versions of the guide installed InvenTree under `/home/inventree` (source code in `/home/inventree/src`, virtual environment in `/home/inventree/env`). If your installation uses these paths, there is no need to move it: edit the `WorkingDirectory` and `ExecStart` lines in `inventree-web.service` and `inventree-worker.service` to match, then run `sudo systemctl daemon-reload`.
