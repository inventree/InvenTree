---
title: OAuth2 and OIDC
---

## OAuth2 and OIDC

InvenTree has built-in support for [OAuth2](https://oauth.net/2/) and OpenID Connect (OIDC). External applications can use it to access the [InvenTree API](./index.md) on behalf of a user, without handling the user's password.

An InvenTree instance can also act as a *very limited* identity provider: an external application can confirm which InvenTree user has logged in, but the only user detail included in the OIDC claims is the user ID (the `sub` claim). Further user details are only available via the API, if the application has been granted the required [scopes](#scopes).

!!! info "Logging in to InvenTree with an external provider"
    This page covers InvenTree as the *provider*. To let users log in to InvenTree with an account from another service, refer to the [single sign-on](../settings/SSO.md) documentation.

### Applications and Tokens

An *application* represents an external client, and is registered once by an administrator. An *access token* is issued to an application each time a user authorizes it, and is limited to the [scopes](#scopes) which the user approved.

Access tokens issued via OAuth2 are different to the [API tokens](./token.md) which users create for themselves. API tokens are not limited by scopes, and carry the full permissions of the user.

## Managing Applications

Applications are managed in the [Admin Center](../settings/admin.md#admin-center). This requires a user account with the *staff* flag, and the matching [permissions](../concepts/permissions.md) for the *Admin* role.

### Register an Application

1. Open the *Admin Center* from the user menu
2. Select the *Identity Federation* panel
3. Expand the *oAuth2 Provider* section
4. Click the *Add OAuth Application* button
5. Fill in the application details, and submit the form
6. Copy the client ID and client secret

!!! warning "The client secret is only shown once"
    Store the client secret securely when it is displayed. If it is lost, use the *Regenerate Secret* action to issue a new one.

It is recommended to:

- Read the specifications (RFC 6749 / 6750) and best practices (RFC 9700) before choosing a client type
- Keep the scopes requested by the application as narrow as possible
- Configure redirect URIs as exactly as possible

### Default Application

Each InvenTree instance ships with a default application, intended for use with the [Python API](./python/index.md) and for quick tests. It is a public client which uses the authorization code grant, and does not ask the user for approval. It cannot be modified or deleted.

The client ID is `zDFnsiRheJIOKNx6aCQ0quBxECg1QBHtVFDPloJ6`.

## Scopes

Scopes limit what an application can do with a token. Role scopes are closely related to the [user roles](../concepts/permissions.md#roles).

!!! warning "Scopes restrict - they do not grant"
    A request with an OAuth2 token must satisfy both the scopes of the token *and* the permissions of the user who authorized the application. A token can never do more than the user is allowed to do.

Scope names consist of a type, a kind and (for role scopes) a role, separated by colons:

| Scope | Description |
| --- | --- |
| `openid` | Required for OIDC |
| `g:read` | Read access to endpoints which are not associated with a specific role |
| `g:write` | Write access to endpoints which are not associated with a specific role |
| `r:<action>:<role>` | Perform an action (`view`, `add`, `change` or `delete`) for a specific role |
| `a:staff` | Administrative actions which require a staff user |
| `a:superuser` | Administrative actions which require a superuser |

Examples:
```bash
a:superuser
g:read
g:write
r:change:part
r:delete:stock
```

Some endpoints are associated with multiple roles, and require a scope for each of them. For example, reading the list of parts requires both `r:view:part` and `r:view:build`.

!!! info "Finding the required scopes"
    The [interactive API documentation](./index.md#documentation) and the [API schema](./schema.md) list the required scopes for each endpoint.

!!! warning "Administrative scopes"
    Only approve the `a:staff` and `a:superuser` scopes for applications which you trust completely. If an administrator approves these scopes, the application can manage users and system settings on their behalf.

## Limitations

- OAuth2 tokens are only accepted by the API and for [media files](#media-files). They cannot be used to log in to the web interface.
- OAuth2 tokens cannot be used to create or manage [API tokens](./token.md).

### Media Files

Media files (such as images and attachments) are served by the proxy server, which checks each request against the `/auth/` endpoint. An OAuth2 access token which holds the `g:read` scope is accepted for this check, so a client can fetch media files with the same `Authorization: Bearer <token>` header it uses for the API.
