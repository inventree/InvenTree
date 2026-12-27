"""Tests for plugin webhooks: verifiers, the receiver, processing, retention and the management API."""

import base64
import dataclasses
import hashlib
import hmac
import json
import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils.timezone import now

from audit.registry import audited_models
from common.models import WebhookEndpoint, WebhookMessage
from common.settings import set_global_setting
from common.webhooks import (
    MASK,
    delete_old_messages,
    process_message,
    retry_delay,
    retry_messages,
)
from InvenTree.unit_test import InvenTreeAPITestCase
from plugin import MixinImplementationError, registry
from plugin.webhooks import (
    HmacSignature,
    NoVerification,
    StandardWebhooks,
    StaticToken,
    Webhook,
)

PLUGIN_SLUG = 'webhook-sample'


def hmac_b64(secret: str, body: bytes) -> str:
    """Base64 HMAC-SHA256 of the body."""
    return base64.b64encode(
        hmac.new(secret.encode(), body, hashlib.sha256).digest()
    ).decode()


def hmac_hex(secret: str, body: bytes) -> str:
    """Hex HMAC-SHA256 of the body."""
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class VerifierTests(TestCase):
    """Known-answer and rejection tests for the built-in verifiers."""

    def setUp(self):
        """Create a request factory."""
        self.factory = RequestFactory()

    def request(self, body: bytes, headers: dict):
        """Build a POST request with the given raw body and headers."""
        return self.factory.post(
            '/api/webhook/x/',
            data=body,
            content_type='application/json',
            headers=headers,
        )

    def test_github_known_answer(self):
        """GitHub's documented example signature verifies."""
        # Ref: https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries
        secret = "It's a Secret to Everybody"
        body = b'Hello, World!'
        signature = (
            'sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17'
        )

        verifier = HmacSignature(
            header='X-Hub-Signature-256', encoding='hex', prefix='sha256='
        )

        req = self.request(body, {'X-Hub-Signature-256': signature})
        self.assertTrue(verifier.verify(req, [secret]))

        # Upper case hex is accepted
        req = self.request(
            body,
            {'X-Hub-Signature-256': signature.upper().replace('SHA256=', 'sha256=')},
        )
        self.assertTrue(verifier.verify(req, [secret]))

        # Wrong secret, missing prefix, missing header
        self.assertFalse(verifier.verify(req, ['wrong']))
        req = self.request(body, {'X-Hub-Signature-256': signature[7:]})
        self.assertFalse(verifier.verify(req, [secret]))
        req = self.request(body, {})
        self.assertFalse(verifier.verify(req, [secret]))

    def test_base64_hmac(self):
        """Shopify / WooCommerce style base64 HMAC, with secret rotation."""
        body = b'{"id": 1}'
        verifier = HmacSignature(header='X-Shop-Hmac-Sha256')
        req = self.request(body, {'X-Shop-Hmac-Sha256': hmac_b64('new', body)})

        self.assertTrue(verifier.verify(req, ['new']))
        # Any of several secrets may match (rotation)
        self.assertTrue(verifier.verify(req, ['old', 'new']))
        self.assertFalse(verifier.verify(req, ['old']))
        self.assertFalse(verifier.verify(req, []))
        self.assertFalse(verifier.verify(req, ['']))

        # A signature over a different body fails
        req = self.request(b'{"id": 2}', {'X-Shop-Hmac-Sha256': hmac_b64('new', body)})
        self.assertFalse(verifier.verify(req, ['new']))

    def test_hmac_options(self):
        """Invalid HMAC options are rejected."""
        with self.assertRaises(MixinImplementationError):
            HmacSignature(header='')
        with self.assertRaises(MixinImplementationError):
            HmacSignature(header='X', algorithm='md5')
        with self.assertRaises(MixinImplementationError):
            HmacSignature(header='X', encoding='base32')

        # sha512 is supported
        body = b'abc'
        digest = base64.b64encode(
            hmac.new(b'k', body, hashlib.sha512).digest()
        ).decode()
        verifier = HmacSignature(header='X-Sig', algorithm='sha512')
        self.assertTrue(verifier.verify(self.request(body, {'X-Sig': digest}), ['k']))

    def test_standard_webhooks_known_answer(self):
        """The Standard Webhooks example signature verifies."""
        # Ref: https://github.com/standard-webhooks/standard-webhooks (spec example)
        secret = 'whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw'
        msg_id = 'msg_p5jXN8AQM9LWM0D4loKWxJek'
        timestamp = 1614265330
        body = b'{"test": 2432232314}'
        expected = 'g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE='

        verifier = StandardWebhooks()

        self.assertEqual(
            verifier.signature(secret, msg_id, str(timestamp), body), expected
        )

        headers = {
            'webhook-id': msg_id,
            'webhook-timestamp': str(timestamp),
            'webhook-signature': f'v1,invalid v1,{expected}',
        }

        with mock.patch(
            'plugin.base.webhook.verifiers.time.time', return_value=timestamp + 10
        ):
            self.assertTrue(verifier.verify(self.request(body, headers), [secret]))

            # Wrong secret
            self.assertFalse(
                verifier.verify(self.request(body, headers), ['whsec_d3Jvbmc='])
            )

            # Unsupported signature version only
            bad = dict(headers, **{'webhook-signature': f'v2,{expected}'})
            self.assertFalse(verifier.verify(self.request(body, bad), [secret]))

            # Missing headers
            for header in headers:
                partial = {k: v for k, v in headers.items() if k != header}
                self.assertFalse(verifier.verify(self.request(body, partial), [secret]))

            # Invalid timestamp
            bad = dict(headers, **{'webhook-timestamp': 'yesterday'})
            self.assertFalse(verifier.verify(self.request(body, bad), [secret]))

        # Outside the tolerance window
        with mock.patch(
            'plugin.base.webhook.verifiers.time.time', return_value=timestamp + 301
        ):
            self.assertFalse(verifier.verify(self.request(body, headers), [secret]))

        # Generated secrets use the whsec_ format, and round-trip
        generated = verifier.generate_secret()
        self.assertTrue(generated.startswith('whsec_'))
        self.assertEqual(len(StandardWebhooks.secret_bytes(generated)), 24)

    def test_static_token(self):
        """Static tokens, with and without a scheme."""
        verifier = StaticToken(header='Authorization', scheme='Bearer ')

        req = self.request(b'{}', {'Authorization': 'Bearer abc123'})
        self.assertTrue(verifier.verify(req, ['abc123']))
        self.assertFalse(verifier.verify(req, ['abc12']))

        req = self.request(b'{}', {'Authorization': 'abc123'})
        self.assertFalse(verifier.verify(req, ['abc123']))

        req = self.request(b'{}', {'Authorization': 'Bearer '})
        self.assertFalse(verifier.verify(req, ['']))

        plain = StaticToken(header='X-Token')
        req = self.request(b'{}', {'X-Token': 'abc123'})
        self.assertTrue(plain.verify(req, ['zzz', 'abc123']))

        with self.assertRaises(MixinImplementationError):
            StaticToken(header='')

    def test_no_verification(self):
        """NoVerification accepts everything and needs no secret."""
        verifier = NoVerification()
        self.assertFalse(verifier.requires_secret)
        self.assertTrue(verifier.verify(self.request(b'{}', {}), []))

    def test_webhook_declaration(self):
        """Invalid Webhook declarations are rejected."""
        verifier = StaticToken(header='X-Token')

        with self.assertRaises(MixinImplementationError):
            Webhook(verify=None, title='Test')
        with self.assertRaises(TypeError):
            Webhook(verify=verifier)  # title is required
        for title in ['', '   ', None]:
            with self.assertRaises(MixinImplementationError):
                Webhook(verify=verifier, title=title)
        with self.assertRaises(MixinImplementationError):
            Webhook(verify=verifier, title='Test', secret='sometimes')
        with self.assertRaises(MixinImplementationError):
            Webhook(verify=verifier, title='Test', run_as_user='always')
        with self.assertRaises(MixinImplementationError):
            Webhook(verify=verifier, title='Test', methods=['DELETE'])
        with self.assertRaises(MixinImplementationError):
            Webhook(verify=verifier, title='Test', methods=[])
        with self.assertRaises(MixinImplementationError):
            Webhook(verify=verifier, title='Test', max_body_size=0)
        with self.assertRaises(MixinImplementationError):
            Webhook(verify=verifier, title='Test', max_attempts=0)

        webhook = Webhook(
            verify=StandardWebhooks(),
            title='  Standard  ',
            methods=['post'],
            content_types=['Application/JSON'],
        )
        self.assertEqual(webhook.title, 'Standard')
        self.assertEqual(webhook.methods, ['POST'])
        self.assertTrue(webhook.accepts_content_type('application/json; charset=utf-8'))
        self.assertFalse(webhook.accepts_content_type('text/plain'))
        self.assertEqual(webhook.get_delivery_id_header(), 'webhook-id')

    def test_retry_delay(self):
        """Backoff delays grow, and stop growing after the last step."""
        self.assertEqual(retry_delay(1), timedelta(minutes=1))
        self.assertEqual(retry_delay(2), timedelta(minutes=5))
        self.assertEqual(retry_delay(4), timedelta(minutes=120))
        self.assertEqual(retry_delay(10), timedelta(minutes=120))


