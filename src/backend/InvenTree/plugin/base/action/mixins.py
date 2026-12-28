"""Plugin mixin classes for action plugin."""

from typing import Any

from plugin import PluginMixinEnum


class ActionMixin:
    """Mixin that enables custom actions."""

    ACTION_NAME = ''

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'Actions'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.ACTION, True, __class__)

    def action_name(self) -> str:
        """Return the name of the action provided by this plugin.

        The action is matched against the `action` value provided in the POST request.

        Returns:
            The value of the `ACTION_NAME` attribute, or the plugin `NAME` if `ACTION_NAME` is empty.
        """
        if self.ACTION_NAME:
            return self.ACTION_NAME
        return self.name

    def perform_action(self, user=None, data=None):
        """Perform the custom action.

        This method is called when a POST request is made to the `/api/action/` endpoint,
        and the provided `action` matches the name of this plugin action.

        Arguments:
            user (User): The User who made the request
            data (Any): The (unvalidated) `data` value from the POST request, or None if not provided

        If this method raises an exception, the error is logged and the client
        receives a 404 "No matching action found" response.
        """

    def get_result(self, user=None, data=None) -> Any:
        """Return the result of the action.

        Called (via `get_response`) after `perform_action` has completed.

        Arguments:
            user (User): The User who made the request
            data (Any): The (unvalidated) `data` value from the POST request

        Returns:
            Any JSON-serializable value, returned to the client as `result` (default = False)
        """
        return False

    def get_info(self, user=None, data=None) -> Any:
        """Return extra information about the action.

        Called (via `get_response`) after `perform_action` has completed.

        Arguments:
            user (User): The User who made the request
            data (Any): The (unvalidated) `data` value from the POST request

        Returns:
            Any JSON-serializable value (e.g. str or dict), returned to the client as `info` (default = None)
        """
        return None

    def get_response(self, user=None, data=None) -> dict:
        """Return the response data which is sent back to the client.

        The default implementation returns a dict containing the `action`, `result` and `info` keys.
        Override this method to return a custom response.

        Arguments:
            user (User): The User who made the request
            data (Any): The (unvalidated) `data` value from the POST request

        Returns:
            A JSON-serializable object, returned to the client with a 200 status code
        """
        return {
            'action': self.action_name(),
            'result': self.get_result(user, data),
            'info': self.get_info(user, data),
        }
