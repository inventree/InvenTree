---
title: Email Configured
---

## Email Settings

InvenTree can be configured to send emails to users, for various purposes.

To enable this, email configuration settings must be supplied to the InvenTree [configuration options](../start/config.md#email-settings).

!!! info "Functionality might be degraded"
    Multiple functions of InvenTree require functioning email delivery, including *Password Reset*, *Notifications*, *Update Infos*

### Outgoing

Mail can be delivered through various ESPs and SMTP. You can only configure one delivery method at a time.

### Incoming

Mail can be received though various ESPs, POP3 and IMAP.

When using POP3/IMAP InvenTree removes email that were processed. This is to prevent duplicate processing of the same email. You can specify a archive folder, that mails should be moved to after processing. This is useful for retaining manual access.

### Supported ESPs

InvenTree uses django-anymail to support various ESPs. A full list of supported ESPs can be found in [their docs](https://anymail.dev/en/stable/esps/).

Most popular providers are supported:

- Amazon SES
- Brevo (EU)
- Postal (Self hosted)
- Mailgun
- Postmark
- SendGrid

Anymail backends from other packages work the same way. InvenTree includes one:

- [Mailkube](https://docs.mailkube.com/sdks/django), with the backend `mailkube_django.anymail_backend.EmailBackend`

#### Mailkube

Set the backend, the sender and the API key in the [configuration](../start/config.md#email-settings). The sender address must be on a domain verified in Mailkube.

```yaml
email:
  sender: 'inventree@example.org'
  backend: 'mailkube_django.anymail_backend.EmailBackend'
  anymail:
    MAILKUBE_API_KEY: 'your-api-key'
    MAILKUBE_WEBHOOK_SECRET: 'your-webhook-signing-secret'  # after registering the webhook
```

To record deliveries, opens, clicks, bounces, failures and spam complaints in the email log, add a webhook endpoint in Mailkube for `https://<your InvenTree site>/anymail/mailkube/tracking/`. Enter the full URL with its trailing slash and no user name or password in it: Mailkube refuses credentials in the URL and does not follow redirects. InvenTree answers Mailkube's registration check on its own. Mailkube then shows the endpoint's signing secret: set it as `MAILKUBE_WEBHOOK_SECRET` under `anymail` and restart InvenTree. Until it is set, InvenTree refuses Mailkube's deliveries.

### Logging / Admin Insights

Superusers can view the email log in the [Admin Center](./admin.md#admin-center). This is useful for debugging and tracking email delivery / receipt.

!!! warning "Warning"
    By default, email logs are cleaned after 30 days. This can be configured in the [InvenTree settings](../settings/global.md#server-settings).
    If your organization is bound by business record retention laws or rules, you should ensure the retention of mail logs is set accordingly via a global override for the setting to ensure proper compliance. E.g. records in connection with commercial activity in the EU often have to be kept for over 5 years. Check requirements with proper sources for your region.

{{ image("admin/email_settings.png", "Email Control Pane") }}
