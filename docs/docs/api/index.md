---
title: InvenTree API
---

## InvenTree API

InvenTree provides a powerful REST API for interacting with inventory data on the server. Low-level data access and manipulation is available, with integrated user authentication and data validation.

!!! info "Django REST Framework"
    The InvenTree API is based on the powerful and flexible [Django REST Framework](https://www.django-rest-framework.org/).

## Documentation

The API is self-documenting, and the documentation is provided alongside any InvenTree installation instance. If (for example) you have an InvenTree instance running at `http://127.0.0.1:8000` then the API documentation is available at `http://127.0.0.1:8000/api-doc/`

{{ image("api/api_doc.png", "API documentation") }}

### Browseble API

If [debug mode](../start/index.md#debug-mode) is enabled, the API can be browsed directly from the web interface. This provides a simple way to explore the API and test out different endpoints. Simply navigate your web browser to any API endpoint, and the API will be displayed in a human-readable format.

### Schema Description

The API schema is also documented in the [API Schema](./schema.md) page.

### Generating Schema File

If you want to generate the API schema file yourself. For example, to use with an external client, use the `{{ invoke("dev.schema") }}` command. Run with the `--help` option to see available options.

```
{{ invoke("dev.schema --help") }}
```


## Authentication

Users must be authenticated to gain access to the InvenTree API. The API accepts either:

- basic username:password authentication
- [API token](./token.md) authentication
- [OAuth2](./oidc.md) authentication with scoped tokens

Refer to the [authentication overview](../concepts/authentication.md#api-access) for a summary of these methods.

Token authentication is recommended as it provides much faster API access and is persistent when users change authentication methods, multifactor setups or passwords.

!!! warning "Permissions"
    API access is restricted based on the permissions assigned to the user or scope of the application.

### Basic Auth

Users can authenticate against the API using basic authentication - specifically a valid combination of `username` and `password` credentials.

!!! warning "Disabled for new installations"
    Basic authentication is disabled in the default configuration file, so it is not available for new installations unless explicitly enabled. This is controlled by the `basic` key of the [`INVENTREE_AUTH_METHODS` / `auth_methods`](../start/config.md#authentication-methods) setting. A warning ([INVE-W18](../settings/error_codes.md#inve-w18)) is logged and shown to staff users while it is enabled.


Basic authentication attempts might run into rate limits during authentication on busy instances, as this is a likely place of attacks. Prefer Token or OAuth2 authentication instead.

!!! warning "Multi-factor authentication"
    Basic authentication is a single factor, so it is refused for users who have [multi-factor authentication](../settings/MFA.md) configured, and for all users while MFA is enforced. These users must use a token (generated in the user interface) or OAuth2 instead. See [error code INVE-W20](../settings/error_codes.md#inve-w20).

### Tokens

Each user can create API tokens (shown as *Access Tokens* in the user interface), which carry the full permissions of that user. The token is sent in the `Authorization` header of each request:

```
Authorization: Token <TOKEN-VALUE>
```

Refer to the [API tokens](./token.md) documentation for information on creating, using and revoking tokens.

### OAuth2 and OIDC

External applications can access the API on behalf of a user with [OAuth2](https://oauth.net/2/) and OpenID Connect (OIDC). Access is limited to the scopes which the user approves for the application.

Refer to the [OAuth2 and OIDC](./oidc.md) documentation for information on registering applications, requesting tokens, and the available scopes.

## Authorization

### User Roles

Users can only perform REST API actions which align with their assigned [role permissions](../concepts/permissions.md#roles).
Once a user has *authenticated* via the API, a list of the available roles can be retrieved from:

`/api/user/me/roles/`

For example, when accessing the API from a *superuser* account:

{{ image("api/api_roles.png", "API superuser roles") }}

Or, when accessing the API from an account which has read-only permissions:

{{ image("api/api_roles_2.png", "API user roles") }}

The response also includes a `permissions` object, which lists the permitted actions for each database model. Internal models are identified by name, and models provided by [plugins](../plugins/mixins/app.md) are identified as `app_label.model`:

```json
{
    "permissions": {
        "partcategory": ["view", "change"],
        "my_plugin.mymodel": ["view"]
    }
}
```

### Permission Denied

If an API action outside of the user's role(s) is attempted, the server will respond with a 403 permission error message.

### Conflict

If an API request attempts to modify an object which is currently locked by another process (e.g. a background task), the server may respond with a `409 Conflict` error. No changes are made, and the request can safely be retried once the other process has finished. Refer to the [database concurrency](../concepts/concurrency.md) documentation for more information.
