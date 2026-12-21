"""API endpoints for the importer app."""

from django.shortcuts import get_object_or_404
from django.urls import include, path

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

import common.serializers
import importer.models
import importer.registry
import importer.serializers
import InvenTree.permissions
from InvenTree.api import BulkDeleteMixin
from InvenTree.filters import SEARCH_ORDER_FILTER
from InvenTree.mixins import (
    CreateAPI,
    ListAPI,
    ListCreateAPI,
    RetrieveUpdateAPI,
    RetrieveUpdateDestroyAPI,
)


class DataImporterPermissionMixin:
    """Mixin class for checking permissions on DataImporter objects."""

    # Default permissions: User must be authenticated
    permission_classes = [
        InvenTree.permissions.IsAuthenticatedOrReadScope,
        InvenTree.permissions.DataImporterPermission,
    ]


class DataImporterModelSerializer(serializers.Serializer):
    """Model references to map info that might get imported."""

    serializer = serializers.CharField(read_only=True)
    model_type = serializers.CharField(read_only=True)
    api_url = serializers.URLField(read_only=True, allow_null=True)


class DataImporterModelList(APIView):
    """API endpoint for displaying a list of models available for import."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    serializer_class = DataImporterModelSerializer(many=True)

    def get(self, request):
        """Return a list of models available for import."""
        models = []

        for serializer in importer.registry.get_supported_serializers():
            model = serializer.Meta.model
            url = model.get_api_url() if hasattr(model, 'get_api_url') else None

            models.append({
                'serializer': str(serializer.__name__),
                'model_type': model.__name__.lower(),
                'api_url': url,
            })

        return Response(models)


class DataImportSessionMixin:
    """Mixin class for DataImportSession API views."""

    queryset = importer.models.DataImportSession.objects.all()
    serializer_class = importer.serializers.DataImportSessionSerializer
    permission_classes = [InvenTree.permissions.DataImporterPermission]

    def get_queryset(self):
        """Return the set of DataImportSession objects that the user has permission to view."""
        queryset = super().get_queryset()

        try:
            user = self.request.user
        except AttributeError:
            raise PermissionDenied('User information is not available')

        # Allow staff users access to all DataImportSession objects
        if user.is_staff:
            return queryset

        # For non-staff users, only allow access to sessions that they have created
        return queryset.filter(user=user)


class DataImportSessionList(BulkDeleteMixin, DataImportSessionMixin, ListCreateAPI):
    """API endpoint for accessing a list of DataImportSession objects."""

    filter_backends = SEARCH_ORDER_FILTER
    filterset_fields = ['model_type', 'status', 'user']
    ordering_fields = ['timestamp', 'status', 'model_type']


class DataImportSessionDetail(DataImportSessionMixin, RetrieveUpdateDestroyAPI):
    """Detail endpoint for a single DataImportSession object."""


class DataImportSessionAcceptFields(APIView):
    """API endpoint to accept the field mapping for a DataImportSession."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    serializer_class = None

    @extend_schema(
        responses={200: importer.serializers.DataImportSessionSerializer(many=False)}
    )
    def post(self, request, pk):
        """Accept the field mapping for a DataImportSession."""
        session = get_object_or_404(importer.models.DataImportSession, pk=pk)

        # Check session ownership
        if not request.user.is_staff and session.user != request.user:
            raise PermissionDenied()

        # Check that the user has permission to accept the field mapping
        if not session.check_import_permission(request.user):
            raise PermissionDenied()

        # Attempt to accept the mapping (may raise an exception if the mapping is invalid)
        session.accept_mapping()

        return Response(importer.serializers.DataImportSessionSerializer(session).data)


