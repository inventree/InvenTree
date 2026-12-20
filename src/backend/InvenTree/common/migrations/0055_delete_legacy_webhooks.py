"""Delete all existing webhook endpoints and messages.

Webhook support was reworked into a plugin mixin (WebhookMixin), which declares
its own endpoints. Endpoints created by the previous implementation have no
handler, so they are removed.

This is a breaking change - however is considered low risk scope,
because the current webhooks implementation does not function.

"""

from django.db import migrations

import structlog

logger = structlog.get_logger('inventree')

MIGRATION_GUIDE = 'https://docs.inventree.org/en/latest/plugins/mixins/webhook/#migrating-from-legacy-webhooks'


def delete_webhooks(apps, schema_editor):
    """Delete all webhook messages and endpoints."""
    WebhookMessage = apps.get_model('common', 'WebhookMessage')
    WebhookEndpoint = apps.get_model('common', 'WebhookEndpoint')

    # Count before deleting: delete() also counts cascaded rows
    messages = WebhookMessage.objects.count()
    endpoints = WebhookEndpoint.objects.count()

    WebhookMessage.objects.all().delete()
    WebhookEndpoint.objects.all().delete()

    if messages or endpoints:
        message = (
            f'common.0055: Deleted {endpoints} legacy webhook endpoint(s) and '
            f'{messages} message(s). Webhooks are now provided by plugins (WebhookMixin), '
            'and the old /api/webhook/<endpoint_id>/ URLs no longer work: reconfigure '
            'each sending service with the URL and secret of the new endpoint. '
            f'See {MIGRATION_GUIDE}'
        )

        # Printed so that it is visible during 'invoke update', and logged for the server log
        print(f'\n{message}')
        logger.warning(message)


class Migration(migrations.Migration):
    """Delete legacy webhook data."""

    dependencies = [('common', '0054_upload_size_validator')]

    operations = [
        migrations.RunPython(delete_webhooks, reverse_code=migrations.RunPython.noop)
    ]
