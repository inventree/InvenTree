"""Receiving and processing of webhook messages for plugins.

A request to /api/webhook/<endpoint_id>/ is checked, verified, stored and acknowledged
in the request. The owning plugin processes the stored message in the background worker.
"""

import json
from contextlib import nullcontext
from datetime import timedelta
from typing import Optional

from django.conf import settings
from django.core.exceptions import RequestDataTooBig, ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils.decorators import method_decorator
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt

import structlog
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

import common.models
from common.settings import get_global_setting
from InvenTree.exceptions import log_error
from InvenTree.validators import validate_json_null_characters

logger = structlog.get_logger('inventree')

# Processing attempts are retried after these delays (in minutes)
RETRY_DELAYS = [1, 5, 30, 120]

# A message stuck in 'processing' for longer than this is treated as failed
PROCESSING_TIMEOUT = timedelta(minutes=30)

# A 'received' message which has not been processed after this time is queued again
RECEIVED_REQUEUE_AFTER = timedelta(minutes=5)

# Number of messages deleted per transaction by the retention task
DELETE_BATCH_SIZE = 1000

# Headers which are always masked when a message is stored
ALWAYS_MASKED_HEADERS = ('authorization', 'cookie', 'proxy-authorization')

MASK = '********'


def webhooks_enabled() -> bool:
    """Return True if plugins may receive webhooks."""
    return bool(
        settings.PLUGIN_TESTING_SETUP
        or get_global_setting('ENABLE_PLUGINS_WEBHOOK', False, create=False)
    )


def escape_null(value: str) -> str:
    """Escape NUL characters, which cannot be stored in a PostgreSQL text field."""
    return str(value).replace('\x00', '\\x00')


def retry_delay(attempts: int) -> timedelta:
    """Return the delay before the next attempt, after the given number of attempts."""
    index = min(max(attempts, 1), len(RETRY_DELAYS)) - 1
    return timedelta(minutes=RETRY_DELAYS[index])


def mask_headers(headers, masked: tuple[str, ...]) -> dict:
    """Return the request headers as a dict, with sensitive values masked."""
    masked_lower = {h.lower() for h in (*ALWAYS_MASKED_HEADERS, *masked)}

    return {
        escape_null(key): (MASK if key.lower() in masked_lower else escape_null(value))
        for key, value in headers.items()
    }


class WebhookThrottle(SimpleRateThrottle):
    """Per-endpoint throttle for incoming webhook requests.

    The rate comes from the WEBHOOK_THROTTLE_RATE setting (e.g. '120/min').
    A blank rate (the default) disables throttling, without touching the cache.
    """

    scope = 'webhook'

    def __init__(self, endpoint_id: str):
        """Initialize the throttle for a single endpoint."""
        self.endpoint_id = endpoint_id
        super().__init__()

    def get_rate(self) -> Optional[str]:
        """Return the configured rate, or None if throttling is disabled."""
        rate = get_global_setting('WEBHOOK_THROTTLE_RATE', '', create=False)
        rate = str(rate or '').strip()
        return rate or None

    def get_cache_key(self, request, view) -> str:
        """Throttle by endpoint, not by client address."""
        return self.cache_format % {'scope': self.scope, 'ident': self.endpoint_id}


def not_found() -> JsonResponse:
    """Response for unknown, inactive or disabled endpoints (all look the same)."""
    return JsonResponse({'detail': 'Not found.'}, status=404)


