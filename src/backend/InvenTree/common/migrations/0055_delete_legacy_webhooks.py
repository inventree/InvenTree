"""Delete all existing webhook endpoints and messages.

Webhook support was reworked into a plugin mixin (WebhookMixin), which declares
its own endpoints. Endpoints created by the previous implementation have no
handler, so they are removed.

This is a breaking change - however is considered low risk scope,
because the current webhooks implementation does not function.

"""

from django.db import migrations


def delete_webhooks(apps, schema_editor):
    """Delete all webhook messages and endpoints."""
    WebhookMessage = apps.get_model('common', 'WebhookMessage')
    WebhookEndpoint = apps.get_model('common', 'WebhookEndpoint')

    messages = WebhookMessage.objects.all().delete()[0]
    endpoints = WebhookEndpoint.objects.all().delete()[0]

    if messages or endpoints:
        print(
            f'\ncommon.0055: Deleted {endpoints} legacy webhook endpoints and {messages} messages'
        )


class Migration(migrations.Migration):
    """Delete legacy webhook data."""

    dependencies = [('common', '0054_upload_size_validator')]

    operations = [
        migrations.RunPython(delete_webhooks, reverse_code=migrations.RunPython.noop)
    ]
