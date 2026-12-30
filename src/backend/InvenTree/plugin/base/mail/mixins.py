"""Plugin mixin class for mails."""

from typing import TYPE_CHECKING

from django.core.mail import EmailMessage, EmailMultiAlternatives

from plugin import MixinNotImplementedError, PluginMixinEnum

if TYPE_CHECKING:
    from common.models import EmailMessage as InvenTreeEmailMessage


class MailMixin:
    """Mixin that provides support for processing outgoing and incoming mails.

    Implementing classes must provide a "process_mail_out" and "process_mail_in" function.
    """

    def process_mail_out(
        self, mail: EmailMessage | EmailMultiAlternatives, *args, **kwargs
    ) -> None:
        """Process an outgoing email message, before it is sent.

        This method is called synchronously by the InvenTree email backend,
        once for each message, before the message is logged and sent.
        Any changes made to the `mail` object (e.g. subject, body, recipients, headers)
        are applied to the message which is sent.

        Arguments:
            mail: The Django email message which is about to be sent.

        Returns:
            None. The return value is ignored.

        Any exception raised by this method is logged, and the message is still sent.
        """
        # Default implementation does not do anything
        raise MixinNotImplementedError

    def process_mail_in(self, mail: 'InvenTreeEmailMessage', *args, **kwargs) -> None:
        """Process an incoming email message, after it has been received.

        This method is called by the background worker, after an inbound email
        has been received (via an anymail inbound webhook) and saved to the database.

        Arguments:
            mail: The received message, as a `common.models.EmailMessage` database instance.

        Returns:
            None. The return value is ignored.

        Any exception raised by this method is logged, and processing continues with the next plugin.
        """
        # Default implementation does not do anything
        raise MixinNotImplementedError

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'Mail'

    def __init__(self):
        """Register the mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.MAIL, True, __class__)
