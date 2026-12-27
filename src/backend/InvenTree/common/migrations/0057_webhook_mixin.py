"""Rework webhook endpoints and messages for the WebhookMixin plugin mixin."""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import common.models


class Migration(migrations.Migration):
    """Schema changes for plugin-owned webhooks."""

    dependencies = [
        ('common', '0056_delete_legacy_webhooks'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # WebhookEndpoint
        migrations.AlterModelOptions(
            name='webhookendpoint',
            options={
                'verbose_name': 'Webhook Endpoint',
                'verbose_name_plural': 'Webhook Endpoints',
            },
        ),
        migrations.RemoveField(model_name='webhookendpoint', name='token'),
        migrations.RemoveField(model_name='webhookendpoint', name='secret'),
        migrations.AlterField(
            model_name='webhookendpoint',
            name='endpoint_id',
            field=models.CharField(
                default=common.models.generate_webhook_endpoint_id,
                editable=False,
                help_text='Endpoint at which this webhook is received',
                max_length=64,
                unique=True,
                verbose_name='Endpoint',
            ),
        ),
        migrations.AlterField(
            model_name='webhookendpoint',
            name='name',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Name for this webhook',
                max_length=255,
                verbose_name='Name',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='webhookendpoint',
            name='plugin',
            field=models.CharField(
                db_index=True,
                default='',
                editable=False,
                help_text='Plugin which receives messages for this webhook',
                max_length=255,
                verbose_name='Plugin',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='webhookendpoint',
            name='key',
            field=models.CharField(
                default='',
                editable=False,
                help_text='Key of this webhook within the plugin',
                max_length=100,
                verbose_name='Key',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='webhookendpoint',
            name='secrets',
            field=models.JSONField(
                blank=True,
                default=list,
                help_text='Shared secrets used to verify incoming messages',
                verbose_name='Secrets',
            ),
        ),
        migrations.AlterField(
            model_name='webhookendpoint',
            name='user',
            field=models.ForeignKey(
                blank=True,
                help_text='User which processing of messages is attributed to',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='+',
                to=settings.AUTH_USER_MODEL,
                verbose_name='User',
            ),
        ),
        migrations.AddField(
            model_name='webhookendpoint',
            name='created',
            field=models.DateTimeField(
                auto_now_add=True,
                default=django.utils.timezone.now,
                verbose_name='Created',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='webhookendpoint',
            name='last_received',
            field=models.DateTimeField(
                blank=True,
                editable=False,
                help_text='Date and time the last message was received',
                null=True,
                verbose_name='Last Received',
            ),
        ),
        migrations.AddConstraint(
            model_name='webhookendpoint',
            constraint=models.UniqueConstraint(
                fields=('plugin', 'key'), name='unique_webhook_plugin_key'
            ),
        ),
        # WebhookMessage
        migrations.AlterModelOptions(
            name='webhookmessage',
            options={
                'verbose_name': 'Webhook Message',
                'verbose_name_plural': 'Webhook Messages',
            },
        ),
        migrations.RemoveField(model_name='webhookmessage', name='header'),
        migrations.RemoveField(model_name='webhookmessage', name='worked_on'),
        migrations.AlterField(
            model_name='webhookmessage',
            name='endpoint',
            field=models.ForeignKey(
                help_text='Endpoint on which this message was received',
                on_delete=django.db.models.deletion.CASCADE,
                related_name='messages',
                to='common.webhookendpoint',
                verbose_name='Endpoint',
            ),
        ),
        migrations.AlterField(
            model_name='webhookmessage',
            name='host',
            field=models.CharField(
                blank=True,
                editable=False,
                help_text='Host from which this message was received',
                max_length=255,
                verbose_name='Host',
            ),
        ),
        migrations.AlterField(
            model_name='webhookmessage',
            name='body',
            field=models.JSONField(
                blank=True,
                editable=False,
                help_text='Parsed body of this message',
                null=True,
                verbose_name='Body',
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='delivery_id',
            field=models.CharField(
                blank=True,
                editable=False,
                help_text='Unique delivery identifier provided by the sender',
                max_length=255,
                null=True,
                verbose_name='Delivery ID',
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='method',
            field=models.CharField(
                default='POST', editable=False, max_length=10, verbose_name='Method'
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='content_type',
            field=models.CharField(
                blank=True,
                default='',
                editable=False,
                max_length=255,
                verbose_name='Content Type',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='headers',
            field=models.JSONField(
                blank=True,
                default=dict,
                editable=False,
                help_text='Headers of this message',
                verbose_name='Headers',
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='raw_body',
            field=models.BinaryField(
                blank=True,
                default=b'',
                editable=False,
                help_text='Body of this message, exactly as received',
                verbose_name='Raw Body',
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='status',
            field=models.CharField(
                choices=[
                    ('received', 'Received'),
                    ('processing', 'Processing'),
                    ('done', 'Done'),
                    ('ignored', 'Ignored'),
                    ('failed', 'Failed'),
                ],
                db_index=True,
                default='received',
                help_text='Processing status of this message',
                max_length=20,
                verbose_name='Status',
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='attempts',
            field=models.PositiveIntegerField(
                default=0,
                help_text='Number of processing attempts',
                verbose_name='Attempts',
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='error',
            field=models.TextField(
                blank=True,
                default='',
                help_text='Error from the last failed processing attempt',
                verbose_name='Error',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='received_at',
            field=models.DateTimeField(
                db_index=True,
                default=django.utils.timezone.now,
                verbose_name='Received',
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='processed_at',
            field=models.DateTimeField(
                blank=True, null=True, verbose_name='Processed'
            ),
        ),
        migrations.AddField(
            model_name='webhookmessage',
            name='next_attempt_at',
            field=models.DateTimeField(
                blank=True, db_index=True, null=True, verbose_name='Next Attempt'
            ),
        ),
        migrations.AddConstraint(
            model_name='webhookmessage',
            constraint=models.UniqueConstraint(
                fields=('endpoint', 'delivery_id'), name='unique_webhook_delivery'
            ),
        ),
    ]
