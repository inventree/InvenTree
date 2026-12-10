"""Plugin mixin class for events."""

from plugin import MixinNotImplementedError, PluginMixinEnum


class EventMixin:
    """Mixin that provides support for responding to triggered events.

    Implementing classes must provide a "process_event" function:
    """

    def wants_process_event(self, event: str) -> bool:
        """Function to subscribe to events.

        Return true if you're interested in the given event, false if not.
        """
        # Default implementation always returns true (backwards compatibility)
        return True

    def process_event(self, event: str, *args, **kwargs) -> None:
        """Function to handle events.

        Must be overridden by plugin

        Arguments:
            event: The name of the triggered event
            *args: Positional arguments provided when the event was triggered
            **kwargs: Keyword arguments provided when the event was triggered.
                This always includes 'event_id' - a unique identifier (UUID string)
                for the event, which is unchanged if processing is retried - and
                'timestamp' - the time at which the event was triggered, as an
                ISO-8601 formatted string (UTC).
                If the event was triggered by an authenticated user, 'user_id' (the ID
                of that user) is also included.
        """
        # Default implementation does not do anything
        raise MixinNotImplementedError

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'Events'

    def __init__(self):
        """Register the mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.EVENTS, True, __class__)