@method_decorator(csrf_exempt, name='dispatch')
class WebhookView(APIView):
    """Endpoint which receives webhooks for plugins.

    Unauthenticated: messages are authenticated by the signature verifier of the webhook.
    """

    authentication_classes = []
    permission_classes = []
    throttle_classes = []
    serializer_class = None

    @extend_schema(
        request=None,
        responses={
            200: OpenApiResponse(description='The message was received'),
            401: OpenApiResponse(
                description='The message signature is invalid, or no secret is configured'
            ),
            404: OpenApiResponse(description='No active webhook at this endpoint'),
        },
    )
    def post(self, request, endpoint, *args, **kwargs):
        """Receive a webhook message."""
        return self.receive(request._request, endpoint)

    @extend_schema(exclude=True)
    def get(self, request, endpoint, *args, **kwargs):
        """Receive a GET request (handshakes only)."""
        return self.receive(request._request, endpoint)

    @extend_schema(exclude=True)
    def put(self, request, endpoint, *args, **kwargs):
        """Receive a webhook message sent with PUT."""
        return self.receive(request._request, endpoint)

    @extend_schema(exclude=True)
    def patch(self, request, endpoint, *args, **kwargs):
        """Receive a webhook message sent with PATCH."""
        return self.receive(request._request, endpoint)

    def finalize_response(self, request, response, *args, **kwargs):
        """Keep the 'Allow' header set for the webhook (DRF lists all view methods)."""
        allow = response.get('Allow')
        response = super().finalize_response(request, response, *args, **kwargs)

        if allow:
            response['Allow'] = allow

        return response

    def receive(self, request: HttpRequest, endpoint_id: str) -> HttpResponse:
        """Check, verify and store an incoming message."""
        # Look up the endpoint - and check that webhooks are enabled
        if not webhooks_enabled():
            return not_found()

        endpoint = (
            common.models.WebhookEndpoint.objects
            .filter(endpoint_id=endpoint_id, active=True)
            .only('pk', 'endpoint_id', 'plugin', 'key', 'secrets', 'active')
            .first()
        )

        if endpoint is None:
            return not_found()

        plugin = endpoint.get_plugin()
        webhook = plugin.get_webhooks().get(endpoint.key) if plugin else None

        if webhook is None:
            return not_found()

        # Optionally throttle - disabled unless WEBHOOK_THROTTLE_RATE is set
        throttle = WebhookThrottle(endpoint.endpoint_id)

        if not throttle.allow_request(request, self):
            response = JsonResponse({'detail': 'Request was throttled.'}, status=429)
            if wait := throttle.wait():
                response['Retry-After'] = str(int(wait) + 1)
            return response

        # Check the method
        method = request.method.upper()

        if method not in webhook.methods:
            response = JsonResponse({'detail': 'Method not allowed.'}, status=405)
            response['Allow'] = ', '.join(webhook.methods)
            return response

        # Check the body size, before reading the body
        max_size = webhook.max_body_size or (
            int(get_global_setting('WEBHOOK_MAX_BODY_SIZE', 1024, create=False)) * 1024
        )

        try:
            content_length = int(request.headers.get('Content-Length') or 0)
        except ValueError:
            content_length = 0

        if content_length > max_size:
            return JsonResponse({'detail': 'Message too large.'}, status=413)

        try:
            body = request.body
        except RequestDataTooBig:
            return JsonResponse({'detail': 'Message too large.'}, status=413)

        if len(body) > max_size:
            return JsonResponse({'detail': 'Message too large.'}, status=413)

        # Check the content type
        if method != 'GET' and not webhook.accepts_content_type(request.content_type):
            return JsonResponse({'detail': 'Unsupported content type.'}, status=415)

        # Handshakes and pings (runs before verification, on untrusted input)
        try:
            if response := plugin.respond_webhook(endpoint.key, request):
                return response
        except Exception:
            log_error('respond_webhook', plugin=endpoint.plugin)
            return JsonResponse({'detail': 'Error processing request.'}, status=500)

        if method == 'GET':
            response = JsonResponse({'detail': 'Method not allowed.'}, status=405)
            response['Allow'] = ', '.join(m for m in webhook.methods if m != 'GET')
            return response

        # Verify the signature
        secrets = [s for s in (endpoint.secrets or []) if s]

        if webhook.verify.requires_secret and not secrets:
            logger.warning(
                "Webhook '%s' rejected a message: no secret is configured", endpoint
            )
            return JsonResponse(
                {'detail': 'No secret is configured for this webhook.'}, status=401
            )

        try:
            verified = webhook.verify.verify(request, secrets)
        except Exception:
            log_error('verify_webhook', plugin=endpoint.plugin)
            verified = False

        if not verified:
            return JsonResponse({'detail': 'Invalid signature.'}, status=401)

        # De-duplicate on the sender's delivery ID
        delivery_id = None

        if header := webhook.get_delivery_id_header():
            delivery_id = (
                escape_null(request.headers.get(header) or '').strip()[:255] or None
            )

        if (
            delivery_id
            and common.models.WebhookMessage.objects.filter(
                endpoint=endpoint, delivery_id=delivery_id
            ).exists()
        ):
            return JsonResponse({'detail': 'received'})

        # Store the message and queue it for processing
        parsed = None

        if 'json' in (request.content_type or '').lower():
            try:
                parsed = json.loads(body)
                # PostgreSQL cannot store NUL characters in a JSON field: the message
                # keeps its raw body, which WebhookMessage.json() parses instead
                validate_json_null_characters(parsed)
            except (ValueError, UnicodeDecodeError, ValidationError):
                parsed = None

        try:
            with transaction.atomic():
                message = common.models.WebhookMessage.objects.create(
                    endpoint=endpoint,
                    delivery_id=delivery_id,
                    method=method,
                    content_type=escape_null(request.content_type or '')[:255],
                    host=escape_null(request.headers.get('Host', ''))[:255],
                    headers=mask_headers(
                        request.headers, webhook.verify.masked_headers
                    ),
                    raw_body=body,
                    body=parsed,
                )

                common.models.WebhookEndpoint.objects.filter(pk=endpoint.pk).update(
                    last_received=now()
                )

                transaction.on_commit(lambda: queue_message(message.pk))
        except IntegrityError:
            # The same delivery was stored concurrently
            return JsonResponse({'detail': 'received'})

        # Acknowledge the message
        return JsonResponse({'detail': 'received'})


