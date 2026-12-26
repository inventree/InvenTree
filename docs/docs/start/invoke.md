---
title: Invoke Tool
---

## Invoke Tool

InvenTree uses the [invoke](https://www.pyinvoke.org/) tool to manage various system administration tasks. Invoke is a powerful python-based task execution tool, which allows for the creation of custom tasks and command-line utilities.

### Installation

InvenTree setup and administration requires that the invoke tool is installed. This is usually installed automatically as part of the InvenTree installation process - however (if you are configuring InvenTree from source) you may need to install it manually.

To install the invoke tool, run the following command:

```
pip install -U invoke
```

### Minimum Version

The minimum required version of the invoke tool is `{{ config.extra.min_invoke_version }}`.

To determine the version of invoke you have installed, run either:

```
invoke --version
```
```
python -m invoke --version
```

If you are running an older version of invoke, ensure it is updated to the latest version:

```
pip install -U invoke
```

## Running Invoke Commands

The way that `invoke` commands are run depends on how InvenTree was installed. For example, to run the `version` task:

=== "Docker"

    Run the command inside the InvenTree container:

    ```
    {{ invoke("version", "docker") }}
    ```

    !!! tip "Docker Directory"
        All `docker compose` commands must be performed in the same directory as the [docker-compose.yml file](./docker_install.md#required-files)

=== "Package Installer"

    Add the `sudo inventree run` prefix to the command:

    ```
    {{ invoke("version", "installer") }}
    ```

    !!! info "User Account"
        Use `sudo` from your own user account. The `inventree run` command then automatically switches to the `inventree` user, so that any new files have the correct ownership. Do not run the `invoke` command directly as the root user.

=== "Bare Metal"

    Switch to the `inventree` user, and activate the virtual environment:

    ```
    sudo su inventree
    cd /opt/inventree
    source ./env/bin/activate
    ```

    Then, run the command from the top-level InvenTree source directory (which contains the [tasks.py]({{ sourcefile("tasks.py") }}) file):

    ```
    {{ invoke("version") }}
    ```

!!! info "Command Examples"
    In places where this documentation only shows the `invoke` command itself, run it as shown above for your installation method.

## Available Tasks

To display a list of the available InvenTree administration actions, run the following command:

```
{{ invoke("--list") }}
```

This provides a list of the available invoke commands - also displayed below:

```
{{ invoke_commands() }}
```

### Task Information

Each task has a brief description of its purpose, which is displayed when running the `{{ invoke("--list") }}` command. To find more detailed information about a specific task, run the command with the `--help` flag.

For example, to find more information about the `update` task, run:

```
{{ invoke("update --help") }}
```

```
{{ invoke_commands('update --help') }}
```

### Internal Tasks

Tasks with the `int.` prefix are internal tasks, and are not intended for general use. These are called by other tasks, and should generally not be called directly.

### Developer Tasks

Tasks with the `dev.` prefix are tasks intended for InvenTree developers, and are also not intended for general use.

## Common Issues

Below are some common issues that users may encounter when using the `invoke` tool, and how to resolve them.

### Command 'invoke' not found

If the `invoke` command does not work, either the command was not run [in the correct way](#running-invoke-commands) for your installation method, or the invoke tool has not been [installed correctly](#installation).

For a bare metal installation, check that the virtual environment is activated and that it contains the `invoke` tool:

```
which invoke
```

This should return a path inside the virtual environment (e.g. `/opt/inventree/env/bin/invoke`).

### Invoke Version

If the installed version of invoke is too old, users may see error messages during the installation procedure, such as:

- *'update' did not receive all required positional arguments!*
- *Function has keyword-only arguments or annotations*

Ensure that the installed version of invoke is [up to date](#minimum-version).

### Can't find any collection named 'tasks'

It means that the `invoke` tool is not able to locate the InvenTree task collection. Ensure that you are running the command [in the correct way](#running-invoke-commands) for your installation method. For a bare metal installation, the command must be run from the directory which contains the `tasks.py` file.
