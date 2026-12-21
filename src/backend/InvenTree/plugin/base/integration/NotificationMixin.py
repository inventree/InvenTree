"""Plugin mixin class for supporting third-party notification methods."""

from typing import TYPE_CHECKING, Optional

from django.contrib.auth.models import User
from django.db.models import Model

import structlog

from plugin import PluginMixinEnum

logger = structlog.get_logger('inventree')

if TYPE_CHECKING:
    from common.models import SettingsKeyType
else:

    class SettingsKeyType:
        """Dummy class, so that python throws no error."""


class NotificationMixin:
    """Plugin mixin class for supporting third-party notification methods."""

    class MixinMeta:
        """Meta for mixin."""

        MIXIN_NAME = PluginMixinEnum.NOTIFICATION

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.NOTIFICATION, True, __class__)

    def filter_targets(self, targets: list[User]) -> list[User]:
        """Filter notification targets based on the plugin's logic.

        This method is called before `send_notification`, and the returned list
        of users is passed to `send_notification` as the `users` argument.

        Arguments:
            targets (list[User]): The users who are eligible to receive the notification.
                These users have already been filtered to active users who have
                permission to view the target object.

        Returns:
            list[User]: The users who should receive the notification from this plugin.
                The default implementation returns all targets.
        """
        # Default implementation returns all targets
        return targets

    def send_notification(
        self, target: Optional[Model], category: str, users: list[User], context: dict
    ) -> bool:
        """Send notification to the specified target users.

        Arguments:
            target (Model | None): The model instance to which the notification relates.
                This may be None for notifications which do not relate to a model instance.
            category (str): The category of the notification (e.g. `part.notify_low_stock`).
            users (list[User]): The users to send the notification to (the output of `filter_targets`).
                This list may be empty.
            context (dict): Context data for the notification.

        Returns:
            bool: True if the notification was sent successfully, False otherwise.
                If any plugin returns True, the notification is recorded as sent,
                which suppresses repeat notifications for the same category and target.
        """
        # The default implementation does nothing
        return False
