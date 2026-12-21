"""Plugin class for custom data exporting."""

from collections import OrderedDict
from typing import Optional

from django.contrib.auth.models import User
from django.db.models import QuerySet

from rest_framework import serializers, views

from common.models import DataOutput
from InvenTree.helpers import current_date
from plugin import PluginMixinEnum


class DataExportMixin:
    """Mixin which provides ability to customize data exports.

    When exporting data from the API, this mixin can be used to provide
    custom data export functionality.
    """

    ExportOptionsSerializer = None

    # How many rows to fetch into memory at once when exporting data?
    EXPORT_CHUNK_SIZE: int = 250

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'DataExport'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.EXPORTER, True, __class__)

    def supports_export(
        self,
        model_class: type,
        user: User,
        serializer_class: Optional[serializers.Serializer] = None,
        view_class: Optional[views.APIView] = None,
        *args,
        **kwargs,
    ) -> bool:
        """Return True if this plugin supports exporting data for the given model.

        Args:
            model_class: The model class to check
            user: The user requesting the export
            serializer_class: The serializer class to use for exporting the data
            view_class: The view class to use for exporting the data

        Returns:
            True if the plugin supports exporting data for the given model.
            If an exception is raised, the plugin is treated as not supported.
        """
        # By default, plugins support all models
        return True

    def generate_filename(self, model_class, export_format: str) -> str:
        """Generate a filename for the exported data.

        Arguments:
            model_class (type[Model]): The model class being exported
            export_format: The selected file format (e.g. 'csv', 'xlsx')

        Returns: The filename for the exported file
        """
        model = model_class.__name__
        date = current_date().isoformat()

        return f'InvenTree_{model}_{date}.{export_format}'

    def update_headers(
        self, headers: OrderedDict, context: dict, **kwargs
    ) -> OrderedDict:
        """Update the headers for the data export.

        Allows for optional modification of the headers for the data export.

        Arguments:
            headers: The current headers for the export (maps field names to column labels)
            context: The validated export options (provided by the plugin serializer), plus the requesting 'user'

        Returns: The updated headers
        """
        # The default implementation does nothing
        return headers

    def filter_queryset(self, queryset: QuerySet) -> QuerySet:
        """Filter the queryset before exporting data.

        Arguments:
            queryset: The queryset to export (already filtered by the API query parameters)

        Returns: The filtered queryset
        """
        # The default implementation returns the queryset unchanged
        return queryset

    def get_export_user(
        self, serializer_context: Optional[dict] = None, output=None
    ) -> Optional[User]:
        """Return the user who requested the data export.

        Plugins which export data beyond what the base serializer provides
        (e.g. related model data) must use this user to check view permissions.

        Arguments:
            serializer_context: The serializer context passed to export_data
            output (DataOutput): The DataOutput object for the export

        Returns:
            The requesting user, or None if it cannot be determined
        """
        request = (serializer_context or {}).get('request', None)

        if user := getattr(request, 'user', None):
            if getattr(user, 'is_authenticated', False):
                return user

        return getattr(output, 'user', None)

    def export_data(
        self,
        queryset: QuerySet,
        serializer_class: serializers.Serializer,
        headers: OrderedDict,
        context: dict,
        output: DataOutput,
        serializer_context: Optional[dict] = None,
        **kwargs,
    ) -> list:
        """Export data from the queryset.

        This method should be implemented by the plugin to provide
        the actual data export functionality.

        Arguments:
            queryset: The queryset to export
            serializer_class: The serializer class to use for exporting the data
            serializer_context: Optional context for the serializer
            headers: The headers for the export
            context: The validated export options (provided by the plugin serializer), plus the requesting 'user'
            output (DataOutput): The DataOutput object for the export (used to report progress)

        Returns: The exported data (a list of dict objects)
        """
        output.refresh_from_db()
        N = queryset.count()

        rows = []

        offset = 0

        while offset < N:
            chunk = queryset[offset : offset + self.EXPORT_CHUNK_SIZE]

            chunk_rows = serializer_class(
                chunk, many=True, exporting=True, context=serializer_context or {}
            ).data

            rows.extend(chunk_rows)

            offset += self.EXPORT_CHUNK_SIZE

            # Update the export progress
            output.progress += len(chunk_rows)
            output.save()

        return rows

    def get_export_options_serializer(self, **kwargs) -> serializers.Serializer | None:
        """Return a serializer instance with custom export options for this plugin.

        Arguments:
            **kwargs (Any): Keyword arguments passed to the serializer constructor (e.g. 'data')

        Returns:
            An instance of self.ExportOptionsSerializer (constructed with the provided
            kwargs), or None if the plugin does not define any export options.
            Only fields whose names start with 'export_' are used.
        """
        # By default, look for a class level attribute
        serializer = getattr(self, 'ExportOptionsSerializer', None)

        if serializer:
            return serializer(**kwargs)