class WebhookTestMixin:
    """Activate the sample plugin, enable webhooks and create its endpoints."""

    @classmethod
    def setUpTestData(cls):
        """Activate the sample plugin and enable webhooks."""
        super().setUpTestData()

        registry.set_plugin_state(PLUGIN_SLUG, True)
        set_global_setting('ENABLE_PLUGINS_WEBHOOK', True)

    def setUp(self):
        """Sync endpoints and reset the record of processed messages."""
        super().setUp()

        cache.clear()

        # queue_message() always offloads to the worker (which is not running in tests):
        # process queued messages straight away instead
        patcher = mock.patch(
            'common.webhooks.queue_message', side_effect=process_message
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.plugin = registry.get_plugin(PLUGIN_SLUG)
        self.assertIsNotNone(self.plugin)
        self.plugin.processed = []

        self.plugin.sync_webhook_endpoints()

        self.endpoints = {
            ep.key: ep for ep in WebhookEndpoint.objects.filter(plugin=PLUGIN_SLUG)
        }

    def url(self, key: str) -> str:
        """Receiver URL for a webhook."""
        return reverse(
            'api-webhook', kwargs={'endpoint': self.endpoints[key].endpoint_id}
        )

    def secret(self, key: str) -> str:
        """First secret of a webhook (refreshed from the database)."""
        self.endpoints[key].refresh_from_db()
        return self.endpoints[key].secrets[0]

    def send_github(self, data, delivery='d-1', secret=None, **headers):
        """Send a correctly signed GitHub style message."""
        body = json.dumps(data).encode()
        secret = secret or self.secret('github')

        return self.client.post(
            self.url('github'),
            data=body,
            content_type='application/json',
            headers={
                'X-Hub-Signature-256': 'sha256=' + hmac_hex(secret, body),
                'X-GitHub-Delivery': delivery,
                **headers,
            },
        )


class WebhookReceiveTests(WebhookTestMixin, TestCase):
    """Tests for the receiver at /api/webhook/<endpoint_id>/."""

    def test_endpoints_created(self):
        """Activation creates one endpoint per declared webhook."""
        self.assertEqual(
            set(self.endpoints),
            {'github', 'shop', 'standard', 'token', 'handshake', 'needs-user'},
        )

        # Generated secrets for 'generate' webhooks which need one
        self.assertEqual(len(self.endpoints['github'].secrets), 1)
        self.assertTrue(self.endpoints['standard'].secrets[0].startswith('whsec_'))

        # No secret for 'external' or unverified webhooks
        self.assertEqual(self.endpoints['shop'].secrets, [])
        self.assertEqual(self.endpoints['handshake'].secrets, [])

        # Re-syncing keeps URL and secret
        github = self.endpoints['github']
        self.plugin.sync_webhook_endpoints()
        github_again = WebhookEndpoint.objects.get(pk=github.pk)
        self.assertEqual(github_again.endpoint_id, github.endpoint_id)
        self.assertEqual(github_again.secrets, github.secrets)
        self.assertEqual(WebhookEndpoint.objects.filter(plugin=PLUGIN_SLUG).count(), 6)

    def test_missing_secret_generated(self):
        """An existing 'generate' endpoint without a secret gets one on the next sync.

        For example, an endpoint created while the webhook was unverified, which is
        later changed to a signed verifier.
        """
        WebhookEndpoint.objects.filter(plugin=PLUGIN_SLUG).update(secrets=[])

        self.plugin.sync_webhook_endpoints()

        github = WebhookEndpoint.objects.get(plugin=PLUGIN_SLUG, key='github')
        self.assertEqual(len(github.secrets), 1)

        standard = WebhookEndpoint.objects.get(plugin=PLUGIN_SLUG, key='standard')
        self.assertTrue(standard.secrets[0].startswith('whsec_'))

        # 'external' and unverified webhooks still get no secret
        for key in ['shop', 'handshake']:
            endpoint = WebhookEndpoint.objects.get(plugin=PLUGIN_SLUG, key=key)
            self.assertEqual(endpoint.secrets, [])

    @override_settings(SITE_URL='https://inventree.example.com')
    def test_url_uses_site_url(self):
        """Webhook URLs are built from the site URL, never the request host."""
        url = self.plugin.get_webhook_url('github')

        self.assertTrue(url.startswith('https://inventree.example.com/api/webhook/'))
        self.assertIn(self.endpoints['github'].endpoint_id, url)

        with self.assertRaises(KeyError):
            self.plugin.get_webhook_url('missing')

    def test_disabled_or_unknown(self):
        """Disabled, unknown and inactive endpoints all return the same 404."""
        responses = []

        # Unknown endpoint
        responses.append(self.client.post('/api/webhook/not-a-real-endpoint/', data={}))

        # Inactive endpoint
        handshake = self.endpoints['handshake']
        handshake.active = False
        handshake.save()
        responses.append(
            self.client.post(
                self.url('handshake'), data={}, content_type='application/json'
            )
        )
        handshake.active = True
        handshake.save()

        # Plugin no longer declares the key
        orphan = WebhookEndpoint.objects.create(plugin=PLUGIN_SLUG, key='removed')
        responses.append(
            self.client.post(
                reverse('api-webhook', kwargs={'endpoint': orphan.endpoint_id}),
                data={},
                content_type='application/json',
            )
        )

        # Plugin is not active
        with mock.patch.object(WebhookEndpoint, 'get_plugin', return_value=None):
            responses.append(
                self.client.post(
                    self.url('handshake'), data={}, content_type='application/json'
                )
            )

        # Webhooks are switched off
        set_global_setting('ENABLE_PLUGINS_WEBHOOK', False)
        responses.append(
            self.client.post(
                self.url('handshake'), data={}, content_type='application/json'
            )
        )
        set_global_setting('ENABLE_PLUGINS_WEBHOOK', True)

        for response in responses:
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json(), {'detail': 'Not found.'})

        self.assertEqual(WebhookMessage.objects.count(), 0)

        # Switched back on, the endpoint works again
        response = self.client.post(
            self.url('handshake'), data={'a': 1}, content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)

    def test_method_size_and_type(self):
        """Method, body size and content type checks."""
        # Method not declared
        response = self.client.put(
            self.url('github'), data='{}', content_type='application/json'
        )
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Allow'], 'POST')

        # Body larger than the webhook's limit (1024 bytes for 'handshake')
        response = self.client.post(
            self.url('handshake'),
            data=json.dumps({'x': 'y' * 2000}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 413)

        # Body larger than the global limit (1 KiB)
        set_global_setting('WEBHOOK_MAX_BODY_SIZE', 1)
        response = self.send_github({'x': 'y' * 2000})
        self.assertEqual(response.status_code, 413)
        set_global_setting('WEBHOOK_MAX_BODY_SIZE', 1024)

        # Unsupported content type
        response = self.client.post(
            self.url('github'), data='hello', content_type='text/plain'
        )
        self.assertEqual(response.status_code, 415)

        self.assertEqual(WebhookMessage.objects.count(), 0)

    def test_handshakes(self):
        """respond_webhook() answers handshakes and pings, without storing anything."""
        response = self.client.get(self.url('handshake'), {'challenge': 'abc'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'challenge': 'abc'})

        response = self.client.post(
            self.url('handshake'),
            data={'type': 'url_verification', 'challenge': 'xyz'},
            content_type='application/json',
        )
        self.assertEqual(response.json(), {'challenge': 'xyz'})

        # Form-encoded ping, before any secret is configured
        response = self.client.post(
            self.url('shop'),
            data='webhook_id=12',
            content_type='application/x-www-form-urlencoded',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'detail': 'pong'})

        # GET on a POST-only webhook
        response = self.client.get(self.url('github'))
        self.assertEqual(response.status_code, 405)

        self.assertEqual(WebhookMessage.objects.count(), 0)

    def test_signature_rejected(self):
        """Missing, invalid and unconfigured signatures are rejected with 401."""
        body = json.dumps({'a': 1}).encode()

        # Missing signature
        response = self.client.post(
            self.url('github'), data=body, content_type='application/json'
        )
        self.assertEqual(response.status_code, 401)

        # Wrong secret
        response = self.send_github({'a': 1}, secret='wrong')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {'detail': 'Invalid signature.'})

        # External secret not configured yet - even a 'valid' signature is rejected
        response = self.client.post(
            self.url('shop'),
            data=body,
            content_type='application/json',
            headers={'X-Shop-Hmac-Sha256': hmac_b64('', body)},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(), {'detail': 'No secret is configured for this webhook.'}
        )

        self.assertEqual(WebhookMessage.objects.count(), 0)

    def test_receive_and_store(self):
        """A verified message is stored with masked headers, and acknowledged."""
        # Realistic header set: 30+ headers, about 2 KB in total
        extra = {f'X-Extra-{idx}': 'v' * 60 for idx in range(32)}

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            response = self.send_github(
                {'action': 'opened', 'number': 7},
                Authorization='Basic c2VjcmV0',
                **extra,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'detail': 'received'})
        self.assertEqual(len(callbacks), 1)

        message = WebhookMessage.objects.get()

        self.assertEqual(message.endpoint, self.endpoints['github'])
        self.assertEqual(message.status, WebhookMessage.Status.RECEIVED)
        self.assertEqual(message.delivery_id, 'd-1')
        self.assertEqual(message.method, 'POST')
        self.assertEqual(message.body, {'action': 'opened', 'number': 7})
        self.assertEqual(json.loads(bytes(message.raw_body)), message.body)
        self.assertGreater(len(json.dumps(message.headers)), 2000)

        # Signature and authentication headers are masked
        self.assertEqual(message.headers['X-Hub-Signature-256'], MASK)
        self.assertEqual(message.headers['Authorization'], MASK)
        self.assertEqual(message.headers['X-Extra-0'], 'v' * 60)

        self.endpoints['github'].refresh_from_db()
        self.assertIsNotNone(self.endpoints['github'].last_received)

    def test_duplicate_delivery(self):
        """The same delivery ID is stored and queued once."""
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            for _ in range(3):
                response = self.send_github({'a': 1}, delivery='same')
                self.assertEqual(response.status_code, 200)

        self.assertEqual(WebhookMessage.objects.count(), 1)
        self.assertEqual(len(callbacks), 1)

        # A different delivery ID is a new message
        self.send_github({'a': 1}, delivery='other')
        self.assertEqual(WebhookMessage.objects.count(), 2)

    def test_standard_webhooks_receive(self):
        """A Standard Webhooks message is received and de-duplicated on webhook-id."""
        secret = self.secret('standard')
        body = b'{"type": "order.created"}'
        timestamp = str(int(time.time()))
        signature = StandardWebhooks().signature(secret, 'msg_1', timestamp, body)

        headers = {
            'webhook-id': 'msg_1',
            'webhook-timestamp': timestamp,
            'webhook-signature': f'v1,{signature}',
        }

        for _ in range(2):
            response = self.client.post(
                self.url('standard'),
                data=body,
                content_type='application/json',
                headers=headers,
            )
            self.assertEqual(response.status_code, 200)

        message = WebhookMessage.objects.get()
        self.assertEqual(message.delivery_id, 'msg_1')
        self.assertEqual(message.headers['Webhook-Signature'], MASK)

    def test_throttle(self):
        """The throttle hook is off by default, and limits each endpoint separately."""
        # Off by default: the cache is not touched
        with mock.patch(
            'rest_framework.throttling.SimpleRateThrottle.cache'
        ) as patched:
            response = self.client.post(
                self.url('handshake'), data={'a': 1}, content_type='application/json'
            )
            self.assertEqual(response.status_code, 200)
            patched.get.assert_not_called()

        set_global_setting('WEBHOOK_THROTTLE_RATE', '2/min')

        codes = [
            self.client.post(
                self.url('handshake'), data={'a': idx}, content_type='application/json'
            ).status_code
            for idx in range(3)
        ]
        self.assertEqual(codes, [200, 200, 429])

        response = self.client.post(
            self.url('handshake'), data={'a': 9}, content_type='application/json'
        )
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)

        # Another endpoint has its own allowance
        response = self.send_github({'a': 1})
        self.assertEqual(response.status_code, 200)

        # Unknown endpoints are rejected before the throttle
        response = self.client.post('/api/webhook/unknown/', data={})
        self.assertEqual(response.status_code, 404)

        set_global_setting('WEBHOOK_THROTTLE_RATE', '')

    def test_throttle_rate_validation(self):
        """Throttle rates are validated."""
        from django.core.exceptions import ValidationError

        from common.validators import validate_throttle_rate

        for rate in ['', '10/s', '120/min', '5 / hour', '1000/day']:
            validate_throttle_rate(rate)

        for rate in ['fast', '10', '/min', '10/week', '-1/min']:
            with self.assertRaises(ValidationError):
                validate_throttle_rate(rate)


