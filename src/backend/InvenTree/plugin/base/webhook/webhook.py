"""Declaration of a webhook which a plugin receives."""

from dataclasses import dataclass, field
from typing import Optional

from plugin import MixinImplementationError
from plugin.base.webhook.verifiers import WebhookVerifier


class WebhookIgnored(Exception):  # noqa: N818
    """Raise from process_webhook() to mark a message as handled, with nothing to do."""


@dataclass
class Webhook:
    """A webhook declared by a plugin, in its WEBHOOKS dict.

    Attributes:
        verify: Verifier for incoming messages (NoVerification() must be passed explicitly)
        title: Human readable name, shown in the user interface (required)
        secret: 'generate' (a random secret is created for the admin to copy into the sender)
            or 'external' (the sender issues the secret, which the admin or plugin stores)
        delivery_id_header: Header which carries a unique delivery ID, for de-duplication
            (verifiers such as StandardWebhooks provide their own)
        methods: Accepted HTTP methods. GET requests are only passed to respond_webhook()
        content_types: Accepted content types of the request body
        max_body_size: Maximum body size in bytes (defaults to the WEBHOOK_MAX_BODY_SIZE setting)
        max_attempts: Number of processing attempts before a message is marked as failed
        run_as_user: 'optional', 'required' (messages are not processed until a user is set),
            or 'none' (no user can be set)
    """

    verify: WebhookVerifier
    title: str
    secret: str = 'generate'
    delivery_id_header: Optional[str] = None
    methods: list[str] = field(default_factory=lambda: ['POST'])
    content_types: list[str] = field(default_factory=lambda: ['application/json'])
    max_body_size: Optional[int] = None
    max_attempts: int = 5
    run_as_user: str = 'optional'

    SECRET_OPTIONS = ('generate', 'external')
    METHOD_OPTIONS = ('GET', 'POST', 'PUT', 'PATCH')
    RUN_AS_USER_OPTIONS = ('optional', 'required', 'none')

    def __post_init__(self):
        """Validate the declaration."""
        if not isinstance(self.verify, WebhookVerifier):
            raise MixinImplementationError(
                'Webhook.verify must be a WebhookVerifier instance - use NoVerification() to accept unsigned messages'
            )

        if not isinstance(self.title, str) or not self.title.strip():
            raise MixinImplementationError('Webhook.title must be a non-empty string')

        self.title = self.title.strip()

        if self.secret not in self.SECRET_OPTIONS:
            raise MixinImplementationError(
                f"Webhook.secret must be one of {self.SECRET_OPTIONS}, not '{self.secret}'"
            )

        if self.run_as_user not in self.RUN_AS_USER_OPTIONS:
            raise MixinImplementationError(
                f"Webhook.run_as_user must be one of {self.RUN_AS_USER_OPTIONS}, not '{self.run_as_user}'"
            )

        self.methods = [str(m).upper() for m in self.methods]

        if not self.methods or any(m not in self.METHOD_OPTIONS for m in self.methods):
            raise MixinImplementationError(
                f'Webhook.methods must be a subset of {self.METHOD_OPTIONS}'
            )

        self.content_types = [str(c).lower().strip() for c in self.content_types]

        if self.max_body_size is not None and int(self.max_body_size) <= 0:
            raise MixinImplementationError('Webhook.max_body_size must be positive')

        if int(self.max_attempts) < 1:
            raise MixinImplementationError('Webhook.max_attempts must be at least 1')

    def get_delivery_id_header(self) -> Optional[str]:
        """Return the header which carries the delivery ID (if any)."""
        return self.delivery_id_header or self.verify.delivery_id_header

    def accepts_content_type(self, content_type: str) -> bool:
        """Return True if the given content type is accepted (parameters such as charset are ignored)."""
        base = (content_type or '').split(';')[0].strip().lower()
        return base in self.content_types
