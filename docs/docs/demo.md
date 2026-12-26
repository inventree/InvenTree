---
title: InvenTree Demo
---

## InvenTree Demo

If you are interested in trying out InvenTree, you can access the InvenTree demo instance at [https://demo.inventree.org](https://demo.inventree.org).

This page is populated with a sample dataset, which is reset every 24 hours.

You can read more about the InvenTree demo here: [https://inventree.org/demo](https://inventree.org/demo)

### User Accounts

The demo instance has a number of user accounts which you can use to explore the system:

| Username | Password | Staff Access | Enabled | Description |
| -------- | -------- | ------------ | ------- | ----------- |
| noaccess | youshallnotpass | No | Yes | Can login, but has no permissions |
| allaccess | nolimits | No | Yes | View / create / edit all pages and items |
| reader | readonly | No | Yes | Can view all pages but cannot create, edit or delete database records |
| engineer | partsonly | No | Yes | Can manage parts, view stock, but no access to purchase orders or sales orders |
| steven | wizardstaff | Yes | Yes | Staff account, can access some admin sections |
| ian | inactive | No | No | Inactive account, cannot log in |
| susan | inactive | No | No | Inactive account, cannot log in |
| admin | inventree | Yes | Yes | Superuser account, can access all parts of the system |

### Dataset

The demo instance is populated with a sample dataset, which is reset every 24 hours.

The source data used in the demo instance can be found on our [GitHub page](https://github.com/inventree/demo-dataset).

## Local Setup

The demo dataset can be loaded into your own InvenTree installation, for initial testing. Select your installation method in the tabs below, and refer to [running invoke commands](./start/invoke.md#running-invoke-commands) for more information on how these commands are run.

### Load Demo Data

!!! danger "Data Loss"
    This command **deletes all existing data** in your InvenTree database, without asking for confirmation. Do not run it on a production system.

To load the demo dataset, run the following command:

=== "Docker"

    ```
    docker compose run --rm inventree-server invoke dev.setup-test -i
    ```

=== "Package Installer"

    ```
    sudo inventree run invoke dev.setup-test -i
    ```

=== "Bare Metal"

    ```
    invoke dev.setup-test -i
    ```

The dataset is downloaded from GitHub, which requires that `git` is installed. It is already included in the docker image.

!!! warning "Demo User Accounts"
    Any existing user accounts are replaced with the [demo user accounts](#user-accounts), which have publicly known passwords. Do not load the demo dataset on a server which can be accessed from the internet.

### Clear Data

!!! danger "Data Loss"
    This command **deletes all existing data** in your InvenTree database, including any data that you have added yourself.

To clear the demo data, and start afresh with an empty database, run the following command:

=== "Docker"

    ```
    docker compose run --rm inventree-server invoke dev.delete-data
    ```

=== "Package Installer"

    ```
    sudo inventree run invoke dev.delete-data
    ```

=== "Bare Metal"

    ```
    invoke dev.delete-data
    ```

All user accounts are also deleted, so you must [create a new superuser account](./start/accounts.md#create-superuser) before you can log in. Uploaded media files are not deleted.