class WebhookQueueTests(TestCase):
    """queue_message() hands messages to the background worker."""

    def test_always_offloaded(self):
        """Messages are queued for the worker, never processed inline - even if no worker is running."""
        from django_q.models import OrmQ

        import common.webhooks

        before = OrmQ.objects.count()

        with (
            mock.patch('InvenTree.status.is_worker_running', return_value=False),
            mock.patch('common.webhooks.process_message') as process,
        ):
            common.webhooks.queue_message('3fa85f64-5717-4562-b3fc-2c963f66afa6')

        process.assert_not_called()
        self.assertEqual(OrmQ.objects.count(), before + 1)

        task = OrmQ.objects.order_by('-pk').first()
        self.assertEqual(task.func(), 'common.tasks.process_webhook_message')
        self.assertEqual(task.group(), 'webhook')


class WebhookProcessingTests(WebhookTestMixin, TestCase):
    """Tests for processing of stored messages in the background worker."""

    def test_scheduled_tasks_registered(self):
        """Retry and cleanup tasks are registered with the background worker."""
        import common.tasks  # noqa: F401  (registers the scheduled tasks)
        from InvenTree.tasks import ScheduledTask, tasks

        registered = {
            f'{task.func.__module__}.{task.func.__name__}': (
                task.interval,
                task.minutes,
            )
            for task in tasks.task_list
        }

        self.assertEqual(
            registered.get('common.tasks.retry_webhook_messages'),
            (ScheduledTask.MINUTES, 5),
        )
        self.assertEqual(
            registered.get('common.tasks.delete_old_webhook_messages'),
            (ScheduledTask.DAILY, None),
        )

    def receive(self, data, delivery='d-1'):
        """Receive a GitHub style message and return it (without processing it)."""
        with self.captureOnCommitCallbacks(execute=False):
            response = self.send_github(data, delivery=delivery)

        self.assertEqual(response.status_code, 200)
        return WebhookMessage.objects.get(delivery_id=delivery)

    def test_queued_on_commit(self):
        """A received message is processed by the queued task."""
        with self.captureOnCommitCallbacks(execute=True):
            self.send_github({'value': 42})

        message = WebhookMessage.objects.get()
        self.assertEqual(message.status, WebhookMessage.Status.DONE)
        self.assertEqual(message.attempts, 1)
        self.assertIsNotNone(message.processed_at)
        self.assertEqual(len(self.plugin.processed), 1)
        self.assertEqual(self.plugin.processed[0]['data'], {'value': 42})

    def test_null_characters(self):
        """NUL characters (which PostgreSQL cannot store as text) do not break storage."""
        data = {'value': 'a\x00b', 'k\x00': 1}

        # The parsed body is not stored, but the plugin still gets the data
        with self.captureOnCommitCallbacks(execute=True):
            response = self.send_github(data, delivery='d-null\x00')

        self.assertEqual(response.status_code, 200)

        message = WebhookMessage.objects.get()
        self.assertIsNone(message.body)
        self.assertEqual(message.json(), data)
        self.assertEqual(message.delivery_id, 'd-null\\x00')
        self.assertEqual(message.status, WebhookMessage.Status.DONE)
        self.assertEqual(self.plugin.processed[0]['data'], data)

        # An error message with a NUL character is stored escaped
        failed = self.receive({'value': 2}, 'd-null-error')

        with mock.patch.object(
            self.plugin, 'process_webhook', side_effect=ValueError('bad\x00value')
        ):
            self.assertEqual(process_message(failed.pk), WebhookMessage.Status.FAILED)

        failed.refresh_from_db()
        self.assertEqual(failed.error, 'ValueError: bad\\x00value')

    def test_done_ignored_failed(self):
        """Return, WebhookIgnored and other exceptions set the status."""
        done = self.receive({'value': 1}, 'd-done')
        ignored = self.receive({'action': 'ignore'}, 'd-ignored')
        failed = self.receive({'action': 'fail'}, 'd-failed')

        self.assertEqual(process_message(done.pk), WebhookMessage.Status.DONE)
        self.assertEqual(process_message(ignored.pk), WebhookMessage.Status.IGNORED)
        self.assertEqual(process_message(failed.pk), WebhookMessage.Status.FAILED)

        failed.refresh_from_db()
        self.assertEqual(failed.attempts, 1)
        self.assertIn('Processing failed on request', failed.error)
        # Compare two stored values (independent of the USE_TZ setting)
        self.assertAlmostEqual(
            failed.next_attempt_at - failed.processed_at,
            timedelta(minutes=1),
            delta=timedelta(seconds=5),
        )

        # Done messages are not processed again
        self.assertIsNone(process_message(done.pk))
        self.assertEqual(len(self.plugin.processed), 1)

        # Unknown message
        self.assertIsNone(process_message('00000000-0000-0000-0000-000000000000'))

    @staticmethod
    def final_failures():
        """Error entries recorded for messages which will not be retried."""
        from error_report.models import Error

        return Error.objects.filter(kind='WebhookMessageFailed')

    def test_max_attempts(self):
        """No further retries are scheduled once max_attempts is reached."""
        endpoint = self.endpoints['shop']
        endpoint.set_secret('shop-secret')

        message = WebhookMessage.objects.create(
            endpoint=endpoint, raw_body=b'{"action": "fail"}', body={'action': 'fail'}
        )

        process_message(message.pk)
        message.refresh_from_db()
        self.assertEqual(message.status, WebhookMessage.Status.FAILED)
        self.assertIsNotNone(message.next_attempt_at)

        # A failure which will be retried is not reported as final
        self.assertEqual(self.final_failures().count(), 0)

        process_message(message.pk)
        message.refresh_from_db()
        self.assertEqual(message.attempts, 2)
        self.assertIsNone(message.next_attempt_at)

        # The last failure is reported once, with the message and its error
        failures = self.final_failures()
        self.assertEqual(failures.count(), 1)
        failure = failures.get()
        self.assertIn(str(message.pk), failure.info)
        self.assertIn('failed after 2 attempt(s)', failure.info)
        self.assertIn(message.error, failure.data)
        self.assertEqual(failure.path, f'plugin.{endpoint.plugin}.process_webhook')

    def test_retry_messages(self):
        """Due failures, stuck attempts and unprocessed messages are queued again."""
        failed = self.receive({'action': 'fail'}, 'd-failed')
        process_message(failed.pk)

        stuck = self.receive({'value': 2}, 'd-stuck')
        WebhookMessage.objects.filter(pk=stuck.pk).update(
            status=WebhookMessage.Status.PROCESSING,
            next_attempt_at=now() - timedelta(minutes=1),
        )

        waiting = self.receive({'value': 3}, 'd-waiting')
        WebhookMessage.objects.filter(pk=waiting.pk).update(
            received_at=now() - timedelta(minutes=10)
        )

        fresh = self.receive({'value': 4}, 'd-fresh')

        # The failed message is not yet due
        with mock.patch('common.webhooks.queue_message') as queued:
            retry_messages()

        queued_ids = {str(call.args[0]) for call in queued.call_args_list}
        self.assertEqual(queued_ids, {str(stuck.pk), str(waiting.pk)})

        stuck.refresh_from_db()
        self.assertEqual(stuck.status, WebhookMessage.Status.FAILED)
        self.assertIn('did not finish', stuck.error)

        # Once due, the failed message is queued too
        WebhookMessage.objects.filter(pk=failed.pk).update(
            next_attempt_at=now() - timedelta(seconds=1)
        )

        with mock.patch('common.webhooks.queue_message') as queued:
            retry_messages()

        queued_ids = {str(call.args[0]) for call in queued.call_args_list}
        self.assertIn(str(failed.pk), queued_ids)
        self.assertNotIn(str(fresh.pk), queued_ids)

    def test_lost_last_attempt(self):
        """A message whose last attempt was lost is not retried again - but can be replayed."""
        from common.webhooks import replay_message

        max_attempts = self.plugin.get_webhooks()['github'].max_attempts

        message = self.receive({'value': 1}, 'd-lost')
        WebhookMessage.objects.filter(pk=message.pk).update(
            status=WebhookMessage.Status.PROCESSING,
            attempts=max_attempts,
            next_attempt_at=now() - timedelta(minutes=1),
        )

        # The lost attempt is marked as failed, and the message is not processed again
        retry_messages()

        message.refresh_from_db()
        self.assertEqual(message.status, WebhookMessage.Status.FAILED)
        self.assertEqual(message.attempts, max_attempts)
        self.assertIsNone(message.next_attempt_at)
        self.assertEqual(self.plugin.processed, [])

        # The lost last attempt is reported as a final failure
        failure = self.final_failures().get()
        self.assertIn('worker stopped', failure.info)

        # ... and is not queued again (or reported again)
        with mock.patch('common.webhooks.queue_message') as queued:
            retry_messages()

        queued.assert_not_called()
        self.assertEqual(self.final_failures().count(), 1)

        # A replay still processes it
        with self.captureOnCommitCallbacks(execute=True):
            replay_message(message)

        message.refresh_from_db()
        self.assertEqual(message.status, WebhookMessage.Status.DONE)
        self.assertEqual(message.attempts, max_attempts + 1)

    def test_no_run_as_user(self):
        """With run_as_user='none', the endpoint user is never used."""
        user = get_user_model().objects.create_user(username='hook-none')
        github = self.endpoints['github']
        WebhookEndpoint.objects.filter(pk=github.pk).update(user=user)

        declared = self.plugin.get_webhooks()['github']
        no_user = dataclasses.replace(declared, run_as_user='none')

        message = self.receive({'value': 1}, 'd-none')

        # Declared with a user: the user is attributed
        self.assertEqual(message.user, user)

        with mock.patch.object(
            self.plugin, 'get_webhooks', return_value={'github': no_user}
        ):
            message = WebhookMessage.objects.get(pk=message.pk)
            self.assertIsNone(message.user)

            self.assertEqual(process_message(message.pk), WebhookMessage.Status.DONE)

        self.assertIsNone(self.plugin.processed[-1]['user'])

    def test_replay(self):
        """Replay queues a message again, whatever its status."""
        from common.webhooks import replay_message

        message = self.receive({'value': 1})
        process_message(message.pk)

        with self.captureOnCommitCallbacks(execute=True):
            replay_message(message)

        message.refresh_from_db()
        self.assertEqual(message.status, WebhookMessage.Status.DONE)
        self.assertEqual(message.attempts, 2)
        self.assertEqual(len(self.plugin.processed), 2)

    def test_required_user(self):
        """Messages wait for a run-as user when the webhook requires one."""
        endpoint = self.endpoints['needs-user']
        endpoint.set_secret('tok')

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse('api-webhook', kwargs={'endpoint': endpoint.endpoint_id}),
                data={'value': 1},
                content_type='application/json',
                headers={'X-Token': 'tok'},
            )

        self.assertEqual(response.status_code, 200)

        message = WebhookMessage.objects.get()
        self.assertEqual(message.status, WebhookMessage.Status.RECEIVED)
        self.assertEqual(message.attempts, 0)

        user = get_user_model().objects.create_user(username='hook-user')
        endpoint.user = user
        endpoint.save()

        self.assertEqual(process_message(message.pk), WebhookMessage.Status.DONE)
        self.assertEqual(self.plugin.processed[-1]['user'], 'hook-user')

        # An inactive run-as user fails processing
        user.is_active = False
        user.save()

        second = WebhookMessage.objects.create(
            endpoint=endpoint, raw_body=b'{}', body={}
        )
        self.assertEqual(process_message(second.pk), WebhookMessage.Status.FAILED)
        second.refresh_from_db()
        self.assertIn('inactive', second.error)

    def test_inactive_plugin_waits(self):
        """Messages for an inactive plugin stay received."""
        message = self.receive({'value': 1})

        with mock.patch.object(WebhookEndpoint, 'get_plugin', return_value=None):
            self.assertIsNone(process_message(message.pk))

        message.refresh_from_db()
        self.assertEqual(message.status, WebhookMessage.Status.RECEIVED)

    def test_disabled_waits(self):
        """Stored messages are not processed (or retried) while webhooks are switched off."""
        message = self.receive({'value': 1}, 'd-disabled')
        WebhookMessage.objects.filter(pk=message.pk).update(
            status=WebhookMessage.Status.RECEIVED,
            received_at=now() - timedelta(minutes=10),
        )

        set_global_setting('ENABLE_PLUGINS_WEBHOOK', False)

        self.assertIsNone(process_message(message.pk))

        with mock.patch('common.webhooks.queue_message') as queued:
            self.assertEqual(retry_messages(), 0)

        queued.assert_not_called()

        message.refresh_from_db()
        self.assertEqual(message.status, WebhookMessage.Status.RECEIVED)
        self.assertEqual(message.attempts, 0)

        # Once enabled again, the message is queued and processed
        set_global_setting('ENABLE_PLUGINS_WEBHOOK', True)

        with mock.patch('common.webhooks.queue_message') as queued:
            self.assertEqual(retry_messages(), 1)

        self.assertEqual(str(queued.call_args.args[0]), str(message.pk))
        self.assertEqual(process_message(message.pk), WebhookMessage.Status.DONE)

    def test_retention(self):
        """Messages older than WEBHOOK_RETENTION_DAYS are deleted."""
        endpoint = self.endpoints['github']

        for days in [0, 5, 11, 30]:
            WebhookMessage.objects.create(
                endpoint=endpoint,
                raw_body=b'{}',
                received_at=now() - timedelta(days=days),
            )

        # Default: 10 days
        self.assertEqual(delete_old_messages(), 2)
        self.assertEqual(WebhookMessage.objects.count(), 2)

        # 0 keeps everything
        WebhookMessage.objects.create(
            endpoint=endpoint, raw_body=b'{}', received_at=now() - timedelta(days=400)
        )
        set_global_setting('WEBHOOK_RETENTION_DAYS', 0)
        self.assertEqual(delete_old_messages(), 0)
        self.assertEqual(WebhookMessage.objects.count(), 3)

        # Batches
        set_global_setting('WEBHOOK_RETENTION_DAYS', 1)
        with mock.patch('common.webhooks.DELETE_BATCH_SIZE', 1):
            self.assertEqual(delete_old_messages(), 2)

        set_global_setting('WEBHOOK_RETENTION_DAYS', 10)


