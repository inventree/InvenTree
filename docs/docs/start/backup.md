---
title: Data Backup
---

## Data Backup

Backup functionality is provided natively using the [django-dbbackup library](https://archmonger.github.io/django-dbbackup/5.0.0/). This library provides multiple options for creating backups of your InvenTree database and media files. In addition to local storage backup, multiple external storage solutions are supported (such as Amazon S3 or Dropbox).

Note that a *backup* operation is not the same as [migrating data](./migrate.md). While data *migration* exports data into a database-agnostic JSON file, *backup* exports a native database file and media file archive.

The commands on this page depend on how InvenTree was installed - select your installation method in the tabs below.

=== "Docker"

    All `docker compose` commands must be performed in the same directory as the [docker-compose.yml file](./docker_install.md#required-files).

=== "Package Installer"

    All `invoke` commands are run using the `sudo inventree run` command.

=== "Bare Metal"

    All `invoke` commands must be performed as the `inventree` user, with the virtual environment activated:

    ```
    sudo su inventree
    cd /opt/inventree
    source ./env/bin/activate
    ```

### Backup Contents

Each backup consists of two files:

| File | Contents |
| --- | --- |
| Database | All records in the InvenTree database |
| Media | All uploaded files, such as images, attachments and report templates |

!!! warning "Configuration Files"
    The InvenTree configuration is *not* included in the backup. Keep a separate copy of your configuration file (or `.env` file), secret key files and `plugins.txt` file, and store it securely as these files contain passwords and keys.

## Create a Backup

### Manual Backup

To create a backup of the database and media files, run the `invoke backup` command:

=== "Docker"

    ```
    docker compose run --rm inventree-server invoke backup
    ```

=== "Package Installer"

    ```
    sudo inventree run invoke backup
    ```

=== "Bare Metal"

    ```
    invoke backup
    ```

The following options are available:

```
{{ invoke_commands('backup --help') }}
```

!!! info "Path Option"
    Use the `--path` option to store a single backup in a different local directory. The directory is used instead of the configured [storage backend](#storage-backend), and is created if it does not exist. To restore this backup, provide the same `--path` option to the `invoke restore` command. For docker installations, the directory must be inside the external volume (e.g. `data/my-backup`), otherwise the files are lost when the container is removed.

### Backup Location

By default, backup files are stored in the InvenTree data directory:

=== "Docker"

    The `backup` directory, in the external volume specified by the `INVENTREE_EXT_VOLUME` variable in the `.env` file.

=== "Package Installer"

    `/opt/inventree/data/backup`

=== "Bare Metal"

    `/opt/inventree/data/backup`

!!! warning "Store Backups Separately"
    Backups which are stored on the same machine as InvenTree do not protect against hardware failure. Copy the backup files to a separate location, or use an external [storage backend](#storage-backend).

### Backup During Update

When [updating your InvenTree installation](./update.md), a backup operation is automatically performed.

!!! info "Skip Backup Step"
    You can opt to skip the backup step during the update process by adding the `--skip-backup` option.

### Automatic Backup

InvenTree can be configured to create backups automatically at a regular interval (daily, by default). The [background worker](./processes.md#background-worker) must be running to perform automatic backups.

Automatic backup is disabled by default, and must be enabled by an admin user. The following options are available in the [global settings](../settings/global.md):

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ globalsetting("INVENTREE_BACKUP_ENABLE") }}
{{ globalsetting("INVENTREE_BACKUP_DAYS") }}

Old backup files are removed after each automatic backup. The number of files to keep is set by the `INVENTREE_BACKUP_KEEP_COUNT` [configuration option](#configuration).

## View Backups

To view a list of available backups, run the `invoke listbackups` command:

=== "Docker"

    ```
    docker compose run --rm inventree-server invoke listbackups
    ```

=== "Package Installer"

    ```
    sudo inventree run invoke listbackups
    ```

=== "Bare Metal"

    ```
    invoke listbackups
    ```

## Restore from Backup

!!! danger "Data Loss"
    Restoring a backup replaces the contents of the InvenTree database. Any changes made since the backup was created are lost.

!!! warning "Database Version"
    When performing backup and restore operations, it is *imperative* that you are running from the same installed version of InvenTree. Different InvenTree versions may have different database schemas, which render backup / restore operations incompatible.

### Stop InvenTree

Stop the InvenTree web server and background worker, so that the database is not in use:

=== "Docker"

    ```
    docker compose stop inventree-server inventree-worker
    ```

=== "Package Installer"

    ```
    sudo systemctl stop inventree
    ```

=== "Bare Metal"

    From your own user account (as the `inventree` user does not have `sudo` access):

    ```
    sudo systemctl stop inventree
    ```

### Restore Data

To restore the most recent backup, run the `invoke restore` command:

=== "Docker"

    ```
    docker compose run --rm inventree-server invoke restore
    ```

=== "Package Installer"

    ```
    sudo inventree run invoke restore
    ```

=== "Bare Metal"

    As the `inventree` user, with the virtual environment activated:

    ```
    invoke restore
    ```

To restore a different backup, specify the file names as shown by the [list of available backups](#view-backups):

=== "Docker"

    ```
    docker compose run --rm inventree-server invoke restore --db-file <database-file> --media-file <media-file>
    ```

=== "Package Installer"

    ```
    sudo inventree run invoke restore --db-file <database-file> --media-file <media-file>
    ```

=== "Bare Metal"

    ```
    invoke restore --db-file <database-file> --media-file <media-file>
    ```

!!! info "Existing Media Files"
    By default, only missing media files are restored, and existing files are not changed. To replace existing files with the versions from the backup, add the `--replace-media` option. Files which are not part of the backup are never removed.

The following options are available:

```
{{ invoke_commands('restore --help') }}
```

### Start InvenTree

Once the data has been restored, start InvenTree again:

=== "Docker"

    ```
    docker compose up -d
    ```

=== "Package Installer"

    ```
    sudo systemctl start inventree
    ```

=== "Bare Metal"

    From your own user account:

    ```
    sudo systemctl start inventree
    ```

## Configuration

The django-dbbackup library provides [multiple configuration options](https://archmonger.github.io/django-dbbackup/5.0.0/configuration/), a subset of which are exposed via InvenTree.

The following configuration options are available for backup:

{{ configtable() }}
{{ configsetting("INVENTREE_BACKUP_STORAGE") }} Backup storage backend. Refer to the [storage backend documentation](#storage-backend). |
{{ configsetting("INVENTREE_BACKUP_DIR") }} Backup storage directory. |
{{ configsetting("INVENTREE_BACKUP_OPTIONS", default="{}") }} Specific options for the selected storage backend (dict) |
{{ configsetting("INVENTREE_BACKUP_CONNECTOR_OPTIONS") }} Specific options for the database connector (dict). Refer to the [database connector options](#database-connector) |
{{ configsetting("INVENTREE_BACKUP_SEND_EMAIL") }} If True, an email is sent to the site admin when an error occurs during a backup or restore procedure. |
{{ configsetting("INVENTREE_BACKUP_EMAIL_PREFIX") }} Prefix for the subject line of backup-related emails. |
{{ configsetting("INVENTREE_BACKUP_GPG_RECIPIENT") }} Specify GPG recipient if using encryption for backups. |
{{ configsetting("INVENTREE_BACKUP_KEEP_COUNT") }} Number of historical backup files to keep (when using the `--clean` flag). |
{{ configsetting("INVENTREE_BACKUP_DATE_FORMAT") }} Date format string used to format timestamps in backup filenames. |
{{ configsetting("INVENTREE_BACKUP_DATABASE_FILENAME_TEMPLATE") }} Template string used to generate database backup filenames. |
{{ configsetting("INVENTREE_BACKUP_MEDIA_FILENAME_TEMPLATE") }} Template string used to generate media backup filenames. |
{{ configsetting("INVENTREE_BACKUP_RESTORE_ALLOW_NEWER_VERSION") }} If True, allows restoring a backup created with a newer version of InvenTree. This is dangerous as it can lead to hard-to-debug data loss. |


### Storage Backend

There are multiple backends available for storing and retrieving backup files. The default option is to use the local filesystem. Integration of other storage backends is provided by the django-storages library (which needs to be installed separately).

If you want to use an external storage provider, extra configuration is required. As a starting point, refer to the [django-dbbackup documentation](https://archmonger.github.io/django-dbbackup/5.0.0/storage/).

Each storage backend may have its own specific configuration options and package requirements. Specific storage configuration options are specified using the `backup_options` dict (in the [configuration file](./config.md#backup-file-storage)), and passed through to the storage backend.

### Database Connector

Different database connection options are available, depending on the database backend in use.

These options can be passed through via the `INVENTREE_BACKUP_CONNECTOR_OPTIONS` environment variable, or via the `backup_connector_options` value in the configuration file.

Refer to the [database connector documentation](https://archmonger.github.io/django-dbbackup/5.0.0/databases/) for more information on the available options.

### Backup Filename Formatting

There are multiple configuration options available to control the formatting of backup filenames. These options are listed in the table above.

For more information about the available formatting options, refer to the [django-dbbackup documentation](https://archmonger.github.io/django-dbbackup/latest/configuration/#dbbackup_filename_template).

## Advanced Usage

Not all functionality of the db-backup library is exposed by default. For advanced usage (not covered by the documentation above), refer to the [django-dbbackup commands documentation](https://archmonger.github.io/django-dbbackup/5.0.0/commands/).

!!! warning "Advanced Users Only"
    Any advanced usage assumes some underlying knowledge of django, and is not documented here.

## Example: Google Cloud Storage

By default, InvenTree backups are stored on the local filesystem. However, it is possible to configure remote storage backends, such as Google Cloud Storage (GCS). Below is a *brief* example of how you might configure GCS for backup storage. However, please note that this is for informational purposes only - the InvenTree project does not provide direct support for third-party storage backends.

### External Documentation

As a starting point, refer to the external documentation for django-dbbackup: https://archmonger.github.io/django-dbbackup/latest/storage/#google-cloud-storage

### Install Dependencies

Google Cloud Storage requires the following additional Python package:

```
django-storages[google]
```

Refer to the instructions to [install additional packages](../plugins/install.md#additional-packages) for your installation method. For docker installations, a custom docker image is required, as the storage backend must be available before any plugins are loaded.

### Select Storage Backend

You will need to change the storage backend, which is set via the `INVENTREE_BACKUP_STORAGE` environment variable, or via `backup_storage` in the configuration file:

```yaml
backup_storage: storages.backends.gcloud.GoogleCloudStorage
```

### Configure Backend Options

You will need to also specify the required options for the GCS backend. This is done via the `INVENTREE_BACKUP_OPTIONS` environment variable, or via `backup_options` in the configuration file. An example configuration might look like:

```yaml
backup_options:
  bucket_name: 'your_bucket_name'
  project_id: 'your_project_id'
```

### Advanced Configuration

There are other options available for the GCS storage backend - refer to the [GCS documentation](https://django-storages.readthedocs.io/en/latest/backends/gcloud.html) for more information.

### Other Backends

Other storage backends are also supported via the django-storages library, such as Amazon S3, Dropbox, and more. This is outside the scope of this documentation - refer to the external documentation links on this page for more information.
