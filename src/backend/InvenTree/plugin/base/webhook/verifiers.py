"""Signature verifiers for incoming webhook messages.

Each verifier checks the raw request body (and headers) against the secrets
stored on the receiving WebhookEndpoint. All comparisons are made in constant time.
"""

import base64
import binascii
import hashlib
import hmac
import secrets
import time
from typing import Optional

from django.http import HttpRequest

from plugin import MixinImplementationError


class WebhookVerifier:
    """Base class for webhook signature verifiers.

    Subclasses implement verify(), which receives the request and the list of
    secrets stored on the endpoint, and returns True if the request is authentic.

    A verifier must not parse, store or act on the request content.
    """

    # Does this verifier need at least one secret on the endpoint?
    requires_secret: bool = True

    # Header which carries a unique delivery ID (used for de-duplication)
    delivery_id_header: Optional[str] = None

    # Headers which carry signatures or tokens, and are masked when the message is stored
    masked_headers: tuple[str, ...] = ()

    def verify(self, request: HttpRequest, secrets: list[str]) -> bool:
        """Return True if the request is authentic.

        Arguments:
            request: The incoming request (use request.body for the raw bytes)
            secrets: The secrets stored on the endpoint (any one may match)
        """
        raise NotImplementedError(
            f'{self.__class__.__name__} must implement verify()'
        )  # pragma: no cover

    def generate_secret(self) -> str:
        """Generate a new random secret suitable for this verifier."""
        return secrets.token_urlsafe(32)

    def __repr__(self) -> str:
        """Return a string representation of this verifier."""
        return f'{self.__class__.__name__}()'


def _compare(expected: str, provided: str) -> bool:
    """Compare two strings in constant time."""
    return hmac.compare_digest(expected.encode('utf-8'), provided.encode('utf-8'))


class HmacSignature(WebhookVerifier):
    """Verify an HMAC signature of the raw request body, sent in a single header.

    Examples:
        Shopify:     HmacSignature(header='X-Shopify-Hmac-Sha256')
        WooCommerce: HmacSignature(header='X-WC-Webhook-Signature')
        GitHub:      HmacSignature(header='X-Hub-Signature-256', encoding='hex', prefix='sha256=')
    """

    ALGORITHMS = ('sha1', 'sha256', 'sha512')
    ENCODINGS = ('base64', 'hex')

    def __init__(
        self,
        header: str,
        algorithm: str = 'sha256',
        encoding: str = 'base64',
        prefix: str = '',
    ):
        """Initialize the verifier.

        Arguments:
            header: Name of the header which carries the signature
            algorithm: Hash algorithm (sha1, sha256 or sha512)
            encoding: Encoding of the signature (base64 or hex)
            prefix: Prefix in front of the signature (e.g. 'sha256=')
        """
        if not header:
            raise MixinImplementationError('HmacSignature requires a header name')

        if algorithm not in self.ALGORITHMS:
            raise MixinImplementationError(
                f"Invalid HMAC algorithm '{algorithm}' - must be one of {self.ALGORITHMS}"
            )

        if encoding not in self.ENCODINGS:
            raise MixinImplementationError(
                f"Invalid HMAC encoding '{encoding}' - must be one of {self.ENCODINGS}"
            )

        self.header = header
        self.algorithm = algorithm
        self.encoding = encoding
        self.prefix = prefix
        self.masked_headers = (header,)

    def signature(self, secret: str, body: bytes) -> str:
        """Compute the expected signature for the given secret and body."""
        digest = hmac.new(
            secret.encode('utf-8'), body, getattr(hashlib, self.algorithm)
        ).digest()

        if self.encoding == 'hex':
            return digest.hex()

        return base64.b64encode(digest).decode('ascii')

    def verify(self, request: HttpRequest, secrets: list[str]) -> bool:
        """Verify the HMAC signature header against each secret."""
        provided = (request.headers.get(self.header) or '').strip()

        if not provided:
            return False

        if self.prefix:
            if not provided.startswith(self.prefix):
                return False
            provided = provided[len(self.prefix) :]

        if self.encoding == 'hex':
            provided = provided.lower()

        body = request.body

        return any(
            _compare(self.signature(secret, body), provided)
            for secret in secrets
            if secret
        )

    def __repr__(self) -> str:
        """Return a string representation of this verifier."""
        return f"HmacSignature(header='{self.header}', algorithm='{self.algorithm}', encoding='{self.encoding}')"


