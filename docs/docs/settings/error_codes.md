## Error Codes

InvenTree provides error codes to help identify and diagnose issues. Error messages missing an error code should be reported on GitHub. These are critical errors which should be addressed as soon as possible.

Error codes are prefixed with `INVE-` and are followed by a letter to indicate the type of error and a number to indicate the specific error. Once a code is used it might not be reassigned to a different error, it can be marked as stricken from the list.

### INVE-E1
**No frontend included - Backend/web**

Only stable / production releases of InvenTree include the frontend panel. This is both a measure of resource-saving and attack surface reduction.

If you want to use the frontend panel, you can either:

- use a docker image that is version-tagged or the stable version
- use a package version that is from the stable or version stream - if you are and it is not working, run `{{ invoke("update", "installer") }}` to re-run the upgrade
- for a bare metal installation, use a release version (e.g. the `stable` branch) and run `{{ invoke("update") }}` to download the frontend, or [build the frontend](../start/install.md#build-user-interface) yourself - and then [restart InvenTree](../start/manage.md#restart-inventree)

Raise an issue if none of these options work.

### INVE-E2
**Wrong Invoke Path**

The used invoke executable is the wrong one. InvenTree needs to have
You probably have a reference to invoke or a directory with invoke in your PATH variable that is not in InvenTrees virtual environment. You can check this by running `which invoke` and `which python` in your installations base directory and compare the output. If they are not the same, you need to adjust your PATH variable to point to the correct virtual environment before it lists other directories with invoke.

### INVE-E3
**Report Context use custom QuerySet**

As the `django.db.models.QuerySet` is not a generic class, we would loose type information without `django-stubs`. Therefore use the `report.mixins.QuerySet` generic class when typing a report context.

### INVE-E4
**Model missing report_context return type annotation**

Models that implement the `InvenTreeReportMixin` must have an explicit return type annotation for the `report_context` function.

### INVE-E5
**Rulesets have issues - Backend**

The rulesets used for managing user/group/oAuth permissions have an issue.
This might be caused by an addition or removal of models to the code base. Running the test suit should surface more logs with the error code indicating the exact infractions.

### INVE-E6
**Scopes have issues - Backend**

The scopes used for oAuth permissions have an issue and do not match the rulesets.
This might be caused by an addition or removal of models to the code base or changes to the rulesets. Running the test suit should surface more logs with the error code indicating the exact infractions.

### INVE-E7
**The host used does not match settings - Backend**

The settings for SITE_URL and ALLOWED_HOSTS do not match the host used to access the server. This might lead to issues with CSRF protection, CORS and other security features.
The settings must be adjusted.

### INVE-E8
**Email log deletion is protected - Backend**

The email log is protected from deletion by a setting. This was set by an administrator to prevent accidental deletion of emails.
If you want to delete the email log, you need to get the [`INVENTREE_PROTECT_EMAIL_LOG`](../settings/global.md#scheduled-tasks) setting set to `False`.

### INVE-E9
**Transition handler error - Backend**
An error occurred while discovering or executing a transition handler. This likely indicates a faulty or incompatible plugin.
This error is raised by a plugin with the `TransitionMixin` and can be debugged by looking into the [server logs](../start/manage.md#server-logs) for more information.

### INVE-E10
**Plugin cannot be uninstalled or deactivated - Backend**
A plugin cannot be uninstalled if it is mandatory, a sample or a built-in plugin. Mandatory plugins can not be deactivated.

This is to prevent accidental removal of essential system or compliance functionality. If you want to remove/deactivate a mandatory plugin, you need to remove it from the `INVENTREE_PLUGINS_MANDATORY` [setting](../start/config.md#plugin-options). Sample and built-in plugins can not be uninstalled at all but might be deactivated.

See [Mandatory Plugins](../plugins/index.md#mandatory-plugins) for more information.

### INVE-E11
**Plugin cannot override final method - Backend**
A plugin is not allowed to override a *final method* from the `InvenTreePlugin` class.

This is a security measure to prevent plugins from changing the core functionality of InvenTree. The code of the plugin must be changed to not override functions that are marked as *final*.

### INVE-E12
**Plugin returned invalid machine type - Backend**

An error occurred when discovering or initializing a machine type from a plugin. This likely indicates a faulty or incompatible plugin.

### INVE-E13
**Error reading InvenTree configuration file**

An error occurred while reading the InvenTree configuration file. This might be caused by a syntax error or invalid value in the configuration file.

### INVE-E14
**Could not import Django**

Django is not installed in the current Python environment. This means that the InvenTree backend is not running within the correct [python virtual environment](../start/install.md#create-virtual-environment) or that the required Python packages were not installed correctly.

### INVE-E15
**Python version not supported**

This error occurs attempting to run InvenTree on a version of Python which is older than the minimum required version. We [require Python {{ config.extra.min_python_version }} or newer](../start/index.md#python-requirements)

### INVE-E16
**Restore was stopped due to critical issues with backup environment - Backend**

A potentially critical mismatch between the backup environment and the current restore environment was detected during the restore process. The restore was stopped to prevent potential data loss or corruption. Check the logs for more information about the detected issues.

While using [invoke](../start/invoke.md), this can be overridden with the `--restore-allow-newer-version` flag.

### INVE-E17
**Error rendering component**

An error occurred while rendering a component in the frontend. Typically this is caused by a browser caching issue, and can be resolved by clearing the browser cache and refreshing the page. If the issue persists, check the browser console for more information about the error.

### INVE-E18

**Top Level Domain Required**

The InvenTree server failed to start, because the configured server URL does not include a top-level domain (TLD). A valid TLD is required for proper operation.

### INVE-E19
**Database stuck mid-way through pre-1.0.0 migration squash - Backend**

If your installation is currently running a version of InvenTree older than `1.0.0`, you must first update to the `1.0.0` release before updating further. See [Updating from Pre 1.0.0](../start/migrate.md#updating-from-pre-100) for the full upgrade procedure.

### INVE-E20
**Plugin registry mismatch - Backend**

An InvenTree process (web server or background worker) reloaded its plugins, but could not reproduce the plugin registry state published by another process. This typically means that the processes have loaded different plugins, or different versions of the same plugin - e.g. after a plugin (or one of its dependencies) was updated outside of InvenTree.

The affected process stops reloading its plugins to prevent an endless reload loop. [Restart InvenTree](../start/manage.md#restart-inventree) to resolve this error. See [reloading plugins](../plugins/install.md#reloading-plugins) for further information.

### INVE-E21
**Resource locked by another process - Backend**

An API request attempted to modify an object that is currently locked by another long-running process. This typically occurs when multiple processes are trying to update the same object concurrently.

The request will return a `409 Conflict` response. Retry the request after the other process has completed its operation.

#### INVE-E22
**Database migration files do not match this release - Backend**

The database migration files on disk do not match the list of migration files which ship with this version of InvenTree. To protect your database, InvenTree refuses to run database migrations (or to merge conflicting migrations) until this is resolved.

The error message lists each affected file:

- **Unexpected migration files** are not part of this InvenTree release. They are typically created locally by running `makemigrations` or `makemigrations --merge`, or were generated automatically by the update process of older InvenTree versions (before `1.5.0`). Such files can silently corrupt the migration history.
- **Missing migration files** are part of this release, but were not found on disk. This indicates an incomplete or modified installation.

!!! danger "Do not merge migrations"
    Do not run `makemigrations --merge` to resolve a migration conflict on an InvenTree installation, even if a log message suggests it. A migration conflict means that unexpected migration files are present.

To resolve this error:

1. Make a backup of your database
2. Move each listed unexpected file out of the `migrations` directory (keep a copy, rather than deleting it)
3. If files are missing, reinstall the current InvenTree version
4. Run the update again (e.g. `{{ invoke("update") }}`)

Migration files which have been applied to the database are tracked in the `django_migrations` database table. Removing an unexpected migration file which was already applied leaves its entry in this table, which is ignored. If an unexpected migration file made changes to the database schema, ask for help on [GitHub](https://github.com/inventree/InvenTree/issues) before removing it.

If you are developing InvenTree, run `{{ invoke("migrate --detect") }}` to update the migration manifest after creating migration files - see [migration files](../develop/contributing.md#migration-files).

### INVE-E23
**Static files could not be loaded - Backend/web**

The user interface is installed, but the browser could not load the static files (e.g. JavaScript) which it requires. The InvenTree web server does not deliver these files in a production environment - they must be served by a [proxy server](../start/processes.md#proxy-server).

Check the following:

- Access InvenTree via the address of the proxy server (the [site URL](../start/config.md#site-url)), and not directly via the port of the InvenTree web server (e.g. port 8000)
- The proxy server is running, and is configured to serve the `/static/` path from the InvenTree static files directory. For a bare metal installation, refer to the [proxy server setup instructions](../start/install.md#configure-proxy-server)
- The user account which runs the proxy server can read the static files directory
- The static files are up to date - run `{{ invoke("update") }}` (or `{{ invoke("static") }}`) to collect them again
- If InvenTree has just been updated, reload the page to clear any outdated files from the browser

To identify the cause, open the network tab of the browser developer tools and reload the page. Requests to `/static/` which are redirected (status 302) have reached the InvenTree web server, and are not being handled by the proxy server.

This message may also be displayed briefly if the page is slow to load.

## Warning Codes

These are non-critical errors which should be addressed when possible.

### INVE-W1
**Current branch could not be detected - Backend**

During startup of the backend InvenTree tries to detect branch, commit hash and commit date to surface on various points in the UI, through tags and in the API.
This information is not needed for operation but very helpful for debugging and support. These issues might be caused by running a deployment version that delivers without git information, not having git installed or not having dulwich installed.
You can ignore this warning if you are not interested in the git information.


### INVE-W2
**Dulwich module not found - Backend**

See [INVE-W1](#inve-w1)


### INVE-W3
**Could not detect git information - Backend**

See [INVE-W1](#inve-w1)


### INVE-W4
**Server is running in debug mode - Backend**

InvenTree is running in debug mode. This is **not** recommended for production use, as it exposes sensitive information and makes the server more vulnerable to attacks. Debug mode is not intended for production/exposed instances, **even for short duration**.

It is recommended to run InvenTree in production mode for better security and performance. See [Debug Mode Information](../start/index.md#debug-mode).


### INVE-W5
**Background worker process not running - Backend**

The background worker seems to not be running. This is detected by a heartbeat that runs all 5 minutes - this error triggers after not being run in the last 10 minutes.
Check if the process for background workers is running and reaching the database. Steps vary between deployment methods.
See [Background Worker Information](../start/processes.md#background-worker).


### INVE-W6
**Server restart required - Backend**

The server needs a restart due to changes in settings. Refer to the instructions to [restart InvenTree](../start/manage.md#restart-inventree) for your installation method.


### INVE-W7
**Email settings not configured - Backend**

Not all required settings for sending emails are configured. Not having an email provider configured might lead to degraded processes as password reset, update notifications and user notifications can not work. Setting up email is recommended.
See [Email information](../start/config.md#email-settings).


### INVE-W8
**Database Migrations required - Backend**

There are database migrations waiting to be applied. This might lead to integrity and availability issues. Applying migrations as soon as possible is recommended.

Some deployment methods support [auto applying of updates](../start/config.md#auto-update). See also [Updating InvenTree](../start/update.md).
Steps very between deployment methods.


### INVE-W9
**Wrong Invoke Environment - Backend**

The command that was used to run invoke is not the one that is recommended. This might be caused by a wrong PATH variable or by thinking you are using a different deployment method.
The warning text will show the recommended command for intended use.

### INVE-W10
**Config not in recommended directory - Backend**

A configuration file is not in the recommended directory. This might lead to issues with the deployment method you are using. It might also lead to confusion.

The warning text will show the recommended directory for your deployment method.

### INVE-W11
**Registration cannot be enabled because of email settings - Backend**

Registration was enabled but the email settings are not configured correctly. This might lead to issues with user registration, password reset and other authentication features that require email.

Therefore the registration user interface elements will not be shown.


To enable registration, the email settings must be configured correctly. See  [email configuration](../start/config.md#email-settings).

### INVE-W12
**Signup attempt blocked because registration is disabled - Backend**

A user attempted to sign up but registration is currently disabled via the system settings. This is to prevent unauthorized or unwanted user registrations.

To enable registration, adjust the relevant settings (for regular or SSO registration) to allow user signups.

### INVE-W13
**Current environment inconsistent with backup environment - Backend**

The environment in which the backup was taken does not match the current environment. This might lead to issues with restoring the backup, as the backup might contain data that is not compatible with the current environment. Plugins for example might be missing or are present in a different version - this can lead to issues with restoring the backup.

This warning will not prevent you from restoring the backup but it is recommended to ensure the mentioned issues are resolved before restoring the backup to prevent issues with the restored instance.

### INVE-W14
**Elevated privileges - Backend**

A user is logged in with elevated privileges. This might be a superuser or a administrator user. These types of users have elevated permissions and should not be used for regular usage.
Use separate accounts for administrative tasks and regular usage to reduce risk. Make sure to review the [permission documentation](../concepts/permissions.md#dangerous-user-flags).

### INVE-W15
**Process interrupted by user - Backend**

A process was interrupted by the user, likely by a keyboard interrupt. This might lead to issues with the process that was interrupted, as it might not have completed its task. This is especially relevant for processes that are not idempotent or that do not have a good rollback mechanism.

### INVE-W16
**CORS is set to allow all origins - Backend**

The CORS settings are set to allow all origins. This might lead to security issues, as it allows any website to make requests to the InvenTree server. It is recommended to restrict the CORS settings to only allow trusted origins.

CORS settings only affect user browsers that respect them. Setting them correctly is not a replacement for proper network segmentation (via firewalls, VPNs, proxies, etc.) and should be used in addition to them.

Use the INVENTREE_CORS_ORIGIN_ALLOW_ALL and INVENTREE_CORS_ORIGIN_WHITELIST settings - see the [Server Access settings](../start/config.md#server-access).

### INVE-W17
**Audit log middleware missing from configuration - Backend**

The `middleware` list provided in the configuration file does not include the audit log middleware (`audit.middleware.InvenTreeAuditlogMiddleware`). This middleware is required for audit log entries to record which user made each change.

The middleware has been added automatically. To remove this warning, add it to the `middleware` list in your configuration file (after `django_structlog.middlewares.RequestMiddleware`).

### INVE-W18
**Basic authentication is enabled - Backend**

Basic (username:password) authentication against the API is enabled via the `basic` key in the `INVENTREE_AUTH_METHODS` / `auth_methods` dict setting. Sending the user password with every request increases the impact of leaked credentials and makes the API a simpler target for brute-force attacks. Basic authentication also bypasses the interactive login flow and does not work for users with multi-factor authentication enabled.

It is recommended to disable basic authentication and use [Token or OAuth2 authentication](../api/index.md#authentication) instead - see the [Authentication settings](../start/config.md#authentication).

### INVE-W20
**Password authentication not allowed due to MFA - Backend**

Password authentication is not allowed if the user has MFA enabled or if MFA is enforced globally. Use token or OAuth2 authentication instead.

### INVE-W21
**Unsupported class removed from configuration - Backend**

The `middleware` or `authentication_backends` list provided in the configuration file includes a class which is not supported, as it would bypass security checks.

The class has been removed automatically. To remove this warning, remove it from the list in your configuration file.

### INVE-W22
**Plugin integration is disabled - Backend**

An active plugin makes use of a plugin integration (mixin) which is disabled in the global settings. The affected functionality of the plugin (e.g. custom URLs, scheduled tasks, event handling or user interface elements) will not work until the integration is enabled.

The message lists each affected plugin, together with the plugin settings which need to be enabled. Enable the listed settings in the [plugin settings](./global.md#plugin-settings) (a server restart may be required), or deactivate the plugin if it is not needed.

If the check itself fails, the message "Unable to check plugin integrations" is shown instead. Check the [server logs](../start/manage.md#server-logs) for details.

### INVE-W23
**Allowed hosts is set to allow all hosts - Backend**

The `INVENTREE_ALLOWED_HOSTS` / `allowed_hosts` setting contains `*`, which allows requests with any `Host` header. Older versions of the configuration file template set this value by default.

It is recommended to remove `*` and set the [site URL](../start/config.md#site-url) instead; the host of the site URL is allowed automatically. Any additional host names can be added to the allowed hosts list - see the [allowed hosts settings](../start/config.md#allowed-hosts).

This warning is also shown in [debug mode](../start/config.md#debug-mode), where all hosts are allowed if no allowed hosts are specified.

### INVE-W24
**Exception during mail delivery - Backend**

Collective exception for errors that occur during mail delivery. This might be caused by a misconfiguration of the email provider or a network issue.
These issues are raised directly from the mail backend so it is unlikely that the error is caused by django or InvenTree itself.
Check the [server logs](../start/manage.md#server-logs) for more information.

## Information Codes

These are not errors but information messages. They might point out potential issues or just provide information.

### INVE-I1
**Setting overridden - Backend**
Overriding a global setting with a different value than the current one.

See [Override global settings](../settings/global.md#override-global-settings) for more information.

### INVE-I2
**Issue with filtering serializer or decorator - Backend**

An issue was detected with the application of a filtering serializer or decorator. This might lead to unexpected behaviour or performance issues. Therefore an issue is raised to make the developer aware of the possible issue. Look into the docstrings of enable_filter, FilterableSerializerField or FilterableSerializerMixin.

This warning should only be raised during development and not in production, if you recently installed a plugin you might want to contact the plugin author.

### INVE-I3
**Backup and restore information - Backend**
Information about the metadata of a backup being restored or the environment in which a backup is being restored to. This information can be helpful to understand the backup and restore process and to identify potential issues with the backup or the restore process.

### INVE-M (InvenTree Miscellaneous)

Miscellaneous — These are information messages that might be used to mark debug information or other messages helpful for the InvenTree team to understand behaviour.
