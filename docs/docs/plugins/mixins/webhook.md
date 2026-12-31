---
title: Webhook Mixin
---

## WebhookMixin

The `WebhookMixin` class lets a plugin receive webhooks: HTTP requests sent to InvenTree by an external service (a web shop, a code host, a payment provider) when something happens there.

The plugin declares its webhooks, and InvenTree handles the following:

- Creates an endpoint with a random, unguessable URL for each declared webhook
- Generates and stores the signing secret (or stores one issued by the sender)
- Checks the method, size and content type of each request, and verifies its signature
- Stores each verified message, removes duplicate deliveries, and acknowledges the message immediately
- Calls the plugin in the background worker, retries failed messages, and deletes old messages

The plugin itself only has to process verified messages.

!!! tip "Enable Webhook Integration"
    The *Enable webhook integration* setting (`ENABLE_PLUGINS_WEBHOOK`) must be enabled before plugins can receive webhooks. While it is disabled, no endpoints are created, every webhook URL returns `404`, and messages which were already stored are not processed or retried. They are processed once the setting is enabled again.

### Declaring Webhooks

Webhooks are declared in the `WEBHOOKS` dict of the plugin class. Each key identifies one webhook (and one endpoint), and is passed to the plugin when a message for that webhook is processed:

```python
from plugin import InvenTreePlugin
from plugin.mixins import WebhookMixin
from plugin.webhooks import HmacSignature, Webhook, WebhookIgnored


class ShopPlugin(WebhookMixin, InvenTreePlugin):

    NAME = 'ShopPlugin'
    SLUG = 'shop'

    WEBHOOKS = {
        'order-created': Webhook(
            title='Order created',
            verify=HmacSignature(header='X-Shop-Hmac-Sha256'),
            secret='external',
            delivery_id_header='X-Shop-Webhook-Id',
        ),
    }

    def process_webhook(self, key, message):
        order = message.json()

        if order.get('test'):
            raise WebhookIgnored()

        ...  # Create a sales order
```

To declare webhooks dynamically (for example, depending on plugin settings), override `get_webhooks()` and return the dict.

When the plugin is activated, InvenTree creates one endpoint for each declared webhook. An endpoint is kept when the plugin is deactivated or the webhook is removed from `WEBHOOKS`, so that its URL and secret stay the same if the webhook comes back. While the plugin is inactive, or the webhook is no longer declared, the endpoint URL returns `404`.

### Webhook Options