def queue_message(message_id) -> None:
    """Queue a stored message for processing in the background worker.

    The task is always queued (force_async), never run inline: this is called when the
    receiving request commits, and the sender must not wait for the plugin. If the worker
    is not running, the message waits in the queue (and is re-queued by retry_messages()).
    """
    from InvenTree.tasks import offload_task

    offload_task(
        'common.tasks.process_webhook_message',
        str(message_id),
        group='webhook',
        retry=False,
        force_async=True,
    )


def log_failed_message(message: 'common.models.WebhookMessage', error: str) -> None:
    """Record an error once a message has failed for the last time (no retries left).

    Each failed attempt is also logged as it happens; this entry marks that the
    message will not be processed again unless it is replayed.
    """
    endpoint = message.endpoint

    log_error(
        'process_webhook',
        error_name='WebhookMessageFailed',
        error_info=(
            f"Webhook message {message.pk} for '{endpoint.key}' failed after "
            f'{message.attempts} attempt(s), and will not be retried: {error}'
        ),
        error_data=(
            f'Message: {message.pk}\n'
            f'Endpoint: {endpoint.pk} ({endpoint.plugin} / {endpoint.key})\n'
            f'Attempts: {message.attempts}\n'
            f'Last error: {error}'
        ),
        plugin=endpoint.plugin,
    )


def process_message(message_id) -> Optional[str]:
    """Process a stored webhook message, by calling the plugin's process_webhook().

    Returns:
        The resulting status, or None if the message was not processed
    """
    from auditlog.context import set_actor

    from plugin.base.webhook.webhook import WebhookIgnored

    Message = common.models.WebhookMessage

    # 1. Claim the message, in a short transaction which is committed straight away.
    #    - A duplicate task for the same message (row locked, or already claimed) does nothing
    #    - The attempt is counted even if the worker dies while processing; the lease
    #      (next_attempt_at) then expires, and retry_messages() marks the attempt as failed
    with transaction.atomic():
        message = (
            Message.objects
            .select_for_update(skip_locked=True)
            .filter(pk=message_id)
            .first()
        )

        if message is None or message.status not in [
            Message.Status.RECEIVED,
            Message.Status.FAILED,
        ]:
            return None

        if not webhooks_enabled():
            # Webhooks are switched off - the message is processed once they are enabled again
            return None

        endpoint = message.endpoint

        if not endpoint.active:
            return None

        plugin = endpoint.get_plugin()
        webhook = plugin.get_webhooks().get(endpoint.key) if plugin else None

        if webhook is None:
            # The plugin is not active - the message is processed once it is
            return None

        if (
            message.status == Message.Status.FAILED
            and message.attempts >= webhook.max_attempts
        ):
            # No attempts left (e.g. the last attempt was lost when a worker stopped):
            # the message stays failed, until it is replayed
            if message.next_attempt_at is not None:
                message.next_attempt_at = None
                message.save(update_fields=['next_attempt_at'])

                # Only logged once: next_attempt_at is now cleared
                log_failed_message(message, message.error)
            return None

        user = endpoint.user if webhook.run_as_user != 'none' else None

        if webhook.run_as_user == 'required' and user is None:
            # Processing waits until a run-as user is set
            return None

        message.status = Message.Status.PROCESSING
        message.attempts += 1
        message.error = ''
        # While processing, next_attempt_at holds the time after which the attempt is considered lost
        message.next_attempt_at = now() + PROCESSING_TIMEOUT
        message.save(update_fields=['status', 'attempts', 'error', 'next_attempt_at'])

    claimed_attempt = message.attempts

    # 2. Process the message, holding the row lock until the result is saved.
    #    - A replay, or the lease check in retry_messages(), waits for (or skips) this row
    #      instead of changing it underneath the plugin
    #    - If the worker dies, this transaction rolls back and the lock is released
    with transaction.atomic():
        locked = (
            Message.objects
            .select_for_update()
            .filter(
                pk=message.pk,
                status=Message.Status.PROCESSING,
                attempts=claimed_attempt,
            )
            .first()
        )

        if locked is None:
            # The claim was taken over between steps 1 and 2 (e.g. replayed and claimed
            # by another worker) - leave the message to that worker
            logger.warning(
                "Webhook message '%s' was claimed by another worker - skipping",
                message.pk,
            )
            return None

        message = locked
        # The user which processing is attributed to (respects run_as_user='none')
        message.run_as_user = user
        status = Message.Status.DONE
        error = ''

        try:
            if user is not None and not user.is_active:
                raise ValueError(f"Run-as user '{user.username}' is inactive")

            actor = set_actor(user) if user is not None else nullcontext()

            # Savepoint: changes made by a failing plugin are rolled back,
            # while the status update below is still saved
            with actor, transaction.atomic():
                plugin.process_webhook(endpoint.key, message)
        except WebhookIgnored:
            status = Message.Status.IGNORED
        except Exception as exc:
            status = Message.Status.FAILED
            error = escape_null(f'{type(exc).__name__}: {exc}')[:2000]
            log_error('process_webhook', plugin=endpoint.plugin)

        message.status = status
        message.error = error
        message.processed_at = now()

        if status == Message.Status.FAILED and message.attempts < webhook.max_attempts:
            message.next_attempt_at = now() + retry_delay(message.attempts)
        else:
            message.next_attempt_at = None

        message.save(
            update_fields=['status', 'error', 'processed_at', 'next_attempt_at']
        )

        if status == Message.Status.FAILED and message.next_attempt_at is None:
            log_failed_message(message, error)

    return status


