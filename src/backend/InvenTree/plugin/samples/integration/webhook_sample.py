"""Sample plugin which receives webhooks from external services."""

import json

from django.http import JsonResponse

import structlog

from plugin import InvenTreePlugin
from plugin.mixins import WebhookMixin
from plugin.webhooks import (
    HmacSignature,
    NoVerification,
    StandardWebhooks,
    StaticToken,
    Webhook,
    WebhookIgnored,
)

logger = structlog.get_logger('inventree')


class WebhookSamplePlugin(WebhookMixin, InvenTreePlugin):
    """A sample plugin which declares one webhook for each built-in verifier.

    Each message is recorded in self.processed. A JSON body with
    {"action": "fail"} raises an error, and {"action": "ignore"} ignores the message.
    """

    NAME = 'WebhookSamplePlugin'
    SLUG = 'webhook-sample'
    TITLE = 'Webhook Sample Plugin'
    DESCRIPTION = 'A sample plugin which receives webhooks'
    VERSION = '0.1.0'

    WEBHOOKS = {
        # GitHub style: hex HMAC with a 'sha256=' prefix
        'github': Webhook(
            title='GitHub style',
            verify=HmacSignature(
                header='X-Hub-Signature-256', encoding='hex', prefix='sha256='
            ),
            delivery_id_header='X-GitHub-Delivery',
        ),
        # Shopify / WooCommerce style: base64 HMAC, secret issued by the sender
        'shop': Webhook(
            title='Shop style',
            verify=HmacSignature(header='X-Shop-Hmac-Sha256'),
            secret='external',
            delivery_id_header='X-Shop-Webhook-Id',
            content_types=['application/json', 'application/x-www-form-urlencoded'],
            max_attempts=2,
        ),
        # Standard Webhooks
        'standard': Webhook(title='Standard Webhooks', verify=StandardWebhooks()),
        # Static bearer token
        'token': Webhook(title='Static token', verify=StaticToken(scheme='Bearer ')),
        # No verification, with a GET handshake
        'handshake': Webhook(
            title='Handshake',
            verify=NoVerification(),
            methods=['GET', 'POST'],
            max_body_size=1024,
        ),
        # Processing requires a run-as user
        'needs-user': Webhook(
            title='Requires a user',
            verify=StaticToken(header='X-Token'),
            run_as_user='required',
        ),
    }

    def __init__(self):
        """Initialize the plugin."""
        super().__init__()
        self.processed = []

    def respond_webhook(self, key, request):
        """Answer handshakes and pings, before verification."""
        if key == 'handshake':
            # GET handshake: echo the challenge
            if request.method == 'GET':
                logger.info(
                    "WebhookSamplePlugin: answering GET handshake for '%s'", key
                )
                challenge = request.GET.get('challenge', '')
                return JsonResponse({'challenge': challenge})

            # POST handshake: echo the challenge of a 'url_verification' message
            try:
                data = json.loads(request.body)
            except ValueError:
                return None

            if isinstance(data, dict) and data.get('type') == 'url_verification':
                logger.info(
                    "WebhookSamplePlugin: answering url_verification for '%s'", key
                )
                return JsonResponse({'challenge': data.get('challenge', '')})

        if key == 'shop' and request.body.startswith(b'webhook_id='):
            # Form-encoded ping sent when the webhook is saved in the shop
            logger.info("WebhookSamplePlugin: answering ping for '%s'", key)
            return JsonResponse({'detail': 'pong'})

        return None

    def process_webhook(self, key, message):
        """Record the message, or fail / ignore it on request."""
        data = message.json()

        action = data.get('action') if isinstance(data, dict) else None

        # Log identifiers only - message bodies may contain sensitive data
        logger.info(
            "WebhookSamplePlugin: processing message '%s' for '%s' (action=%s, user=%s)",
            message.pk,
            key,
            action,
            message.user.username if message.user else None,
        )

        if action == 'fail':
            raise ValueError('Processing failed on request')

        if action == 'ignore':
            logger.info("WebhookSamplePlugin: ignoring message '%s'", message.pk)
            raise WebhookIgnored()

        self.processed.append({
            'key': key,
            'message': str(message.pk),
            'user': message.user.username if message.user else None,
            'data': data,
        })

        logger.info('WebhookSamplePlugin: processed message <%s> (%s)', message.pk, key)
