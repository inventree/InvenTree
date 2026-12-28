"""Plugin mixin class for events."""

from plugin import MixinNotImplementedError, PluginMixinEnum


class EventMixin:
    """Mixin that provides support for responding to triggered events.

    Implementing classes must provide a "process_event" function.
    """

    def wants_process_event(self, event: str) -> bool:
        """Determine whether this plugin wants to process the given event.

        Called by the background worker (inside the task which dispatches the event
        to plugins), before a separate processing task is queued for this plugin.
        Keep the logic simple - it is called for every triggered event.

        If this method raises an exception, the error is logged and the event is
        not passed to this plugin. Other plugins are unaffected.

        Arguments:
            event: The name of the triggered event

        Returns:
            bool: True if the event should be passed to process_event(), else False.
                The default implementation returns True for every event.
        """
        # Default implementation always returns true (backwards compatibility)
        return True

    def process_event(self, event: str, *args, **kwargs) -> None:
        """Process a triggered event.

        Must be overridden by the plugin. Called by the background worker,
        in a separate task for each plugin which wants to process the event.

        If this method raises an exception, the error is logged and re-raised,
        so that the background worker retries the task.

        Arguments:
            event: The name of the triggered event
            *args (Any): Positional arguments provided when the event was triggered
            **kwargs (Any): Keyword arguments provided when the event was triggered.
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
