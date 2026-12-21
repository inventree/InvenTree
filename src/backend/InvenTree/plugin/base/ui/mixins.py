"""UserInterfaceMixin class definition.

Allows integration of custom UI elements into the React user interface.
"""

from typing import Literal, TypedDict

import structlog
from rest_framework.request import Request

from plugin import PluginMixinEnum

logger = structlog.get_logger('inventree')


# List of supported feature types
FeatureType = Literal[
    'spotlight_action',  # Custom actions for the spotlight search
    'dashboard',  # Custom dashboard items
    'panel',  # Custom panels
    'template_editor',  # Custom template editor
    'template_preview',  # Custom template preview
    'navigation',  # Custom navigation items
    'primary_action',  # Custom primary action buttons
    'route',  # Custom react router path
    'table_action',  # Actions for a table and its selected records
    'file_viewer',  # Viewers for file attachments (registered by file type)
]


class UIFeature(TypedDict):
    """Base type definition for a ui feature.

    Attributes:
        key: The key of the feature (required, must be a unique identifier)
        title: The title of the feature (required, human readable)
        description: The long-form description of the feature (optional, human readable)
        icon: The icon of the feature (optional, must be a valid icon identifier)
        feature_type: The feature type (required, see documentation for all available types)
        options: Feature options (required, see documentation for all available options for each type)
        context: Additional context data to be passed to the rendering function (optional, dict)
        source: The source of the feature (required, path to a JavaScript file, with optional function name).
    """

    key: str
    title: str
    description: str
    icon: str
    feature_type: FeatureType
    options: dict
    context: dict
    source: str


class CustomPanelOptions(TypedDict):
    """Options type definition for a custom panel.

    Custom panels do not currently support any options.

    Note:
        The panel icon is set using the top-level 'icon' field of the UIFeature,
        not in the options dict.
    """


class CustomDashboardItemOptions(TypedDict):
    """Options type definition for a custom dashboard item.

    Attributes:
        width: The minimum width of the dashboard item (integer, defaults to 2)
        height: The minimum height of the dashboard item (integer, defaults to 1)
    """

    width: int
    height: int


class CustomFileViewerOptions(TypedDict, total=False):
    """Options type definition for a custom file viewer.

    A file viewer is matched with extension and/or MIME type.

    Attributes:
        extensions: File extensions handled by the viewer, e.g. ['dxf', 'dwg']
        mime_types: MIME types handled by the viewer, e.g. ['image/vnd.dxf'] ('type/*' wildcards allowed)
        priority: integer that controls which viewer gets shown first (higher wins)
        max_size: optional size restriction (in bytes)
    """

    extensions: list[str]
    mime_types: list[str]
    priority: int
    max_size: int


