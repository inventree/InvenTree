---
title: InvenTree Processes
---

## InvenTree Processes

InvenTree is a complex application, and there are a number of processes which must be running in order for the system to operate correctly. Typically, these processes are started automatically when the InvenTree application stack is launched. However, in some cases, it may be necessary to start these processes manually.

System administrators should be aware of the following processes when configuring an InvenTree installation:

### Database

At the core of the InvenTree application is the SQL database. The database is responsible for storing all of the persistent data which is used by the InvenTree application.

InvenTree supports a [number of database backends]({% include "django.html" %}/ref/databases) - which typically require their own process to be running.

Refer to the [database configuration guide](./config.md#database-options) for more information on selecting and configuring the database backend.

If running InvenTree via [docker compose](./docker_install.md), the database process is managed by the `inventree-db` service which provides a [Postgres docker container](https://hub.docker.com/_/postgres).

!!! tip "Postgres Recommended"
    We recommend using Postgres as the database backend for InvenTree, as it is a robust and scalable database which is well-suited to production use.

#### SQLite Limitations

!!! warning "SQLite Performance"
    SQLite is not recommended for production use, as it is not designed for high concurrency.

While SQLite is supported, it is strongly *not* recommended for a production installation, especially where there may be multiple users accessing the system concurrently. SQLite is designed for low-concurrency applications, and can experience performance issues when multiple users are accessing the database at the same time.

SQLite also does not support the row-level locking which InvenTree uses to protect against [concurrent updates](../concepts/concurrency.md#sqlite-limitations).

In addition to concurrency issues, there are other structural limitations which exist in SQLite that can prevent operations on large querysets.

If you are using SQLite, you should be aware of these limitations. It is important to ensure that the database file is stored on a fast storage medium (such as an SSD), and that the database options are configured correctly to minimize locking issues. Refer to the [database configuration guide](./config.md#database-options) for more information on configuring SQLite options.


### Web Server

The InvenTree web server is responsible for serving the InvenTree web interface to users. The web server is a [Django](https://www.djangoproject.com/) application, which is run using the [Gunicorn](https://gunicorn.org/) WSGI server.

The web server interfaces with the backend database and provides a [REST API](../api/index.md) (via the [Django REST framework](https://www.django-rest-framework.org/)) which is used by the frontend web interface.

In running InvenTree via [docker compose](./docker_install.md), the web server process is managed by the `inventree-server` service, which runs from a custom docker image.

### Proxy Server

In a production installation, the InvenTree web server application *does not* provide hosting of static files, or user-uploaded (media) files. Instead, these files should be served by a separate web server, such as [Caddy](https://caddyserver.com/), [Nginx](https://www.nginx.com/), or [Apache](https://httpd.apache.org/).

!!! info "Debug Mode"
    When running in [production mode](./index.md#debug-mode) (i.e. the `INVENTREE_DEBUG` flag is disabled), a separate web server is required for serving *static* and *media* files. In `DEBUG` mode, the django webserver facilitates delivery of *static* and *media* files, but this is explicitly not suitable for a production environment.

!!! tip "Read More"
    You can find further information in the [django documentation]({% include "django.html" %}/howto/static-files/deployment/).

A proxy server is required to store and serve static files (such as images, documents, etc) which are used by the InvenTree application. As django is not designed to serve static files in a production environment, a separate file server is required. For our docker compose setup, we use the `inventree-proxy` service, which runs a [Caddy](https://caddyserver.com/) proxy server to serve static files.

In addition to serving static files, the proxy server also provides a reverse proxy to the InvenTree web server, allowing the InvenTree web interface to be accessed via a standard HTTP/HTTPS port.

Further, it provides an authentication endpoint for accessing files in the `/static/` and `/media/` directories.

Finally, it provides a [Let's Encrypt](https://letsencrypt.org/) endpoint for automatic SSL certificate generation and renewal.

### Proxy Functionality

#### API and Web Requests

All API and web requests are reverse-proxied to the InvenTree django server. This allows the InvenTree web server to be accessed via a standard HTTP/HTTPS port, and allows the proxy server to handle SSL termination.

#### Static Files

Static files can be served without any need for authentication. In fact, they must be accessible *without* authentication, otherwise the unauthenticated views (such as the login screen) will not function correctly.

#### Media Files

It is highly recommended that the *media* files are served behind an authentication layer. This is because the media files are user-uploaded, and may contain sensitive information. Most modern web servers provide a way to serve files behind an authentication layer.

### Proxy Configuration

We provide some *sample* configuration files for getting your proxy server off the ground. The exact setup and configuration of your proxy server will depend on your specific requirements, and the software you choose to use. You may be integrating InvenTree with an existing web server, and the configuration may be different to the provided examples.

#### Example Configurations

**Caddy**

The [docker production example](./docker.md) provides an example using [Caddy](https://caddyserver.com) to serve *static* and *media* files, and redirecting other requests to the InvenTree web server itself. Caddy is a modern web server which is easy to configure and provides a number of useful features, including automatic SSL certificate generation.

You can find the sample Caddy configuration [here]({{ sourcefile("contrib/container/Caddyfile") }}).

**Nginx**

An alternative is to run nginx as the reverse proxy. Sample configuration files are provided for [docker]({{ sourcefile("contrib/container/nginx.conf") }}) and bare metal (`contrib/deploy/nginx/inventree.conf`) installations. Refer to the [bare metal installation guide](./install.md#configure-proxy-server) for setup instructions.

#### Extending the Proxy Configuration

You may wish to extend the proxy configuration to include additional features, based on your particular requirements. Some examples of where additional configuration may be required include:

- **Upstream Proxy**: You may be running the InvenTree server behind another proxy server, and need to configure the proxy server to forward requests to the upstream proxy.
- **Authentication**: You may wish to add an authentication layer to the proxy server, to restrict access to the InvenTree web interface.
- **SSL Termination**: You may wish to terminate SSL connections at the proxy server, and forward unencrypted traffic to the InvenTree web server.
- **Load Balancing**: You may wish to run multiple instances of the InvenTree web server, and use the proxy server to load balance between them.
- **Custom Error Pages**: You may wish to provide custom error pages for certain HTTP status codes.

!!! warning "No Support"
    We do not provide support for configuring your proxy server. The configuration of the proxy server is outside the scope of this documentation. If you require assistance with configuring your proxy server, please refer to the documentation for the specific software you are using.

#### Integrating with Existing Proxy

You may wish to integrate the InvenTree web server with an existing reverse proxy server - for example, a single NGINX, Traefik, or Caddy instance which already terminates SSL for other services on your network (common on NAS platforms such as TrueNAS, Unraid, or Synology). This is possible, but requires careful configuration to ensure that the static and media files are served correctly, and that InvenTree trusts requests forwarded from the upstream proxy.

*Note: Configuration of your external proxy server itself is outside the scope of this documentation - refer to the documentation for the specific software you are using.*

The pattern below outlines the InvenTree-side configuration that this setup always requires, regardless of which proxy software sits in front of it:

- Leave the bundled `inventree-proxy` (Caddy) container serving plain **HTTP** - do not enable [Automatic HTTPS](#enable-https), as Caddy will not be reachable directly for the ACME challenge. SSL termination is handled entirely by your existing external proxy instead.
- Publish the `inventree-proxy` container's HTTP port (`INVENTREE_HTTP_PORT`, see [change the port](#change-the-port)) on an address/port that your external proxy can reach, and point the external proxy's upstream/backend at that address.
- Set `INVENTREE_SITE_URL` to the externally-visible URL that users and the external proxy will actually use to reach InvenTree (e.g. `https://inventree.example.com`), even though InvenTree itself is only ever served over plain HTTP internally.
- If the external proxy's public URL differs from `INVENTREE_SITE_URL` (for example, if `INVENTREE_SITE_URL` is set to an internal address rather than the public domain), explicitly add the public URL to [`INVENTREE_TRUSTED_ORIGINS`](./config.md#server-access) - otherwise, form submissions (including login) will fail CSRF validation.
- The forwarded-header settings `INVENTREE_USE_X_FORWARDED_HOST`, `INVENTREE_USE_X_FORWARDED_PORT`, and `INVENTREE_USE_X_FORWARDED_PROTO` (see [Server Access](./config.md#server-access)) are enabled by default in the provided `.env` file, so that InvenTree correctly reports its own HTTPS URL even though it only ever receives plain HTTP traffic from your external proxy. Ensure your external proxy actually sets the corresponding `X-Forwarded-*` headers when forwarding requests.

### Change the Site Address

The [site URL](./config.md#site-url) must match the address which users enter in their browser to access InvenTree. This is the address of the proxy server, not of the InvenTree web server. To change the address:

=== "Docker"

    Edit the `INVENTREE_SITE_URL` variable in the `.env` file:

    ```
    INVENTREE_SITE_URL="http://inventree.example.com"
    ```

    Then, recreate the containers to apply the change:

    ```
    docker compose up -d
    ```

=== "Package Installer"

    ```
    sudo inventree config:set INVENTREE_SITE_URL=http://inventree.example.com
    sudo systemctl restart inventree
    ```

    !!! info "Configuration File"
        The installer sets this variable automatically, and it takes priority over the `site_url` value in the configuration file.

=== "Bare Metal"

    Edit the `site_url` option in the [configuration file](./config.md#configuration-file-location):

    ```yaml
    site_url: 'http://inventree.example.com'
    ```

    Then, restart InvenTree:

    ```
    sudo systemctl restart inventree
    ```

### Enable HTTPS

By default, InvenTree is served over an unencrypted (HTTP) connection. We recommend that HTTPS is enabled for any production installation, and it should always be enabled if the server can be accessed from the internet.

=== "Docker"

    The provided `Caddyfile` supports [Automatic HTTPS](https://caddyserver.com/docs/automatic-https), which generates and renews certificates automatically. [Change the site address](#change-the-site-address) to a URL which starts with `https://`, and recreate the containers.

    The certificates are stored in the `caddy` directory, within the external volume.

    !!! warning "Standard Ports Required"
        Automatic HTTPS requires that the proxy server can be reached from the internet on the standard ports (80 and 443), to complete a Let's Encrypt ACME challenge. This does not work if InvenTree uses a non-standard port, or is running behind another proxy server. In these cases, handle HTTPS in the external proxy instead - refer to [integrating with an existing proxy](#integrating-with-existing-proxy).

=== "Package Installer"

    You need a certificate for your domain name, e.g. from [Let's Encrypt](https://letsencrypt.org/).

    Edit the nginx configuration to add an HTTPS server. First, create a separate configuration file, based on the existing file:

    ```
    sudo cp /etc/nginx/sites-enabled/inventree.conf /etc/nginx/sites-enabled/inventree-https.conf
    ```

    In the new file, replace the `listen 80;` line with the following lines, using your own domain name and certificate files:

    ```nginx
    listen 443 ssl;
    server_name inventree.example.com;

    ssl_certificate     /path/to/certificate.pem;
    ssl_certificate_key /path/to/private_key.pem;
    ```

    Then, add the following section to the end of the new file, to redirect HTTP requests to HTTPS:

    ```nginx
    server {
        listen 80;
        server_name inventree.example.com;
        return 301 https://$host$request_uri;
    }
    ```

    Check that the configuration is valid, and restart nginx:

    ```
    sudo nginx -t
    sudo systemctl restart nginx
    ```

    Finally, update the InvenTree configuration to match:

    ```
    sudo inventree config:set INVENTREE_SITE_URL=https://inventree.example.com
    sudo inventree config:set INVENTREE_USE_X_FORWARDED_PROTO=True
    sudo systemctl restart inventree
    ```

    !!! warning "Use a Separate File"
        Do not add your changes to the `inventree.conf` file, as it is overwritten each time that InvenTree is updated.

=== "Bare Metal"

    You need a certificate for your domain name, e.g. from [Let's Encrypt](https://letsencrypt.org/).

    Edit the nginx configuration to add an HTTPS server. First, create a separate configuration file, based on the existing file:

    ```
    sudo cp /etc/nginx/sites-enabled/inventree.conf /etc/nginx/sites-enabled/inventree-https.conf
    ```

    In the new file, replace the `listen 80;` line with the following lines, using your own domain name and certificate files:

    ```nginx
    listen 443 ssl;
    server_name inventree.example.com;

    ssl_certificate     /path/to/certificate.pem;
    ssl_certificate_key /path/to/private_key.pem;
    ```

    Then, add the following section to the end of the new file, to redirect HTTP requests to HTTPS:

    ```nginx
    server {
        listen 80;
        server_name inventree.example.com;
        return 301 https://$host$request_uri;
    }
    ```

    Check that the configuration is valid, and restart nginx:

    ```
    sudo nginx -t
    sudo systemctl restart nginx
    ```

    Finally, update the following options in the InvenTree [configuration file](./config.md#configuration-file-location) to match, and then restart InvenTree:

    ```yaml
    site_url: 'https://inventree.example.com'
    use_x_forwarded_proto: true
    ```

    ```
    sudo systemctl restart inventree
    ```

### Change the Port

By default, the proxy server uses the standard ports (80 for HTTP, and 443 for HTTPS). To use a different port, e.g. if another service on the same machine already uses these ports:

=== "Docker"

    Edit the following variables in the `.env` file:

    | Environment Variable | Default |
    | --- | --- |
    | `INVENTREE_HTTP_PORT` | 80 |
    | `INVENTREE_HTTPS_PORT` | 443 |

    These variables are different to `INVENTREE_WEB_PORT`, which is only used internally between the containers.

=== "Package Installer"

    Change the `listen 80;` line in `/etc/nginx/sites-enabled/inventree.conf` to the new port number, and then restart nginx:

    ```
    sudo systemctl restart nginx
    ```

    !!! warning "Updating InvenTree"
        This file is overwritten each time that InvenTree is updated, so the port must be changed again after each update.

=== "Bare Metal"

    Change the `listen 80;` line in `/etc/nginx/sites-enabled/inventree.conf` to the new port number, and then restart nginx:

    ```
    sudo systemctl restart nginx
    ```

Then, [change the site address](#change-the-site-address) to include the new port number, e.g. `http://192.168.1.10:5143`.

### Background Worker

The InvenTree background worker is responsible for handling [asynchronous tasks](../settings/tasks.md) which are not suitable for the main web server process. This includes tasks such as sending emails, generating reports, and other long-running tasks.

InvenTree uses the [django-q2](https://django-q2.readthedocs.io/en/master/) package to manage background tasks.

The background worker process is managed by the `inventree-worker` service in the [docker compose](./docker_install.md) setup. Note that this services runs a duplicate copy of the `inventree-server` container, but with a different entrypoint command which starts the background worker process.

#### Important Information

If the background worker process is not running, InvenTree will not be able to perform background tasks. This can lead to issues such as emails not being sent, or reports not being generated. Additionally, certain data may not be updated correctly if the background worker is not running.

!!! warning "Background Worker"
    The background worker process is a critical part of the InvenTree application stack. It is important that this process is running correctly in order for the InvenTree application to operate correctly.

#### Limitations

If the [cache server](#cache-server) is not running, the background worker will be limited to running a single threaded worker. This is because the background worker uses the cache server to manage task locking, and without a global cache server to communicate between processes, concurrency issues can occur.

Additionally, if you are running SQLite as the database backend, the background worker will be limited to a single thread, due to database locking issues which can occur with SQLite when multiple threads are accessing the database concurrently.

### Cache Server

The InvenTree cache server is used to store temporary data which is shared between the InvenTree web server and the background worker processes. The cache server is also used to store task information, and to manage task locking between the background worker processes.

Using a cache server can significantly improve the performance of the InvenTree application, as it reduces the need to query the database for frequently accessed data.

InvenTree uses the [Redis](https://redis.io/) cache server to manage cache data. When running in docker, we use the official [redis image](https://hub.docker.com/_/redis).

!!! info "Redis on Docker"
    Docker adds an additional network layer - that might lead to lower performance than bare metal.
    To optimize and configure your redis deployment follow the [official docker guide](https://redis.io/docs/latest/operate/oss_and_stack/install/install-stack/docker/).

!!! tip "Enable Cache"
    While a redis container is provided in the default configuration, by default it is not enabled in the InvenTree server. You can enable redis cache support by following the [caching configuration guide](./config.md#caching)

### Configuration

Refer to the [background worker configuration options](./config.md#background-worker-options) for more information on configuring the background worker process.
