"""Plugin mixin for receiving webhooks from external services."""

from typing import TYPE_CHECKING, Optional

from django.conf import settings
from django.db.utils import IntegrityError, OperationalError, ProgrammingError
from django.http import HttpRequest, HttpResponse

import structlog

from common.settings import get_global_setting
from InvenTree.exceptions import log_error
from plugin import MixinImplementationError, MixinNotImplementedError, PluginMixinEnum
from plugin.base.webhook.webhook import Webhook

if TYPE_CHECKING:  # pragma: no cover
    from common.models import WebhookEndpoint, WebhookMessage

logger = structlog.get_logger('inventree')


def webhooks_enabled() -> bool:
    """Return True if plugins may receive webhooks (ENABLE_PLUGINS_WEBHOOK)."""
    return bool(get_global_setting('ENABLE_PLUGINS_WEBHOOK', False, create=False))


class WebhookMixin:
    """Mixin that lets a plugin receive webhooks from external services.

    Implementing classes declare their webhooks in a WEBHOOKS dict, and implement process_webhook():

    WEBHOOKS = {
        'orders': Webhook(
            title='Shop orders',
            verify=HmacSignature(header='X-Shop-Signature'),
            delivery_id_header='X-Shop-Delivery-ID',
        ),
    }

    def process_webhook(self, key, message):
        order = message.json()
        ...

    For each declared webhook, InvenTree creates an endpoint with a random URL
    (/api/webhook/<endpoint_id>/) and, for secret='generate', a random secret.
    Incoming messages are verified, stored and acknowledged immediately;
    process_webhook() is then called in the background worker.
    """

    # Override in the implementing class
    WEBHOOKS: dict[str, Webhook] = {}

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'Webhook'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.WEBHOOK, 'has_webhooks', __class__)

    @classmethod
    def _activate_mixin(cls, registry, plugins, *args, **kwargs):
        """Create or update the endpoints declared by active plugins."""
        if not (settings.PLUGIN_TESTING or webhooks_enabled()):
            return

        for slug, plugin in plugins:
            # A single broken plugin must not prevent activation of the others
            try:
                # Check the mixin first: is_active() queries the database
                if (
                    plugin
                    and plugin.mixin_enabled(PluginMixinEnum.WEBHOOK)
                    and plugin.is_active()
                ):
                    plugin.sync_webhook_endpoints()
            except (OperationalError, ProgrammingError):
                # Database might not yet be ready
                logger.warning('activate_webhooks failed, database not ready')
                return
            except Exception:
                log_error('activate_webhooks', plugin=slug)

    @property
    def has_webhooks(self) -> bool:
        """Does this plugin declare any webhooks?"""
        return bool(self.get_webhooks())

    def get_webhooks(self) -> dict[str, Webhook]:
        """Return the webhooks declared by this plugin.

        Override to declare webhooks dynamically (e.g. based on plugin settings).
        """
        webhooks = getattr(self, 'WEBHOOKS', None) or {}

        for key, webhook in webhooks.items():
            if not isinstance(webhook, Webhook):
                raise MixinImplementationError(
                    f"WEBHOOKS['{key}'] must be a Webhook instance"
                )

            if not key or len(str(key)) > 100:
                raise MixinImplementationError(
                    f"Invalid webhook key '{key}' - must be 1 to 100 characters"
                )

        return webhooks

    def get_webhook(self, key: str) -> Webhook:
        """Return the declaration of a single webhook.

        Raises:
            KeyError: If the plugin does not declare this webhook
        """
        return self.get_webhooks()[key]

    def sync_webhook_endpoints(self) -> list['WebhookEndpoint']:
        """Make sure an endpoint exists for each declared webhook.

        - Missing endpoints are created, with a random URL
        - For secret='generate', a random secret is created if the endpoint has none
          (also for an existing endpoint, e.g. if the webhook was changed to a signed verifier)
        - Existing endpoints keep their URL, secrets and active state

        Endpoints for webhooks which are no longer declared are kept (with their history),
        but receive no messages while the plugin does not declare them.
        """
        from common.models import WebhookEndpoint

        endpoints = []

        for key, webhook in self.get_webhooks().items():
            try:
                endpoint, created = WebhookEndpoint.objects.get_or_create(
                    plugin=self.slug, key=key, defaults={'name': webhook.title}
                )
            except IntegrityError:  # pragma: no cover
                # Created concurrently by another process
                endpoint = WebhookEndpoint.objects.get(plugin=self.slug, key=key)
                created = False

            if (
                webhook.secret == 'generate'
                and webhook.verify.requires_secret
                and not endpoint.secrets
            ):
                endpoint.add_secret(webhook.verify.generate_secret())

            if created:
                logger.info(
                    "Created webhook endpoint '%s' for plugin '%s'", key, self.slug
                )

            endpoints.append(endpoint)

        return endpoints

    def get_webhook_endpoint(self, key: str) -> 'WebhookEndpoint':
        """Return the endpoint for a declared webhook, creating it if required.

        Raises:
            KeyError: If the plugin does not declare this webhook
        """
        from common.models import WebhookEndpoint

        self.get_webhook(key)

        try:
            return WebhookEndpoint.objects.get(plugin=self.slug, key=key)
        except WebhookEndpoint.DoesNotExist:
            self.sync_webhook_endpoints()
            return WebhookEndpoint.objects.get(plugin=self.slug, key=key)

    def get_webhook_url(self, key: str) -> str:
        """Return the absolute URL at which a webhook is received.

        The URL is built from the configured site URL (INVENTREE_SITE_URL),
        never from the host header of a request.
        """
        return self.get_webhook_endpoint(key).url

    def set_webhook_secret(self, key: str, secret: str) -> None:
        """Store a secret issued by the sender (secret='external'), replacing any existing secrets."""
        self.get_webhook_endpoint(key).set_secret(secret)

    def rotate_webhook_secret(self, key: str) -> str:
        """Add a new generated secret to a webhook, keeping existing secrets valid.

        Returns:
            The new secret
        """
        webhook = self.get_webhook(key)
        endpoint = self.get_webhook_endpoint(key)
        return endpoint.add_secret(webhook.verify.generate_secret())

    def respond_webhook(self, key: str, request: HttpRequest) -> Optional[HttpResponse]:
        """Answer a request immediately, before signature verification.

        Runs in the request, on UNTRUSTED input. Use this only to answer handshakes
        and pings (e.g. echo a challenge) - never read or change data here.

        Arguments:
            key: Key of the webhook which received the request
            request: The incoming request

        Returns:
            A response to send as-is (the message is not stored), or None to continue
        """
        return None

    def process_webhook(self, key: str, message: 'WebhookMessage') -> None:
        """Process a verified, stored message. Runs in the background worker.

        - Return normally: the message is marked as done
        - Raise WebhookIgnored: the message is marked as ignored
        - Raise any other exception: the message is marked as failed, and retried later

        Arguments:
            key: Key of the webhook which received the message
            message: The stored message (use message.json(), message.text, message.headers, message.user)
        """
        raise MixinNotImplementedError(
            f"Plugin '{self.slug}' must implement process_webhook()"
        )