class WebhookSettingsTests(WebhookTestMixin, TestCase):
    """Tests for the global setting and audit log exclusion."""

    def test_disabled_mixin_reported(self):
        """With webhooks switched off, the plugin is listed as needing the setting."""
        from InvenTree.helpers import plugins_disabled_mixins

        set_global_setting('ENABLE_PLUGINS_WEBHOOK', False)

        entries = [
            entry
            for entry in plugins_disabled_mixins()
            if entry.get('plugin') == PLUGIN_SLUG
        ]

        self.assertTrue(
            any('ENABLE_PLUGINS_WEBHOOK' in json.dumps(entry) for entry in entries)
        )

    def test_activation_respects_setting(self):
        """The mixin only creates endpoints when webhooks are enabled (outside plugin testing)."""
        from plugin.base.webhook.mixins import WebhookMixin

        # Saving the setting reloads the registry (which re-creates endpoints in testing)
        set_global_setting('ENABLE_PLUGINS_WEBHOOK', False)
        WebhookEndpoint.objects.all().delete()

        plugins = [(PLUGIN_SLUG, self.plugin)]

        with override_settings(PLUGIN_TESTING=False, PLUGIN_TESTING_SETUP=False):
            WebhookMixin._activate_mixin(registry, plugins)
            self.assertEqual(WebhookEndpoint.objects.count(), 0)

            set_global_setting('ENABLE_PLUGINS_WEBHOOK', True)
            WebhookMixin._activate_mixin(registry, plugins)
            self.assertEqual(WebhookEndpoint.objects.count(), 6)

    def test_not_audited(self):
        """Webhook models are excluded from the audit log."""
        labels = {model._meta.label_lower for model in audited_models()}

        self.assertNotIn('common.webhookendpoint', labels)
        self.assertNotIn('common.webhookmessage', labels)


