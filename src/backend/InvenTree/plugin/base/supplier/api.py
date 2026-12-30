"""API views for supplier plugins in InvenTree."""

from typing import TYPE_CHECKING

from django.db import transaction
from django.urls import path

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

import common.serializers
from InvenTree import permissions
from InvenTree.exceptions import log_error
from part.models import PartCategoryParameterTemplate
from plugin import PluginMixinEnum, registry

from .serializers import (
    ImportRequestSerializer,
    ImportResultSerializer,
    SearchResultSerializer,
    SupplierListSerializer,
    SupplierPartUpdateInfoSerializer,
)

if TYPE_CHECKING:
    from plugin.base.supplier.mixins import SupplierMixin
else:  # pragma: no cover

    class SupplierMixin:
        """Dummy class for type checking."""


def get_supplier_plugin(plugin_slug: str, supplier_slug: str) -> SupplierMixin:
    """Return the supplier plugin for the given plugin and supplier slugs."""
    supplier_plugin = None
    for plugin in registry.with_mixin(PluginMixinEnum.SUPPLIER):
        if plugin.slug == plugin_slug:
            supplier_plugin = plugin
            break

    if not supplier_plugin:
        raise NotFound(detail=f"Plugin '{plugin_slug}' not found")

    if not any(s.slug == supplier_slug for s in supplier_plugin.get_suppliers()):
        raise NotFound(
            detail=f"Supplier '{supplier_slug}' not found for plugin '{plugin_slug}'"
        )

    return supplier_plugin


class ListSupplier(APIView):
    """List all available supplier plugins.

    - GET: List supplier plugins
    """

    role_required = 'part.add'
    permission_classes = [
        permissions.IsAuthenticatedOrReadScope,
        permissions.RolePermission,
    ]
    serializer_class = SupplierListSerializer

    @extend_schema(responses={200: SupplierListSerializer(many=True)})
    def get(self, request):
        """List all available supplier plugins."""
        suppliers = []
        for plugin in registry.with_mixin(PluginMixinEnum.SUPPLIER):
            # A single misbehaving plugin must not prevent listing the others
            try:
                suppliers.extend([
                    {
                        'plugin_slug': plugin.slug,
                        'supplier_slug': supplier.slug,
                        'supplier_name': supplier.name,
                    }
                    for supplier in plugin.get_suppliers()
                ])
            except Exception:
                log_error('ListSupplier.get', plugin=plugin.slug)

        return Response(suppliers)


