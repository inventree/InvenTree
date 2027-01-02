---
title: Authentication
---

## Authentication

Authentication confirms *who* is accessing InvenTree. What that user may then view or change is controlled separately by their [permissions](./permissions.md), regardless of how they logged in.

There are two groups of authentication methods:

- [**Web login**](#web-login) - for people who use InvenTree in a web browser
- [**API access**](#api-access) - for scripts, integrations and apps which connect to the [InvenTree API](../api/index.md)

## Web Login

Users can access the InvenTree web interface using one of the following authentication methods:

### Username and Password

The default method. Administrators can [create user accounts](./permissions.md#managing-users-and-groups), and can choose to allow users to register themselves or reset a forgotten password in the [global settings](../settings/global.md#authentication).

### Single Sign-On

Users log in with an account from an external provider, such as Google, GitHub, Microsoft or Keycloak. Groups from the provider can also be synchronized with InvenTree groups.

Read more: [Single Sign-On](../settings/SSO.md)

### LDAP

Users enter their directory username and password on the InvenTree login page, and InvenTree checks them against an LDAP server.

Read more: [LDAP](../start/advanced.md#ldap)

### Magic Link

Users request a login link, which is sent to their email address. This is less secure than the other methods, as anyone with access to the email can log in.

Read more: [Magic links](../start/config.md#magic-links)

### Multi-Factor Authentication

Multi-factor authentication (MFA) is not a login method by itself. It adds a second step after the password or SSO login, using an authenticator app, a security key or passkey, or a recovery code. Each user can set up MFA for their own account, and administrators can make it mandatory for all users.

Read more: [Multi-Factor Authentication](../settings/MFA.md)

## API Access

External client applications interact with InvenTree through the [API](../api/index.md). The following authentication methods are available for API access:

### API Tokens

A user creates a token in their [Security settings](../settings/user.md#security-settings), and adds it to the script or integration. This is the recommended method for most API clients.

Read more: [API tokens](../api/token.md)

### OAuth2 and OIDC

An administrator registers an application once. Each user can then authorize the application to access InvenTree on their behalf, without sharing their password. Access is limited to the scopes which the user approves.

Read more: [OAuth2 and OIDC](../api/oidc.md)

### Basic Authentication

The username and password are sent with every request. This is not recommended, and is disabled for new installations.

Read more: [Basic auth](../api/index.md#basic-auth)

## User Provisioning

SCIM allows an external identity provider, such as Microsoft Entra ID or Okta, to create, update and deactivate InvenTree users and groups automatically. It uses its own secret, which cannot be used to log in or to access the API.

Read more: [SCIM Provisioning](../settings/SCIM.md)

## Recommendations

- Enable [MFA](../settings/MFA.md) for all users, especially if the server can be reached from the internet
- Use a separate API token for each script or integration, so that each one can be revoked individually
- For integrations, create a dedicated user with only the [permissions](./permissions.md) which are required
- Leave basic authentication and magic links disabled, unless they are required