def replay_message(message: 'common.models.WebhookMessage') -> None:
    """Queue a message again, whatever its status and number of attempts."""
    Message = common.models.WebhookMessage

    message.status = Message.Status.RECEIVED
    message.error = ''
    message.next_attempt_at = None
    message.save(update_fields=['status', 'error', 'next_attempt_at'])

    transaction.on_commit(lambda: queue_message(message.pk))


def retry_messages() -> int:
    """Queue messages which are due for another processing attempt.

    - Failed messages whose next attempt is due
    - Messages stuck in 'processing' (e.g. after a worker crash) are marked as failed first
    - Received messages which were never processed (e.g. the plugin was inactive)

    Returns:
        The number of messages queued
    """
    from InvenTree.tasks import batch_offload_tasks

    Message = common.models.WebhookMessage
    current = now()

    # Attempts whose lease expired, and whose worker is gone: a live worker holds the
    # row lock until it saves the result, so locked rows are skipped
    with transaction.atomic():
        lost = list(
            Message.objects
            .select_for_update(skip_locked=True)
            .filter(status=Message.Status.PROCESSING, next_attempt_at__lt=current)
            .values_list('pk', flat=True)
        )

        if lost:
            Message.objects.filter(pk__in=lost).update(
                status=Message.Status.FAILED,
                error='Processing did not finish (worker stopped)',
                next_attempt_at=current,
            )

    if not webhooks_enabled():
        # Nothing is processed while webhooks are switched off: due messages are
        # queued by the first run after they are enabled again
        return 0

    due = Message.objects.filter(
        status=Message.Status.FAILED, next_attempt_at__lte=current
    ) | Message.objects.filter(
        status=Message.Status.RECEIVED, received_at__lt=current - RECEIVED_REQUEUE_AFTER
    )

    message_ids = list(
        due
        .filter(endpoint__active=True)
        .order_by('received_at')
        .values_list('pk', flat=True)[:DELETE_BATCH_SIZE]
    )

    with batch_offload_tasks():
        for message_id in message_ids:
            queue_message(message_id)

    return len(message_ids)


def delete_old_messages() -> int:
    """Delete messages older than WEBHOOK_RETENTION_DAYS, in batches.

    Returns:
        The number of messages deleted
    """
    days = int(get_global_setting('WEBHOOK_RETENTION_DAYS', 10, create=False))

    if days <= 0:
        return 0

    threshold = now() - timedelta(days=days)
    Message = common.models.WebhookMessage
    deleted = 0

    while True:
        batch = list(
            Message.objects.filter(received_at__lt=threshold).values_list(
                'pk', flat=True
            )[:DELETE_BATCH_SIZE]
        )

        if not batch:
            break

        with transaction.atomic():
            count, _ = Message.objects.filter(pk__in=batch).delete()

        deleted += count

    if deleted:
        logger.info('Deleted %s old webhook messages', deleted)

    return deleted