class UserInterfaceMixin:
    """Plugin mixin class which handles injection of custom elements into the front-end interface.

    - All content is accessed via the API, as requested by the user interface.
    - This means that content can be dynamically generated, based on the current state of the system.
    """

    class MixinMeta:
        """Metaclass for this plugin mixin."""

        MIXIN_NAME = 'ui'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.USER_INTERFACE, True, __class__)

    def get_ui_features(
        self, feature_type: FeatureType, context: dict, request: Request, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom features to be injected into the UI.

        Arguments:
            feature_type: The type of feature being requested
            context: Additional context data provided by the UI (query parameters)
            request: HTTPRequest object (including user information)

        Returns:
            list: A list of custom UIFeature dicts to be injected into the UI

        """
        feature_map = {
            'spotlight_action': self.get_ui_spotlight_actions,
            'dashboard': self.get_ui_dashboard_items,
            'navigation': self.get_ui_navigation_items,
            'panel': self.get_ui_panels,
            'template_editor': self.get_ui_template_editors,
            'template_preview': self.get_ui_template_previews,
            'primary_action': self.get_ui_primary_actions,
            'route': self.get_ui_routes,
            'table_action': self.get_ui_table_actions,
            'file_viewer': self.get_ui_file_viewers,
        }

        if feature_type in feature_map:
            return feature_map[feature_type](request, context, **kwargs)
        else:
            logger.warning(f'Invalid feature type: {feature_type}')
            return []

    def get_ui_spotlight_actions(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom actions to be injected into the UI spotlight.

        Args:
            request: HTTPRequest object (including user information)
            context: Additional context data provided by the UI (query parameters)

        Returns:
            list: A list of custom actions to be injected into the UI spotlight.
        """
        # Default implementation returns an empty list
        return []

    def get_ui_panels(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom panels to be injected into the UI.

        Args:
            request: HTTPRequest object (including user information)
            context: Additional context data provided by the UI (query parameters)

        Returns:
            list: A list of custom panels to be injected into the UI
        """
        # Default implementation returns an empty list
        return []

    def get_ui_dashboard_items(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom dashboard items to be injected into the UI.

        Args:
            request: HTTPRequest object (including user information)
            context: Additional context data provided by the UI (query parameters)

        Returns:
            list: A list of custom dashboard items to be injected into the UI
        """
        # Default implementation returns an empty list
        return []

    def get_ui_template_editors(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom template editors to be injected into the UI.

        Args:
            request: HTTPRequest object (including user information)
            context: Additional context data provided by the UI (query parameters)

        Returns:
            list: A list of custom template editors to be injected into the UI
        """
        # Default implementation returns an empty list
        return []

    def get_ui_template_previews(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom template previews to be injected into the UI.

        Args:
            request: HTTPRequest object (including user information)
            context: Additional context data provided by the UI (query parameters)

        Returns:
            list: A list of custom template previews to be injected into the UI
        """
        # Default implementation returns an empty list
        return []

    def get_ui_navigation_items(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom navigation items to be injected into the UI.

        Args:
            request: HTTPRequest object (including user information)
            context: Additional context data provided by the UI (query parameters)

        Returns:
            list: A list of custom navigation items to be injected into the UI
        """
        # Default implementation returns an empty list
        return []

    def get_ui_table_actions(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return actions for a table header.

        Args:
            request: HTTP request (including the current user).
            context: Query parameters: location, model_type, table_url and
                optional table_id. The selected items are not sent here; the
                client supplies them to the action handler when clicked.

        Returns:
            Custom actions available in this table. An action's source must
            export getFeature (or specify another function in the source URL).
            Options may include color and requires_selection (default True).
        """
        return []

    def get_ui_primary_actions(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom primary action buttons to be injected into the UI.

        Args:
            request: HTTPRequest object (including user information)
            context: Additional context data provided by the UI (query parameters)

        The context data provided by the UI includes:
            - location: The URL path of the current page
            - target_model: The model type (or page key) of the current page, e.g. 'part' or 'purchasing' (if available)
            - target_id: The primary key of the instance displayed on the current page (if available)

        Returns:
            list: A list of custom primary action buttons to be injected into the UI
        """
        # Sample code to render conditional primary action button based on context
        # items = []
        # if context.get('target_model') == 'part' and context.get('target_id'):
        #     items.append({
        #         'key': 'sample-primary-action',
        #         'title': 'Sample Primary Action',
        #         'icon': 'ti:plus:outline',
        #         'options': {'url': '/core/sample-primary-action/', 'color': 'orange'},
        #     })
        # return items

        # Default implementation returns an empty list
        return []

    def get_ui_file_viewers(
        self, request: Request, context: dict, **kwargs
    ) -> list[UIFeature]:
        """Return a list of custom file viewers.

        File viewers are matched against the file's extension and MIME type.

        Args:
            request: HTTPRequest
            context: context data provided by the UI (query parameters)
        """
        return []

    def get_ui_routes(self, request, context, **kwargs):
        """Return a list of custom React routes.

        The 'request' argument is the HTTPRequest object (including user information).
        The 'context' argument contains the query parameters provided by the UI (none are currently provided).

        Each route must provide the route path (relative to /web/plugin/<plugin-slug>/) in options['path'].
        """
        return []