class WebhookAuditActorTests(WebhookTestMixin, InvenTreeAPITestCase):
    """Changes made while processing are attributed to the run-as user."""

    def test_actor(self):
        """Audit entries created by the handler name the run-as user."""
        from audit.models import AuditLogEntry
        from build.models import Build

        build_model_audited = Build in audited_models()

        endpoint = self.endpoints['github']
        endpoint.user = self.user
        endpoint.save()

        message = WebhookMessage.objects.create(
            endpoint=endpoint, raw_body=b'{}', body={}
        )

        from part.models import Part

        part = Part.objects.create(
            name='Webhook assembly', description='x', assembly=True
        )

        def handler(key, msg):
            Build.objects.create(
                part=part, quantity=1, reference='BO-9901', title='From webhook'
            )

        with mock.patch.object(self.plugin, 'process_webhook', side_effect=handler):
            self.assertEqual(process_message(message.pk), WebhookMessage.Status.DONE)

        if build_model_audited:
            build = Build.objects.get(reference='BO-9901')
            entry = AuditLogEntry.objects.get_for_object(build).first()
            self.assertIsNotNone(entry)
            self.assertEqual(entry.actor, self.user)


class WebhookApiTests(WebhookTestMixin, InvenTreeAPITestCase):
    """Tests for the /api/webhooks/ management API."""

    roles = ['admin.view', 'admin.change', 'admin.delete']

    def webhook_urls(self):
        """Return (method, url) for every webhook management action."""
        pk = self.endpoints['github'].pk
        detail = reverse('api-webhook-endpoint-detail', kwargs={'pk': pk})

        urls = [
            ('get', reverse('api-webhook-endpoint-list')),
            ('get', detail),
            ('patch', detail),
            ('get', reverse('api-webhook-message-list')),
        ]

        for name in ['reveal-secret', 'rotate-secret', 'set-secret', 'remove-secret']:
            urls.append((
                'post',
                reverse(f'api-webhook-endpoint-{name}', kwargs={'pk': pk}),
            ))

        return urls

    def test_permissions(self):
        """Every action requires a staff user with the admin role."""
        urls = self.webhook_urls()

        for method, url in urls:
            response = getattr(self.client, method)(url, {}, format='json')
            self.assertNotIn(response.status_code, [401, 403], f'{method} {url}')

        # Staff users without the admin role
        self.clearRoles()

        for method, url in urls:
            response = getattr(self.client, method)(url, {}, format='json')
            self.assertEqual(response.status_code, 403, f'{method} {url}')

        # Non-staff users with the admin role
        self.assignRole('admin.view')
        self.assignRole('admin.change')
        self.user.is_staff = False
        self.user.save()

        for method, url in urls:
            response = getattr(self.client, method)(url, {}, format='json')
            self.assertEqual(response.status_code, 403, f'{method} {url}')

        self.logout()

        for method, url in urls:
            response = getattr(self.client, method)(url, {}, format='json')
            self.assertEqual(response.status_code, 401, f'{method} {url}')

    def test_oauth2_scopes(self):
        """OAuth2 tokens need the staff scope as well as the admin role scope."""
        from oauth2_provider.models import AccessToken, Application
        from rest_framework.test import APIClient

        app = Application.objects.create(
            name='webhook-test',
            client_type=Application.CLIENT_CONFIDENTIAL,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris='https://example.com/callback',
        )

        list_url = reverse('api-webhook-endpoint-list')
        reveal_url = reverse(
            'api-webhook-endpoint-reveal-secret',
            kwargs={'pk': self.endpoints['github'].pk},
        )

        def request(scope, method, url):
            token = AccessToken.objects.create(
                user=self.user,
                application=app,
                token=f'token-{AccessToken.objects.count()}',
                expires=now() + timedelta(hours=1),
                scope=scope,
            )
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f'Bearer {token.token}')
            return getattr(client, method)(url, {}, format='json').status_code

        self.assertEqual(request('g:read a:staff r:view:admin', 'get', list_url), 200)
        self.assertEqual(
            request('g:write a:staff r:change:admin', 'post', reveal_url), 200
        )

        # Missing any one scope is denied (POST actions need 'change', as for sessions)
        for scope in ['g:read r:view:admin', 'g:read a:staff', 'a:staff r:view:admin']:
            self.assertEqual(request(scope, 'get', list_url), 403, scope)

        for scope in [
            'g:write r:change:admin',
            'g:write a:staff',
            'g:write a:staff r:add:admin',
            'g:read a:staff r:view:admin',
        ]:
            self.assertEqual(request(scope, 'post', reveal_url), 403, scope)

        # Scopes do not grant more than the user has
        self.user.is_staff = False
        self.user.save()
        self.assertEqual(request('g:read a:staff r:view:admin', 'get', list_url), 403)

    def test_form_metadata(self):
        """OPTIONS provides the fields for the edit and set-secret forms in the UI.

        The UI reads the fields of a PATCH form from the 'PUT' action, and reports
        a missing action as "permission denied".
        """
        pk = self.endpoints['shop'].pk

        url = reverse('api-webhook-endpoint-detail', kwargs={'pk': pk})
        actions = self.options(url, expected_code=200).data['actions']
        self.assertIn('PUT', actions)

        for field in ['name', 'active', 'user']:
            self.assertFalse(actions['PUT'][field].get('read_only', False))

        url = reverse('api-webhook-endpoint-set-secret', kwargs={'pk': pk})
        actions = self.options(url, expected_code=200).data['actions']
        self.assertEqual(list(actions['POST'].keys()), ['secret'])

    def test_endpoint_list(self):
        """Endpoints are listed without secrets."""
        url = reverse('api-webhook-endpoint-list')

        data = self.get(url, {'plugin': PLUGIN_SLUG}).data
        self.assertEqual(len(data), 6)

        for item in data:
            self.assertNotIn('secrets', item)
            self.assertNotIn(self.secret('github'), json.dumps(item))

        by_key = {item['key']: item for item in data}

        self.assertTrue(by_key['github']['declared'])
        self.assertTrue(by_key['github']['verified'])
        self.assertFalse(by_key['handshake']['verified'])
        self.assertEqual(by_key['shop']['secret_mode'], 'external')
        self.assertEqual(by_key['shop']['secret_count'], 0)
        self.assertEqual(by_key['needs-user']['run_as_user'], 'required')
        self.assertIn('/api/webhook/', by_key['github']['url'])

        detail = self.get(
            reverse(
                'api-webhook-endpoint-detail', kwargs={'pk': by_key['github']['pk']}
            )
        ).data
        self.assertNotIn('secrets', detail)

        # Endpoints cannot be created or deleted
        self.post(url, {'plugin': 'x', 'key': 'y'}, expected_code=405)
        self.delete(
            reverse(
                'api-webhook-endpoint-detail', kwargs={'pk': by_key['github']['pk']}
            ),
            expected_code=405,
        )

    def test_patch(self):
        """Name and active can be changed; plugin and key cannot."""
        endpoint = self.endpoints['github']
        url = reverse('api-webhook-endpoint-detail', kwargs={'pk': endpoint.pk})

        data = self.patch(
            url, {'name': 'Renamed', 'active': False, 'plugin': 'other', 'key': 'other'}
        ).data

        self.assertEqual(data['name'], 'Renamed')
        self.assertFalse(data['active'])

        endpoint.refresh_from_db()
        self.assertEqual(endpoint.plugin, PLUGIN_SLUG)
        self.assertEqual(endpoint.key, 'github')

    def test_run_as_user(self):
        """Only staff can set the run-as user, and only a superuser can choose a superuser."""
        User = get_user_model()
        worker = User.objects.create_user(username='worker')
        admin = User.objects.create_user(username='boss', is_superuser=True)
        inactive = User.objects.create_user(username='gone', is_active=False)

        endpoint = self.endpoints['github']
        url = reverse('api-webhook-endpoint-detail', kwargs={'pk': endpoint.pk})

        # Staff (not superuser) can choose a normal user
        self.patch(url, {'user': worker.pk})
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.user, worker)

        # ... but not a superuser, or an inactive user
        self.patch(url, {'user': admin.pk}, expected_code=403)
        self.patch(url, {'user': inactive.pk}, expected_code=400)

        # A superuser can choose a superuser
        self.user.is_superuser = True
        self.user.save()
        self.patch(url, {'user': admin.pk})
        self.user.is_superuser = False
        self.user.save()

        # Non-staff users cannot edit endpoints at all
        self.user.is_staff = False
        self.user.save()
        self.patch(url, {'user': None}, expected_code=403)
        self.patch(url, {'name': 'Not editable'}, expected_code=403)

    def test_secret_actions(self):
        """Secrets only appear in the responses of the secret actions."""
        endpoint = self.endpoints['github']
        original = self.secret('github')

        def action(name, data=None, code=200):
            url = reverse(f'api-webhook-endpoint-{name}', kwargs={'pk': endpoint.pk})
            return self.post(url, data or {}, expected_code=code)

        # Reveal
        self.assertEqual(action('reveal-secret').data['secrets'], [original])

        # Rotate keeps the old secret valid
        new = action('rotate-secret').data['secrets'][0]
        self.assertNotEqual(new, original)
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.secrets, [original, new])

        response = self.send_github({'a': 1}, secret=original)
        self.assertEqual(response.status_code, 200)
        response = self.send_github({'a': 2}, delivery='d-2', secret=new)
        self.assertEqual(response.status_code, 200)

        # Remove the old secret
        action('remove-secret', {'secret': original})
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.secrets, [new])
        response = self.send_github({'a': 3}, delivery='d-3', secret=original)
        self.assertEqual(response.status_code, 401)

        # Cannot remove the last secret, or an unknown one
        action('remove-secret', {'secret': new}, code=400)
        action('remove-secret', {'secret': 'unknown'}, code=400)

        # Set an external secret
        shop = self.endpoints['shop']
        url = reverse('api-webhook-endpoint-set-secret', kwargs={'pk': shop.pk})
        data = self.post(url, {'secret': 'from-the-shop'}, expected_code=200).data
        self.assertEqual(data['secret_count'], 1)
        shop.refresh_from_db()
        self.assertEqual(shop.secrets, ['from-the-shop'])

        # Non-staff users cannot use secret actions, even with the admin role
        self.user.is_staff = False
        self.user.save()

        for name in ['reveal-secret', 'rotate-secret']:
            action(name, code=403)

        action('set-secret', {'secret': 'x'}, code=403)
        action('remove-secret', {'secret': new}, code=403)

    def test_messages(self):
        """Message list, detail, replay and delete."""
        with self.captureOnCommitCallbacks(execute=True):
            self.send_github({'action': 'fail'}, delivery='d-fail')
            self.send_github({'value': 1}, delivery='d-ok')

        url = reverse('api-webhook-message-list')

        data = self.get(url).data
        self.assertEqual(len(data), 2)
        self.assertNotIn('raw_body', data[0])
        self.assertNotIn('headers', data[0])

        failed = self.get(url, {'status': 'failed'}).data
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]['plugin'], PLUGIN_SLUG)
        self.assertEqual(failed[0]['key'], 'github')

        self.assertEqual(len(self.get(url, {'plugin': PLUGIN_SLUG}).data), 2)
        self.assertEqual(len(self.get(url, {'plugin': 'other'}).data), 0)

        detail_url = reverse(
            'api-webhook-message-detail', kwargs={'pk': failed[0]['pk']}
        )
        detail = self.get(detail_url).data

        self.assertEqual(detail['body'], {'action': 'fail'})
        self.assertEqual(json.loads(detail['text']), {'action': 'fail'})
        self.assertEqual(detail['headers']['X-Hub-Signature-256'], MASK)

        # Replay
        replay_url = reverse(
            'api-webhook-message-replay', kwargs={'pk': failed[0]['pk']}
        )

        # (the API test helper runs on-commit callbacks itself)
        data = self.post(replay_url, expected_code=200).data

        self.assertEqual(data['status'], WebhookMessage.Status.RECEIVED)
        message = WebhookMessage.objects.get(pk=failed[0]['pk'])
        self.assertEqual(message.attempts, 2)

        # Replay needs admin.change
        self.clearRoles()
        self.assignRole('admin.view')
        self.post(replay_url, expected_code=403)
        self.delete(detail_url, expected_code=403)

        self.assignRole('admin.delete')
        self.delete(detail_url, expected_code=204)
        self.assertEqual(WebhookMessage.objects.count(), 1)