class SearchPart(APIView):
    """Search parts by supplier.

    - GET: Start part search
    """

    role_required = 'part.add'
    permission_classes = [
        permissions.IsAuthenticatedOrReadScope,
        permissions.RolePermission,
    ]
    serializer_class = SearchResultSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(name='plugin', description='Plugin slug', required=True),
            OpenApiParameter(
                name='supplier', description='Supplier slug', required=True
            ),
            OpenApiParameter(name='term', description='Search term', required=True),
        ],
        responses={200: SearchResultSerializer(many=True)},
    )
    def get(self, request):
        """Search parts by supplier."""
        plugin_slug = request.query_params.get('plugin', '')
        supplier_slug = request.query_params.get('supplier', '')
        term = request.query_params.get('term', '')

        supplier_plugin = get_supplier_plugin(plugin_slug, supplier_slug)
        try:
            results = supplier_plugin.get_search_results(supplier_slug, term)
        except Exception as e:
            return Response(
                {'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        response = SearchResultSerializer(results, many=True).data
        return Response(response)


class ImportPart(APIView):
    """Import a part by supplier.

    - POST: Attempt to import part by sku
    """

    role_required = 'part.add'
    permission_classes = [
        permissions.IsAuthenticatedOrReadScope,
        permissions.RolePermission,
    ]
    serializer_class = ImportResultSerializer

    @extend_schema(
        request=ImportRequestSerializer, responses={200: ImportResultSerializer}
    )
    def post(self, request):
        """Import a part by supplier."""
        serializer = ImportRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        # Extract validated data
        plugin_slug = serializer.validated_data.get('plugin', '')
        supplier_slug = serializer.validated_data.get('supplier', '')
        part_import_id = serializer.validated_data.get('part_import_id', '')
        category = serializer.validated_data.get('category_id', None)
        part = serializer.validated_data.get('part_id', None)

        supplier_plugin = get_supplier_plugin(plugin_slug, supplier_slug)

        # Validate part/category
        if not part and not category:
            return Response(
                {
                    'detail': "'category_id' is not provided, but required if no part_id is provided"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        from plugin.base.supplier.mixins import supplier

        # Import part data
        try:
            import_data = supplier_plugin.get_import_data(supplier_slug, part_import_id)

            with transaction.atomic():
                # create part if it does not exist
                if not part:
                    part = supplier_plugin.import_part(
                        import_data, category=category, creation_user=request.user
                    )

                # create manufacturer part
                manufacturer_part = supplier_plugin.import_manufacturer_part(
                    import_data, part=part
                )

                # create supplier part
                supplier_part = supplier_plugin.import_supplier_part(
                    import_data, part=part, manufacturer_part=manufacturer_part
                )

                # Set as primary supplier if not already set
                if not part.default_supplier:
                    supplier_part.primary = True
                    supplier_part.save()

                # get pricing
                pricing = supplier_plugin.get_pricing_data(import_data)

                # get parameters
                parameters = supplier_plugin.get_parameters(import_data)
        except supplier.PartNotFoundError:
            return Response(
                {'detail': f"Part with id: '{part_import_id}' not found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        except Exception as e:
            return Response(
                {'detail': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        # add default parameters for category
        if category:
            categories = category.get_ancestors(include_self=True)
            category_parameters = PartCategoryParameterTemplate.objects.filter(
                category__in=categories
            )

            for c in category_parameters:
                for p in parameters:
                    if p.parameter_template == c.template:
                        p.on_category = True
                        p.value = p.value if p.value is not None else c.default_value
                        break
                else:
                    parameters.append(
                        supplier.ImportParameter(
                            name=c.template.name,
                            value=c.default_value,
                            on_category=True,
                            parameter_template=c.template,
                        )
                    )
            parameters.sort(key=lambda x: x.on_category, reverse=True)

        response = ImportResultSerializer({
            'part_id': part.pk,
            'part_detail': part,
            'supplier_part_id': supplier_part.pk,
            'manufacturer_part_id': manufacturer_part.pk,
            'pricing': pricing,
            'parameters': parameters,
        }).data
        return Response(response)


class SupplierPartUpdate(APIView):
    """Update a supplier part from its supplier, using a SupplierDataMixin plugin.

    - GET: Report whether the supplier part can be updated, and which plugins support it
    - POST: Start a background task which fetches data from the supplier
    """

    permission_classes = [permissions.IsAuthenticatedOrReadScope]

    def get_supplier_part(self, request, pk: int, permission: str):
        """Return the supplier part, after checking the user's permission on it."""
        import users.permissions
        from company.models import SupplierPart

        if not users.permissions.check_user_permission(
            request.user, SupplierPart, permission
        ):
            raise PermissionDenied()

        try:
            return SupplierPart.objects.get(pk=pk)
        except SupplierPart.DoesNotExist:
            raise NotFound(detail=f"Supplier part '{pk}' not found")

    @extend_schema(responses={200: SupplierPartUpdateInfoSerializer})
    def get(self, request, pk: int):
        """Report whether the supplier part can be updated from its supplier."""
        from plugin.base.supplier.data import get_supplier_data_plugins

        supplier_part = self.get_supplier_part(request, pk, 'view')
        plugins = get_supplier_data_plugins(supplier_part)

        return Response(
            SupplierPartUpdateInfoSerializer({
                'supplier_part': supplier_part.pk,
                'can_update': len(plugins) > 0,
                'plugins': [p.plugin_config() for p in plugins],
            }).data
        )

    @extend_schema(
        request=None, responses={200: common.serializers.TaskDetailSerializer}
    )
    def post(self, request, pk: int):
        """Start a background task which updates the supplier part from its supplier.

        The first plugin which supports the supplier part is used.
        The response describes the background task, which the client can monitor.
        """
        from InvenTree.tasks import offload_task
        from plugin.base.supplier.data import get_supplier_data_plugins
        from plugin.base.supplier.tasks import update_supplier_part

        supplier_part = self.get_supplier_part(request, pk, 'change')
        plugins = get_supplier_data_plugins(supplier_part)

        if not plugins:
            raise NotFound(detail='No active plugin supports this supplier part')

        try:
            # Not retried: a retry would make repeated requests to the supplier
            task_id = offload_task(
                update_supplier_part,
                plugins[0].slug,
                supplier_part.pk,
                group='plugin',
                retry=False,
            )
        except Exception:
            # The task ran in this process (no worker running) and failed
            task_id = False

        response = common.serializers.TaskDetailSerializer.from_task(task_id).data
        return Response(response, status=response['http_status'])


supplier_api_urls = [
    path('list/', ListSupplier.as_view(), name='api-supplier-list'),
    path('search/', SearchPart.as_view(), name='api-supplier-search'),
    path('import/', ImportPart.as_view(), name='api-supplier-import'),
    path(
        'update/<int:pk>/',
        SupplierPartUpdate.as_view(),
        name='api-supplier-part-update',
    ),
]