class DataImportSessionAcceptRows(DataImporterPermissionMixin, CreateAPI):
    """API endpoint to accept the rows for a DataImportSession.

    The provided rows are validated, and then imported by the background worker.
    The response is a DataOutput object, which can be used to monitor the
    progress of the import task.
    """

    queryset = importer.models.DataImportSession.objects.all()
    serializer_class = importer.serializers.DataImportAcceptRowSerializer

    @extend_schema(responses={201: common.serializers.DataOutputSerializer})
    def create(self, request, *args, **kwargs):
        """Validate the selected rows, and offload the data import."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        output = serializer.save()

        return Response(
            common.serializers.DataOutputSerializer(
                output, context=self.get_serializer_context()
            ).data,
            status=status.HTTP_201_CREATED,
        )

    def get_serializer_context(self):
        """Add the import session object to the serializer context."""
        ctx = super().get_serializer_context()

        try:
            session = importer.models.DataImportSession.objects.get(
                pk=self.kwargs.get('pk', None)
            )
        except importer.models.DataImportSession.DoesNotExist:
            session = None

        if session:
            user = self.request.user
            if not user.is_staff and session.user != user:
                raise PermissionDenied()
            if not session.check_import_permission(user):
                raise PermissionDenied()
            ctx['session'] = session

        ctx['request'] = self.request
        return ctx


class DataImportSessionChildMixin(DataImporterPermissionMixin):
    """Mixin for DataImportRow and DataImportColumnMap views.

    Ensures users can only access objects that belong to an import session they own.
    Staff users retain access to all objects.
    """

    def get_queryset(self):
        """Return only objects whose session belongs to the requesting user."""
        queryset = super().get_queryset()

        try:
            user = self.request.user
        except AttributeError:
            raise PermissionDenied('User information is not available')

        if user.is_staff:
            return queryset

        return queryset.filter(session__user=user)


class DataImportColumnMappingList(DataImportSessionChildMixin, ListAPI):
    """API endpoint for accessing a list of DataImportColumnMap objects."""

    queryset = importer.models.DataImportColumnMap.objects.all()
    serializer_class = importer.serializers.DataImportColumnMapSerializer

    filter_backends = SEARCH_ORDER_FILTER

    filterset_fields = ['session']

    ordering_fields = ['column_label', 'field_name', 'session']

    search_fields = ['column_label', 'field_name']


class DataImportColumnMappingDetail(DataImportSessionChildMixin, RetrieveUpdateAPI):
    """Detail endpoint for a single DataImportColumnMap object."""

    queryset = importer.models.DataImportColumnMap.objects.all()
    serializer_class = importer.serializers.DataImportColumnMapSerializer


class DataImportRowList(DataImportSessionChildMixin, BulkDeleteMixin, ListAPI):
    """API endpoint for accessing a list of DataImportRow objects."""

    queryset = importer.models.DataImportRow.objects.all()
    serializer_class = importer.serializers.DataImportRowSerializer

    filter_backends = SEARCH_ORDER_FILTER

    filterset_fields = ['session', 'valid', 'complete']

    ordering_fields = ['pk', 'row_index', 'valid']

    ordering = 'row_index'


class DataImportRowDetail(DataImportSessionChildMixin, RetrieveUpdateDestroyAPI):
    """Detail endpoint for a single DataImportRow object."""

    queryset = importer.models.DataImportRow.objects.all()
    serializer_class = importer.serializers.DataImportRowSerializer


importer_api_urls = [
    path('models/', DataImporterModelList.as_view(), name='api-importer-model-list'),
    path(
        'session/',
        include([
            path(
                '<int:pk>/',
                include([
                    path(
                        'accept_fields/',
                        DataImportSessionAcceptFields.as_view(),
                        name='api-import-session-accept-fields',
                    ),
                    path(
                        'accept_rows/',
                        DataImportSessionAcceptRows.as_view(),
                        name='api-import-session-accept-rows',
                    ),
                    path(
                        '',
                        DataImportSessionDetail.as_view(),
                        name='api-import-session-detail',
                    ),
                ]),
            ),
            path('', DataImportSessionList.as_view(), name='api-importer-session-list'),
        ]),
    ),
    path(
        'column-mapping/',
        include([
            path(
                '<int:pk>/',
                DataImportColumnMappingDetail.as_view(),
                name='api-importer-mapping-detail',
            ),
            path(
                '',
                DataImportColumnMappingList.as_view(),
                name='api-importer-mapping-list',
            ),
        ]),
    ),
    path(
        'row/',
        include([
            path(
                '<int:pk>/',
                DataImportRowDetail.as_view(),
                name='api-importer-row-detail',
            ),
            path('', DataImportRowList.as_view(), name='api-importer-row-list'),
        ]),
    ),
]
