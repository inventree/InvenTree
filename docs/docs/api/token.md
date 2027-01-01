---
title: API Tokens
---

## API Tokens

An API token allows a script, integration or app to access the [InvenTree API](./index.md) on behalf of a user, without using their password. Tokens are shown as *Access Tokens* in the user interface.

Each token belongs to a single user, and can be used for multiple sessions until it expires or is revoked. A user can have any number of tokens, so it is recommended to create a separate token for each script or integration.

!!! warning "Treat tokens like passwords"
    An API token carries the full [permissions](../concepts/permissions.md) of the user it belongs to. Store tokens securely, and revoke any token which is no longer needed or may have been exposed.

!!! info "Limited access"
    API tokens cannot be limited to specific actions. To restrict what an integration can do, create a dedicated user with only the required permissions, or use [OAuth2](./oidc.md) instead.

## Create a Token

!!! warning "Tokens are only shown once"
    The token value is only available when the token is created. Copy it and store it securely, as it cannot be retrieved later.

### User Interface

1. Open the [Security settings](../settings/user.md#security-settings) for your user account
2. Expand the *Access Tokens* section
3. Click the *Generate Token* button
4. Enter a name which identifies where the token will be used
5. Copy the token

Users with [multi-factor authentication](../settings/MFA.md) (MFA) configured may be asked to confirm their identity first.

### Via the API

A token can also be requested with a `GET` request to `/api/user/me/token/`, using [basic authentication](./index.md#basic-auth). This is only possible if basic authentication is enabled on the server, and is refused for users with MFA configured or while MFA is enforced.

Use the `name` parameter to identify the token:

```bash
curl -u <USERNAME> "https://inventree.example.com/api/user/me/token/?name=my-script"
```

If the supplied credentials are valid, the server responds with the new token:

```json
{
    "token": "<TOKEN-VALUE>",
    "name": "my-script",
    "expiry": "2027-12-31"
}
```

!!! info "Requesting a token with the same name"
    If the user already has an active token with the same name, that token is revoked and replaced by the new one. This applies to tokens created from the user interface, too.

## Use a Token

Send the token in the `Authorization` header of each request, in the format `Token <TOKEN-VALUE>` (without the `<` and `>` characters).

**Example: curl**

```bash
curl https://inventree.example.com/api/part/?limit=10 \
    -H "Authorization: Token <TOKEN-VALUE>"
```

**Example: Python (Requests)**

```python
import requests

token = 'MY-TOKEN-VALUE-HERE'

response = requests.get(
    'https://inventree.example.com/api/part/',
    params={'limit': 10},
    headers={'Authorization': f'Token {token}'},
)
```

**Example: JavaScript**

```javascript
const token = 'MY-TOKEN-VALUE-HERE';

const response = await fetch('https://inventree.example.com/api/part/?limit=10', {
  headers: { Authorization: `Token ${token}` }
});
```

The [Python API bindings](./python/index.md) also support token authentication.

## Token Expiry

By default, tokens expire 365 days after they are created. An expired token is refused, and must be replaced with a new one.

An earlier expiry date can be set by creating the token with a `POST` request to `/api/user/tokens/`, with the `name` and `expiry` fields.

## Revoke a Token

A revoked token is refused immediately, and cannot be restored.

- **Your own tokens:** select the *Revoke* action for the token in the *Access Tokens* section of your [Security settings](../settings/user.md#security-settings)
- **Tokens of other users:** superusers can view and revoke the tokens of all users in the [Admin Center](../settings/admin.md#admin-center)

Tokens can also be managed in the [Database Admin interface](../settings/db_admin.md).

## Multi-Factor Authentication

A token is a bearer credential - requests made with a valid token are not challenged for a second factor. However, [MFA](../settings/MFA.md) does affect tokens in the following ways:

- Users with MFA configured can only create a token shortly after logging in. Otherwise, the server responds with `HTTP 401` and the id `reauthentication_required`. This also means that an existing token cannot be used to create a new one
- While [MFA is enforced](../settings/MFA.md#configuration), tokens which belong to users without MFA are refused. They work again once the user sets up MFA

## Token Storage

Starting with InvenTree 1.6.0, tokens are generated in the *v2* format. The secret value of a v2 token is not stored by InvenTree. Only a one-way HMAC hash is saved, which is calculated with a cryptographic pepper based on the [SECRET_KEY](../start/config.md#secret-key-material). This protects the tokens if the database is exposed.

!!! warning "Keep the SECRET_KEY"
    Changing the [SECRET_KEY](../start/config.md#secret-key-material) invalidates all existing v2 tokens, and each one must be created again. This applies when rotating the key, and also when restoring a database to a new server without restoring the original key.