class StandardWebhooks(WebhookVerifier):
    """Verify a message signed according to the Standard Webhooks specification.

    Ref: https://github.com/standard-webhooks/standard-webhooks

    - Headers: webhook-id, webhook-timestamp, webhook-signature
    - Signed content: '{id}.{timestamp}.{body}', HMAC-SHA256, base64 encoded
    - The signature header may hold several space-separated 'v1,<signature>' values
    - Messages with a timestamp outside the tolerance window are rejected
    """

    SECRET_PREFIX = 'whsec_'

    delivery_id_header = 'webhook-id'
    masked_headers = ('webhook-signature',)

    def __init__(self, tolerance: int = 300):
        """Initialize the verifier.

        Arguments:
            tolerance: Maximum age (or clock skew) of a message, in seconds
        """
        self.tolerance = int(tolerance)

    @classmethod
    def secret_bytes(cls, secret: str) -> bytes:
        """Decode a 'whsec_<base64>' secret into its key bytes.

        Secrets without the prefix (or which are not valid base64) are used as raw UTF-8 bytes.
        """
        if secret.startswith(cls.SECRET_PREFIX):
            try:
                return base64.b64decode(secret[len(cls.SECRET_PREFIX) :], validate=True)
            except (binascii.Error, ValueError):
                pass

        return secret.encode('utf-8')

    def signature(self, secret: str, msg_id: str, timestamp: str, body: bytes) -> str:
        """Compute the expected (base64) signature."""
        content = f'{msg_id}.{timestamp}.'.encode() + body
        digest = hmac.new(self.secret_bytes(secret), content, hashlib.sha256).digest()
        return base64.b64encode(digest).decode('ascii')

    def verify(self, request: HttpRequest, secrets: list[str]) -> bool:
        """Verify the Standard Webhooks headers against each secret."""
        msg_id = request.headers.get('webhook-id', '')
        timestamp = request.headers.get('webhook-timestamp', '')
        signatures = request.headers.get('webhook-signature', '')

        if not msg_id or not timestamp or not signatures:
            return False

        try:
            sent_at = int(timestamp)
        except (TypeError, ValueError):
            return False

        if abs(time.time() - sent_at) > self.tolerance:
            return False

        provided = []

        for part in signatures.split():
            version, _, value = part.partition(',')
            if version == 'v1' and value:
                provided.append(value)

        if not provided:
            return False

        body = request.body

        for secret in secrets:
            if not secret:
                continue

            expected = self.signature(secret, msg_id, timestamp, body)

            if any(_compare(expected, value) for value in provided):
                return True

        return False

    def generate_secret(self) -> str:
        """Generate a secret in the 'whsec_<base64>' format."""
        return self.SECRET_PREFIX + base64.b64encode(secrets.token_bytes(24)).decode(
            'ascii'
        )

    def __repr__(self) -> str:
        """Return a string representation of this verifier."""
        return f'StandardWebhooks(tolerance={self.tolerance})'


class StaticToken(WebhookVerifier):
    """Verify a fixed shared token, sent in a header.

    Examples:
        StaticToken(header='X-Webhook-Token')
        StaticToken(header='Authorization', scheme='Bearer ')
    """

    def __init__(self, header: str = 'Authorization', scheme: str = ''):
        """Initialize the verifier.

        Arguments:
            header: Name of the header which carries the token
            scheme: Prefix in front of the token (e.g. 'Bearer ')
        """
        if not header:
            raise MixinImplementationError('StaticToken requires a header name')

        self.header = header
        self.scheme = scheme
        self.masked_headers = (header,)

    def verify(self, request: HttpRequest, secrets: list[str]) -> bool:
        """Verify the token header against each secret."""
        provided = (request.headers.get(self.header) or '').strip()

        if self.scheme:
            if not provided.startswith(self.scheme.strip()):
                return False
            provided = provided[len(self.scheme.strip()) :].strip()

        if not provided:
            return False

        return any(_compare(secret, provided) for secret in secrets if secret)

    def __repr__(self) -> str:
        """Return a string representation of this verifier."""
        return f"StaticToken(header='{self.header}')"


class NoVerification(WebhookVerifier):
    """Accept every message without verification.

    Only for senders which cannot sign their messages. Anyone who knows the
    endpoint URL can submit messages, so an endpoint using this verifier is
    flagged in the user interface.
    """

    requires_secret = False

    def verify(self, request: HttpRequest, secrets: list[str]) -> bool:
        """Accept the request."""
        return True
