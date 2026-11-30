"""Tests for the custom email backend and models."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.test.utils import override_settings
from django.urls import reverse

import httpx
import mailkube
import mailkube_django
from anymail.backends.test import EmailBackend as AnymailTestBackend
from anymail.inbound import AnymailInboundMessage
from anymail.signals import AnymailInboundEvent, AnymailTrackingEvent, inbound, tracking
from mailkube.webhooks import sign

from common.models import HEADER_MSG_ID, EmailMessage, Priority
from common.settings import set_global_setting
from InvenTree.backends import InvenTreeMailLoggingBackend
from InvenTree.config import CONFIG_LOOKUPS
from InvenTree.helpers_email import send_email
from InvenTree.unit_test import InvenTreeAPITestCase


class ExternalAnymailBackend(AnymailTestBackend):
    """Anymail backend that lives outside the anymail package."""


MAILKUBE_ID = '56761188-7520-42d8-8898-ff6fc54ce618'


@contextmanager
def fake_mailkube_api(status=200, body=None):
    """Answer Mailkube API calls locally and record each request.

    Yields:
        The list of requests made, in order.
    """
    requests = []

    def handle_request(transport, request):
        requests.append(request)
        return httpx.Response(
            status,
            json=body or {'id': MAILKUBE_ID, 'message_id': f'<{MAILKUBE_ID}@test>'},
        )

    with mock.patch.object(httpx.HTTPTransport, 'handle_request', handle_request):
        yield requests


def post_mailkube_event(client, email_id=MAILKUBE_ID, secret='test-webhook-secret'):
    """Post a signed Mailkube email.delivered event to the tracking webhook."""
    now = datetime.now(UTC).isoformat()
    body = json.dumps({
        'type': 'email.delivered',
        'created_at': now,
        'data': {
            'email_id': email_id,
            'created_at': now,
            'domain': 'example.org',
            'subject': 'test sub',
            'to': ['to@example.org'],
            'from': 'from@example.org',
            'delivery': {'recipient': 'to@example.org', 'timestamp': now},
        },
    })
    return client.post(
        reverse('mailkube_tracking_webhook'),
        body,
        content_type='application/json',
        headers={
            'X-Webhook-Id': 'test-webhook-id',
            'X-Webhook-Ts': now,
            'X-Webhook-Sig': sign('test-webhook-id', now, body, secret),
        },
    )


class EmailTests(InvenTreeAPITestCase):
    """Unit tests for the custom email backend and models."""

    superuser = True
    fixtures = ['users']

    def _mail_test(self):
        self.assertEqual(len(mail.outbox), 0)

        mail.send_mail(
            'test sub',
            'test msg',
            'from@example.org',
            ['to@example.org'],
            html_message='<p>test html msg</p>',
        )

        self.assertEqual(len(mail.outbox), 1)

    def test_email_send_dummy(self):
        """Test that normal django send_mail still works."""
        self._mail_test()

    def test_email_send(self):
        """Test the custom send_email command."""
        resp = send_email(
            subject='test sub',
            body='test msg',
            recipients='to@example.org',
            prio=Priority.VERY_HIGH,
            headers={'X-My-Header': 'my value'},
        )
        self.assertTrue(resp[0])

    # This is needed because django overrides the mail backend during tests
    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    )
    def test_email_send_custom(self):
        """Theat that normal django send_mail still works."""
        self._mail_test()

        # Check using contexts
        with mail.get_connection() as connection:
            message = mail.EmailMessage(
                subject='test sub',
                body='test msg',
                to=['to@example.org'],
                connection=connection,
                headers={'X-My-Header': 'my value'},
            )
            message.send()

        self.assertEqual(len(mail.outbox), 2)

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='anymail.backends.test.EmailBackend',
    )
    def test_email_send_anymail(self):
        """Theat that normal django send_mail still works with anymal."""
        self._mail_test()

        send_email(
            subject='test sub',
            body='test msg',
            recipients=['to@example.org'],
            prio=Priority.VERY_HIGH,
            headers={'X-My-Header': 'my value'},
        )

        self.assertEqual(len(mail.outbox), 2)
        response = self.get(reverse('api-email-list'), expected_code=200)
        self.assertEqual(len(response.data), 2)
        """
        self.assertEqual(response.data[1]['priority'], Priority.VERY_HIGH)
        headers = response.data[1]['headers']
        self.assertIn('X-My-Header', headers)
        self.assertEqual(headers['X-My-Header'], 'my value')
        """

    def test_backend_detects_anymail(self):
        """Test that Anymail backends are detected by class, wherever they live."""
        for backend, expected in (
            ('anymail.backends.test.EmailBackend', True),
            ('common.test_emails.ExternalAnymailBackend', True),
            ('django.core.mail.backends.locmem.EmailBackend', False),
        ):
            with self.subTest(backend=backend):
                with self.settings(INTERNAL_EMAIL_BACKEND=backend):
                    self.assertEqual(InvenTreeMailLoggingBackend().is_anymail, expected)

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='common.test_emails.ExternalAnymailBackend',
    )
    def test_email_send_anymail_external(self):
        """Test that an Anymail backend from another package gets the Anymail handling."""
        send_email(subject='test sub', body='test msg', recipients=['to@example.org'])

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertNotIn(HEADER_MSG_ID, message.extra_headers)

        msg = EmailMessage.objects.get()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.SENT)
        self.assertEqual(msg.message_id_key, str(message.anymail_status.message_id))

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    )
    def test_email_send_keeps_message_id(self):
        """Test that other backends keep the Message-ID InvenTree stamped."""
        send_email(subject='test sub', body='test msg', recipients=['to@example.org'])

        self.assertEqual(len(mail.outbox), 1)
        message_id = mail.outbox[0].extra_headers[HEADER_MSG_ID]

        msg = EmailMessage.objects.get()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.SENT)
        self.assertEqual(msg.message_id_key, message_id)

    def test_anymail_settings_always_loaded(self):
        """Test that the Anymail settings are read whatever the backend."""
        self.assertIn('INVENTREE_ANYMAIL', CONFIG_LOOKUPS)
        self.assertIsInstance(settings.ANYMAIL, dict)

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='mailkube_django.anymail_backend.EmailBackend',
        ANYMAIL={'MAILKUBE_API_KEY': 'test-api-key'},
    )
    def test_email_send_mailkube(self):
        """Test sending through the Mailkube backend."""
        with fake_mailkube_api() as requests:
            send_email(
                subject='test sub',
                body='test msg',
                recipients=['to@example.org'],
                from_email='from@example.org',
                html_message='<p>test html msg</p>',
                prio=Priority.VERY_HIGH,
                headers={'X-My-Header': 'my value'},
            )

        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(str(request.url), 'https://api.mailkube.com/mta/v1/emails')
        self.assertEqual(request.headers['Authorization'], 'Bearer test-api-key')
        self.assertEqual(
            request.headers['User-Agent'],
            f'mailkube-python/{mailkube.__version__} mailkube-django/{mailkube_django.__version__}',
        )

        payload = json.loads(request.content)
        self.assertEqual(payload['from'], 'from@example.org')
        self.assertEqual(payload['to'], ['to@example.org'])
        self.assertEqual(payload['subject'], 'test sub')
        self.assertEqual(payload['text'], 'test msg')
        self.assertEqual(payload['html'], '<p>test html msg</p>')
        self.assertEqual(payload['headers']['X-My-Header'], 'my value')
        self.assertIn('X-Priority', payload['headers'])
        self.assertIn('X-InvenTree-MsgId-1', payload['headers'])
        self.assertNotIn(HEADER_MSG_ID, payload['headers'])

        msg = EmailMessage.objects.get()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.SENT)
        self.assertEqual(msg.message_id_key, MAILKUBE_ID)

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='mailkube_django.anymail_backend.EmailBackend',
        ANYMAIL={'MAILKUBE_API_KEY': 'test-api-key'},
    )
    def test_email_send_mailkube_error(self):
        """Test that a Mailkube API error marks the email as failed."""
        error = {'name': 'validation_error', 'message': 'Invalid sender'}
        with (
            fake_mailkube_api(status=422, body=error),
            self.assertRaises(ValidationError),
        ):
            self._mail_test()

        msg = EmailMessage.objects.get()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.FAILED)
        self.assertIn('Invalid sender', msg.error_message)

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    )
    def test_email_api(self):
        """Test that the email api endpoints work."""
        self.post(
            reverse('api-email-test'), {'email': 'test@example.org'}, expected_code=200
        )

        response = self.get(reverse('api-email-list'), expected_code=200)
        self.assertIn('subject', response.data[0])
        self.assertIn('message_id_key', response.data[0])

        response1 = self.get(
            reverse('api-email-detail', kwargs={'pk': response.data[0]['pk']}),
            expected_code=200,
        )
        self.assertIn('subject', response1.data)
        self.assertIn('message_id_key', response1.data)

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='InvenTree.backends.InvenTreeErrorMailBackend',
    )
    def test_backend_error_handling(self):
        """Test that the custom email backend handles errors correctly."""
        with self.assertRaises(ValidationError):
            self._mail_test()

        # There should be an error logged on the message
        msg = EmailMessage.objects.first()
        assert msg is not None
        self.assertEqual(msg.status, EmailMessage.EmailStatus.FAILED)
        self.assertEqual(msg.error_message, 'Test error sending email')

    def test_email_model_delete(self):
        """Test that the email model does not allow deletion if disabled."""
        set_global_setting('INVENTREE_PROTECT_EMAIL_LOG', True)
        EmailMessage.objects.create(
            subject='test sub', body='test msg', to='abc@example.org', priority=3
        )

        with self.assertRaises(ValidationError):
            EmailMessage.objects.all().delete()

        msg = EmailMessage.objects.create(
            subject='test sub', body='test msg', to='abc@example.org', priority=3
        )

        with self.assertRaises(ValidationError):
            msg.delete()

        # Should still work without the protection
        self.assertEqual(EmailMessage.objects.count(), 2)
        set_global_setting('INVENTREE_PROTECT_EMAIL_LOG', False)
        msg.delete()

        # Check that the message was deleted
        self.assertEqual(EmailMessage.objects.count(), 1)


class EmailEventsTests(TestCase):
    """Unit tests for anymail events."""

    def do_send(self, event_type, status):
        """Helper to simulate an email event."""
        # Create email message in db
        msg_key = 'test-message-id' + event_type
        EmailMessage.objects.create(
            subject='test sub',
            body='test msg',
            to=['to@example.com'],
            message_id_key=msg_key,
            priority=Priority.NORMAL,
        )

        # Create a test event
        event = AnymailTrackingEvent(
            event_type=event_type,
            esp_event={'sample': 'data'},
            recipient='to@example.com',
            message_id=msg_key,
        )
        tracking.send(sender=object(), event=event, esp_name='TestESP')

        msg = EmailMessage.objects.filter(
            to=['to@example.com'], message_id_key=msg_key, status=status
        )
        self.assertTrue(msg.exists())
        return msg

    def test_unknown_mail(self):
        """Test that unknown mail is ignored."""
        event = AnymailTrackingEvent(
            event_type='delivered',
            recipient='to@example.com',
            message_id='test-message-id',
        )
        rslt = tracking.send(sender=object(), event=event, esp_name='TestESP')

        self.assertFalse(rslt[0][1])
        self.assertEqual(EmailMessage.objects.all().count(), 0)

    def test_unknown_event(self):
        """Test the unknown event."""
        msg = self.do_send(event_type='unknown', status=None)
        self.assertEqual(msg[0].error_message, "{'sample': 'data'}")

    def test_delivered_event(self):
        """Test the delivered event."""
        self.do_send(event_type='delivered', status=EmailMessage.EmailStatus.DELIVERED)

    def test_opened_event(self):
        """Test the opened event."""
        self.do_send(event_type='opened', status=EmailMessage.EmailStatus.READ)

    def test_clicked_event(self):
        """Test the clicked event."""
        self.do_send(event_type='clicked', status=EmailMessage.EmailStatus.CONFIRMED)

    def test_send_event(self):
        """Test the send event."""
        self.do_send(event_type='sent', status=EmailMessage.EmailStatus.SENT)

    def test_queued_event(self):
        """Test the queued event."""
        msg = self.do_send(event_type='queued', status=None)
        self.assertEqual(msg[0].error_message, None)

    def test_bounced_event(self):
        """Test the bounced event."""
        msg = self.do_send(event_type='bounced', status=EmailMessage.EmailStatus.FAILED)

        self.assertEqual(msg[0].status, EmailMessage.EmailStatus.FAILED)
        self.assertEqual(msg[0].error_code, 'bounced')
        self.assertEqual(msg[0].error_message, "{'sample': 'data'}")

    def test_complained_event(self):
        """Test the complained event."""
        msg = self.do_send(
            event_type='complained', status=EmailMessage.EmailStatus.FAILED
        )

        self.assertEqual(msg[0].error_code, 'complained')
        self.assertEqual(msg[0].error_message, "{'sample': 'data'}")

    def test_inbound_event(self):
        """Test the inbound event."""
        # Create a test inbound event
        message = AnymailInboundMessage.construct(
            from_email='user@example.com',
            to='comments@example.net',
            subject='subject',
            text='text body',
            html='html <s>body</s>',
        )
        event = AnymailInboundEvent(message=message, event_type='inbound')
        inbound.send(sender=object(), event=event, esp_name='TestESP')

        # Check that the email was saved
        msg = EmailMessage.objects.filter(to=['comments@example.net']).first()
        assert msg is not None
        self.assertEqual(EmailMessage.objects.count(), 1)
        self.assertEqual(msg.status, EmailMessage.EmailStatus.READ)
        self.assertEqual(msg.direction, EmailMessage.EmailDirection.INBOUND)
        self.assertEqual(msg.body, 'text body')


@override_settings(
    SITE_URL='http://testserver',
    CSRF_TRUSTED_ORIGINS=['http://testserver'],
    ANYMAIL={'MAILKUBE_WEBHOOK_SECRET': 'test-webhook-secret'},
)
class MailkubeTrackingTests(TestCase):
    """Mailkube delivery events through the tracking webhook."""

    def create_message(self):
        """Create a sent email with the Mailkube id."""
        return EmailMessage.objects.create(
            subject='test sub',
            body='test msg',
            to=['to@example.org'],
            message_id_key=MAILKUBE_ID,
            priority=Priority.NORMAL,
            status=EmailMessage.EmailStatus.SENT,
        )

    @override_settings(ANYMAIL={})
    def test_mailkube_registration_probe(self):
        """Test that Mailkube's registration check is answered before a secret is set."""
        response = self.client.get(
            reverse('mailkube_tracking_webhook'),
            {'hub.mode': 'subscribe', 'hub.challenge': 'probe-token'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'probe-token')

    def test_mailkube_delivered_event(self):
        """Test that a signed delivery event marks the email as delivered."""
        msg = self.create_message()

        response = post_mailkube_event(self.client)

        self.assertEqual(response.status_code, 200)
        msg.refresh_from_db()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.DELIVERED)

    def test_mailkube_event_bad_signature(self):
        """Test that an event signed with another secret is refused."""
        msg = self.create_message()

        response = post_mailkube_event(self.client, secret='other-webhook-secret')

        self.assertEqual(response.status_code, 400)
        msg.refresh_from_db()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.SENT)

    @override_settings(
        EMAIL_BACKEND='InvenTree.backends.InvenTreeMailLoggingBackend',
        INTERNAL_EMAIL_BACKEND='mailkube_django.anymail_backend.EmailBackend',
        ANYMAIL={
            'MAILKUBE_API_KEY': 'test-api-key',
            'MAILKUBE_WEBHOOK_SECRET': 'test-webhook-secret',
        },
    )
    def test_mailkube_send_then_track(self):
        """Test that the id stored at send time is the one Mailkube events carry."""
        with fake_mailkube_api():
            send_email(
                subject='test sub',
                body='test msg',
                recipients=['to@example.org'],
                from_email='from@example.org',
            )

        msg = EmailMessage.objects.get()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.SENT)

        response = post_mailkube_event(self.client, email_id=msg.message_id_key)

        self.assertEqual(response.status_code, 200)
        msg.refresh_from_db()
        self.assertEqual(msg.status, EmailMessage.EmailStatus.DELIVERED)
