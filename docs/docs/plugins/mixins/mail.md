---
title: Mail Mixin
---

## MailMixin

The `MailMixin` class enables plugins to process outgoing and incoming email messages.

!!! tip "Enable Mail Integration"
    The {{ globalsetting("ENABLE_PLUGINS_MAILS", short=True) }} setting must be enabled in the [plugin settings](../../settings/global.md#plugin-settings), for plugins to process email messages.

!!! info "Multi Plugin Support"
    If multiple active plugins implement the `MailMixin`, each message is passed to every plugin in turn.

### Outgoing Mail

The `process_mail_out` method is called for each outgoing email message, before it is sent.

- The method is called synchronously, by the InvenTree email backend, in the process which sends the email.
- The `mail` argument is the Django email message object (`EmailMessage` or `EmailMultiAlternatives`). Any changes the plugin makes to this object are applied to the message which is sent.
- The return value is ignored.
- If the method raises an exception, the error is logged and the message is still sent.

::: plugin.base.mail.mixins.MailMixin.process_mail_out
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Incoming Mail

The `process_mail_in` method is called for each email message which is received by InvenTree.

- Incoming messages are only received via an [anymail](https://anymail.dev/) inbound webhook. The message is first saved to the database, and then processed by the background worker.
- The `mail` argument is the stored `common.models.EmailMessage` database instance (not a Django email message object).
- The return value is ignored.
- If the method raises an exception, the error is logged and the next plugin is called.

::: plugin.base.mail.mixins.MailMixin.process_mail_in
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Sample Plugin

The following example demonstrates how to use the `MailMixin` class to process incoming and outgoing emails:

::: plugin.samples.mail.mail_sample.MailPluginSample
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
