"""API for UI plugins."""

from django.urls import path

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

import InvenTree.permissions
import plugin.base.ui.serializers as UIPluginSerializers
from common.settings import get_global_setting
from InvenTree.exceptions import log_error
from plugin import PluginMixinEnum, registry


def format_list(values: str | list[str], strip_dot: bool = False) -> list[str]:
    """Ensure normalisation etc is same."""
    if isinstance(values, str):
        values = [values]

    result = []

    for value in values or []:
        value = str(value).strip().lower()

        if strip_dot:
            value = value.lstrip('.')

        if value and value not in result:
            result.append(value)

    return result


def clean_file_viewer_feature(feature: dict) -> dict:
    """Ensure all values in the opts are valid."""
    if not feature.get('source'):
        raise ValueError('File viewer requires a source')

    opts = dict(feature.get('options') or {})

    extensions = format_list(opts.get('extensions'), strip_dot=True)
    mime_types = format_list(opts.get('mime_types'))

    if not extensions and not mime_types:
        raise ValueError('File viewer requires extensions or mime_types')

    opts['extensions'] = extensions
    opts['mime_types'] = mime_types
    opts['priority'] = int(opts.get('priority', 100))

    if opts.get('max_size') is not None:
        opts['max_size'] = int(opts['max_size'])

    feature['options'] = opts

    return feature


class PluginUIFeatureList(APIView):
    """API endpoint for listing all available plugin ui features."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    serializer_class = UIPluginSerializers.PluginUIFeatureSerializer

    @extend_schema(
        responses={200: UIPluginSerializers.PluginUIFeatureSerializer(many=True)}
    )
    def get(self, request, feature):
        """Show available plugin ui features."""
        features = []

        if get_global_setting('ENABLE_PLUGINS_INTERFACE'):
            # Extract all plugins from the registry which provide custom ui features
            for _plugin in registry.with_mixin(
                PluginMixinEnum.USER_INTERFACE, active=True
            ):
                # Allow plugins to fill this data out

                try:
                    plugin_features = _plugin.get_ui_features(
                        feature, request.query_params, request
                    )
                except Exception:
                    # Custom features could not load for this plugin
                    # Log the error and continue
                    log_error('get_ui_features', plugin=_plugin.slug)
                    continue

                if plugin_features and type(plugin_features) is list:
                    for _feature in plugin_features:
                        try:
                            # Ensure that the required fields are present
                            _feature['plugin_name'] = _plugin.slug
                            _feature['feature_type'] = str(feature)

                            # Ensure base fields are strings
                            for field in ['key', 'title', 'description', 'source']:
                                if field in _feature:
                                    _feature[field] = str(_feature[field])

                            if feature == 'file_viewer':
                                _feature = clean_file_viewer_feature(_feature)

                            # Add the feature to the list (serialize)
                            features.append(
                                UIPluginSerializers.PluginUIFeatureSerializer(
                                    _feature, many=False
                                ).data
                            )

                        except Exception:
                            # Custom features could not load
                            # Log the error and continue
                            log_error('get_ui_features', plugin=_plugin.slug)
                            continue

        return Response(features)


ui_plugins_api_urls = [
    path(
        'features/<str:feature>/',
        PluginUIFeatureList.as_view(),
        name='api-plugin-ui-feature-list',
    )
]