| Option | Default | Description |
| --- | --- | --- |
| `verify` | *required* | Verifier used to check that a message is authentic (see below). `NoVerification()` must be passed explicitly. |
| `title` | *required* | Name shown in the user interface, and the initial name of the endpoint. Must not be blank. |
| `secret` | `'generate'` | `'generate'`: InvenTree creates a random secret, which the administrator copies into the sender. `'external'`: the sender issues the secret, which the administrator (or the plugin) stores on the endpoint. |
| `delivery_id_header` | `None` | Header which carries a unique ID for each delivery. Messages with an ID which was already received are acknowledged, but not stored again. Verifiers such as `StandardWebhooks` provide their own. |
| `methods` | `['POST']` | Accepted HTTP methods (`GET`, `POST`, `PUT`, `PATCH`). `GET` requests are only passed to `respond_webhook()`, and never stored. |
| `content_types` | `['application/json']` | Accepted content types of the request body |
| `max_body_size` | `None` | Maximum body size in bytes. Defaults to the `WEBHOOK_MAX_BODY_SIZE` setting. Django's `DATA_UPLOAD_MAX_MEMORY_SIZE` (2.5 MiB) also applies, so larger bodies are always rejected. |
| `max_attempts` | `5` | Number of processing attempts before a message stays failed |
| `run_as_user` | `'optional'` | `'optional'`, `'required'` (messages are not processed until a user is set on the endpoint) or `'none'` (no user can be set). See [Run-As User](#run-as-user). |

### Verifiers

A verifier checks that a message was sent by the expected service, using the secrets stored on the endpoint. All comparisons are made in constant time.

| Verifier | Use for | Example |
| --- | --- | --- |
| `HmacSignature(header, algorithm='sha256', encoding='base64', prefix='')` | An HMAC of the raw body in a single header (e.g. Shopify, WooCommerce, GitHub). `algorithm` is `sha1`, `sha256` or `sha512`; `encoding` is `base64` or `hex`. | `HmacSignature(header='X-Hub-Signature-256', encoding='hex', prefix='sha256=')` |
| `StandardWebhooks(tolerance=300)` | Services which follow the [Standard Webhooks](https://www.standardwebhooks.com/) specification. Messages with a timestamp more than `tolerance` seconds in the past (or future) are rejected. | `StandardWebhooks()` |
| `StaticToken(header='Authorization', scheme='')` | Services which send a fixed shared token | `StaticToken(scheme='Bearer ')` |
| `NoVerification()` | Services which cannot sign their messages | `NoVerification()` |

!!! warning "Unverified webhooks"
    With `NoVerification()`, anyone who knows the endpoint URL can submit messages. Such endpoints are flagged in the user interface. Treat the content of these messages as untrusted, and prefer a signed webhook wherever the sender supports one.

Headers which carry signatures or tokens (and the `Authorization`, `Cookie` and `Proxy-Authorization` headers) are masked when a message is stored.

#### Custom Verifiers

A custom verifier can be written by subclassing `plugin.webhooks.WebhookVerifier`. A verifier must only check the request; it must not parse, store or act on its content.

| Member | Default | Description |
| --- | --- | --- |
| `verify(request, secrets)` | *required* | Return `True` if the request is authentic. `secrets` is the list of secrets stored on the endpoint (any one may match). Use `request.body` for the raw body, and compare in constant time (e.g. `hmac.compare_digest`). |
| `requires_secret` | `True` | If `True`, requests are rejected with `401` while no secret is stored on the endpoint, and a secret is generated for `secret='generate'` |
| `masked_headers` | `()` | Headers which carry the signature or token. **Set this for every header your verifier reads a secret from**: otherwise, the header is stored in clear text with the message. |
| `delivery_id_header` | `None` | Header which carries a unique delivery ID, used if the webhook does not set its own `delivery_id_header` |
| `generate_secret()` | 32 random bytes, URL-safe base64 | Return a new secret for `secret='generate'` and for *Rotate Secret*. Override it if the sender expects a particular secret format. |

```python
import hmac

from plugin.webhooks import WebhookVerifier


class HeaderPassword(WebhookVerifier):
    """Verify a password sent in the X-Password header."""

    masked_headers = ('X-Password',)

    def verify(self, request, secrets):
        provided = request.headers.get('X-Password', '')

        return bool(provided) and any(
            hmac.compare_digest(secret.encode(), provided.encode())
            for secret in secrets
        )
```

### Receiving Messages

Messages are received at `/api/webhook/<endpoint_id>/`. Each request is checked in this order:

| Check | Response |
| --- | --- |
| Webhooks disabled, unknown endpoint, endpoint inactive, plugin inactive, or webhook not declared | `404` |
| Throttle rate exceeded (only if `WEBHOOK_THROTTLE_RATE` is set) | `429` |
| Method not declared | `405`, with an `Allow` header |
| Body larger than the limit | `413` |
| Content type not declared | `415` |
| `respond_webhook()` returns a response | That response (the message is not stored) |
| `respond_webhook()` raises an exception | `500` (the error is logged) |
| `GET` request not answered by `respond_webhook()` | `405` |
| The webhook needs a secret, but none is stored on the endpoint | `401`, *No secret is configured for this webhook* |
| Verification failed | `401`, *Invalid signature* |
| Delivery ID already received | `200` (not stored again) |
| Accepted | `200`, the message is stored and queued for processing |

Senders get a fast `200` response, so they do not time out or retry a delivery while the plugin is still working on it.

#### Handshakes and Pings

Some services check a new webhook URL before they send messages to it: for example, by sending a `GET` request with a challenge to echo, or a test "ping". Override `respond_webhook()` to answer these requests:

```python
def respond_webhook(self, key, request):
    if request.method == 'GET':
        return JsonResponse({'challenge': request.GET.get('challenge', '')})

    return None  # Continue with verification
```

!!! danger "Untrusted input"
    `respond_webhook()` runs **before** the signature is verified, on untrusted input. Use it only to answer handshakes and pings; never read or change data in it.

### Processing Messages

!!! info "Background worker required"
    Messages are always processed by the [background worker](../../start/processes.md#background-worker), never while the sender waits for a response. If the worker is not running, messages are stored and acknowledged, and are processed once the worker starts.

`process_webhook(key, message)` is called in the background worker for each stored message:

- Return normally: the message is marked as **done**
- Raise `WebhookIgnored`: the message is marked as **ignored** (use this for messages the plugin is not interested in)
- Raise any other exception: the message is marked as **failed**, the error is recorded, and the message is retried after about 1, 5, 30 and then 120 minutes, until `max_attempts` is reached

Retries are queued by a scheduled task which runs every 5 minutes, so the delays are approximate.

A message moves through these states:

| Status | Meaning |
| --- | --- |
| **Received** | Stored, and waiting to be processed |
| **Processing** | A worker is processing the message |
| **Done** | Processed successfully |
| **Ignored** | The plugin raised `WebhookIgnored` |
| **Failed** | Processing raised an error. The message is retried until `max_attempts` is reached. |

A received message is not processed while webhooks are disabled, the plugin is inactive, the endpoint is inactive, or the webhook requires a [run-as user](#run-as-user) which is not set. It is queued again automatically (within a few minutes) once it can be processed. If a worker stops while processing a message, the attempt is marked as failed after 30 minutes, and retried.

Any message can be replayed at any time from the user interface or the API, whatever its status and number of attempts. A processing step may therefore run more than once for the same message: make processing idempotent where it matters (for example, check whether a sales order for an external order ID already exists before creating one).

The `message` object provides:

| Attribute | Description |
| --- | --- |
| `message.json()` | The body, parsed as JSON (raises `ValueError` if the body is not valid JSON) |
| `message.text` | The body as text (use this for form-encoded or other non-JSON bodies) |
| `message.raw_body` | The raw body (use `bytes(message.raw_body)`, as some databases return a `memoryview`) |
| `message.headers` | The request headers (secrets masked) |
| `message.method` | The HTTP method of the request (e.g. `POST`) |
| `message.content_type` | The content type of the request body |
| `message.delivery_id` | The delivery ID, if the sender provides one |
| `message.message_id` | Unique ID of the stored message (a UUID) |
| `message.received_at` | When the message was received |
| `message.attempts` | Number of processing attempts, including the current one |
| `message.user` | The run-as user of the endpoint, or `None` |
| `message.endpoint` | The endpoint which received the message |

Treat the `message` object as read-only: do not change or save it. InvenTree records its status, error and processing time once `process_webhook()` returns.

### Secrets

Secrets are stored on the endpoint, so the plugin does not have to manage them:

- With `secret='generate'`, a random secret is created with the endpoint. An administrator copies it (together with the URL) into the sending service. If an existing endpoint has no secret (for example, because the webhook was changed from `NoVerification()` or `secret='external'`), one is created when the plugin is next activated.
- With `secret='external'`, the sending service issues the secret, which an administrator enters in the user interface. A plugin can also store it with `self.set_webhook_secret(key, secret)`, for example after registering the webhook through the service's API.

Secrets can be rotated without downtime: *Rotate Secret* adds a new secret, and the endpoint accepts both the old and the new secret until the old one is removed. Once the sender uses the new secret, remove the old one: *Reveal Secret* lists all secrets of the endpoint, each with a remove button (or use `POST /api/webhooks/endpoints/<id>/remove-secret/` with the old `secret`). The last secret of an endpoint cannot be removed.

!!! warning "Changing the verifier"
    Secrets are kept when the verifier of a webhook changes. If the new verifier expects a different secret format (for example, `StandardWebhooks` secrets start with `whsec_`), rotate the secret and remove the old one.

Secrets can only be managed by staff users with the *admin* role (see [Managing Webhooks](#managing-webhooks)). Secrets are only returned by the reveal and rotate actions: they are never included in the endpoint list or detail, or the admin interface, and endpoints are excluded from data exports unless tokens are exported too.

Useful plugin helpers:

| Method | Description |
| --- | --- |
| `self.get_webhooks()` | All declared webhooks, as a dict of key and `Webhook` |
| `self.get_webhook(key)` | The declaration of a single webhook |
| `self.get_webhook_url(key)` | Absolute URL of a webhook, built from the configured [site URL](../../start/config.md#site-url) (never from a request's host header) |
| `self.get_webhook_endpoint(key)` | The endpoint of a webhook |
| `self.set_webhook_secret(key, secret)` | Store a secret issued by the sender |
| `self.rotate_webhook_secret(key)` | Add a new generated secret, and return it |

### Run-As User

Messages are processed without a user by default. An administrator (see [Managing Webhooks](#managing-webhooks)) can set a *run-as user* on an endpoint. The user is:

- Available to the plugin as `message.user`
- Recorded as the actor in the [audit log](../../concepts/audit.md) for every change the plugin makes while processing the message

The run-as user is used for attribution only: InvenTree does not check the user's permissions while a message is processed. Only a superuser can select a superuser. The user must be active: if the run-as user is deactivated later, processing fails until another user is set.

With `run_as_user='required'`, messages are stored but not processed until a user is set (they are then processed automatically). With `run_as_user='none'`, no user can be set.

### Managing Webhooks

Endpoints and messages are managed in the *Webhooks* panel of the [Admin Center](../../settings/admin.md#admin-center), and in the *Webhooks* section of the detail view of each active plugin. Staff users with the *admin* role can:

- Copy the URL of each endpoint, and reveal, rotate, set or remove its secrets
- Rename, deactivate or reactivate an endpoint, and set its run-as user
- Inspect received messages, with their headers, body, status and errors
- Replay or delete messages

The same functions are available through the API at `/api/webhooks/endpoints/` and `/api/webhooks/messages/`, which are only accessible by a staff user with the *admin* role. An [OAuth2 token](../../api/index.md#scopes) also needs the `a:staff` scope, `g:read` or `g:write`, and the `r:<action>:admin` scope for the request (POST actions such as revealing a secret or replaying a message need `r:change:admin`).

### Settings

The following [global settings](../../settings/global.md#webhook-settings) control webhooks:

| Setting | Default | Description |
| --- | --- | --- |
| `ENABLE_PLUGINS_WEBHOOK` | `False` | Enable plugins to receive webhooks |
| `WEBHOOK_RETENTION_DAYS` | `10` | Messages are deleted this number of days after they were received, whatever their status (`0` keeps them forever) |
| `WEBHOOK_MAX_BODY_SIZE` | `1024` KiB | Default maximum body size of a message |
| `WEBHOOK_THROTTLE_RATE` | *(blank)* | Maximum rate of requests to each endpoint, as `<number>/<period>` with a period of `sec`, `min`, `hour` or `day` (e.g. `60/min`). Blank disables throttling. |

### Webhooks or URLs?

The `WebhookMixin` handles the common case: a service which sends signed messages to a fixed URL. For calls which do not fit this model (for example, a service which expects a synchronous response containing InvenTree data, or uses its own authentication scheme), a plugin can provide its own view with the [UrlsMixin](./urls.md). The plugin is then responsible for authentication, verification and storage itself.

### Migrating from Legacy Webhooks

Earlier versions of InvenTree provided webhook endpoints which were created in the Django admin interface, and processed by a subclass of the `common.models.WebhookEndpoint` model. This implementation has been removed, and is replaced by the `WebhookMixin`.

!!! warning "Legacy webhooks are deleted"
    When upgrading, the database migration `common.0057_delete_legacy_webhooks` deletes all existing webhook endpoints and messages, and reports how many were deleted. Their URLs stop working: any service which sends messages to a `/api/webhook/<endpoint_id>/` URL must be configured again, with the URL and secret of the new endpoint.

#### Administrators

1. Before upgrading, note which external services send messages to InvenTree, and which plugins processed them.
2. After upgrading, enable the *Enable webhook integration* setting, and install a version of each plugin which uses the `WebhookMixin`.
3. In the *Webhooks* panel of the Admin Center, copy the URL (and, for generated secrets, the secret) of each endpoint into the sending service.

#### Plugin Developers

A plugin which subclassed `WebhookEndpoint` (usually together with the `AppMixin` and its own migrations) must be rewritten to use the `WebhookMixin`. Remove the subclass model, and add a migration to the plugin which deletes it.

| Legacy implementation | WebhookMixin |
| --- | --- |
| Subclass of `common.models.WebhookEndpoint` | An entry in the `WEBHOOKS` dict of the plugin |
| Endpoint created by the plugin, or in the Django admin interface | Endpoint created automatically when the plugin is activated |
| `token`, `TOKEN_NAME` and `validate_token()` | `verify=StaticToken(header=...)`, or a [custom verifier](#custom-verifiers) |
| `secret`, with a base64 HMAC-SHA256 in the `Token` header | `verify=HmacSignature(header=...)`, with the sender's own header and encoding |
| `VERIFICATION_METHOD = VerificationMethod.NONE` | `verify=NoVerification()` |
| `process_payload(message, payload, headers)`, called while the sender waits | `process_webhook(key, message)`, called in the background worker |
| `process_payload()` returns `True` | `process_webhook()` returns normally: the message is marked as **done** |
| `process_payload()` returns `False` (the message is deleted) | Raise `WebhookIgnored()`: the message is kept, and marked as **ignored** |
| `process_payload()` raises an exception (the sender gets a `500`) | Raise an exception: the message is marked as **failed**, and retried |
| `get_return()`, called after processing | `respond_webhook(key, request)`, called before verification, for handshakes and pings only |
| `message.body` and `message.header` | `message.json()` (or `message.text`) and `message.headers` |
| `WebhookEndpoint.user` (not used) | The [run-as user](#run-as-user) of the endpoint |

!!! info "Method names"
    The legacy model also had a `process_webhook()` method, which ran before verification and took no arguments. In the `WebhookMixin`, `process_webhook(key, message)` is the method which processes a verified message.

### Sample Plugin

A sample plugin which declares one webhook for each verifier:

::: plugin.samples.integration.webhook_sample.WebhookSamplePlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
