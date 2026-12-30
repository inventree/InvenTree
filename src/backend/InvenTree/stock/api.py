"""JSON API for the Stock app."""

from collections import OrderedDict
from datetime import timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import F, Model, Q
from django.urls import include, path
from django.utils.translation import gettext_lazy as _

import django_filters.rest_framework.filters as rest_filters
from django_filters.rest_framework.filterset import FilterSet
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import SAFE_METHODS
from rest_framework.response import Response
from rest_framework.serializers import ValidationError

import common.filters
import common.models
import InvenTree.helpers
import InvenTree.permissions
import InvenTree.ready
import stock.filters
import stock.serializers as StockSerializers
from build.models import Build
from company.models import Company, ManufacturerPart, SupplierPart
from data_exporter.mixins import DataExportViewMixin
from generic.search import search_provider
from generic.states.api import StatusView
from InvenTree.api import (
    BulkCreateMixin,
    BulkUpdateMixin,
    ListCreateDestroyAPIView,
    TreeMixin,
    meta_path,
)
from InvenTree.fields import InvenTreeOutputOption, OutputConfiguration
from InvenTree.filters import (
    SEARCH_ORDER_FILTER,
    InvenTreeDateFilter,
    NumberOrNullFilter,
)
from InvenTree.helpers import extract_serial_numbers, generateTestKey, str2bool
from InvenTree.mixins import (
    ActionLockMixin,
    CreateAPI,
    CustomRetrieveUpdateDestroyAPI,
    ListAPI,
    ListCreateAPI,
    OutputOptionsMixin,
    RetrieveAPI,
    RetrieveUpdateDestroyAPI,
    SerializerContextMixin,
)
from InvenTree.serializers import apply_duplicate_copy_options
from InvenTree.validators import validate_regex
from part.models import BomItem, Part, PartCategory
from stock.generators import generate_batch_code, generate_serial_number
from stock.models import (
    StockItem,
    StockItemTestResult,
    StockLocation,
    StockLocationType,
)
from stock.status_codes import StockHistoryCode, StockStatus
from stock.system_settings import stock_expiry_enabled
from users.models import Owner
from users.permissions import check_user_permission, check_user_role
from users.ruleset import RuleSetEnum


class GenerateBatchCode(GenericAPIView):
    """API endpoint for generating batch codes."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    serializer_class = StockSerializers.GenerateBatchCodeSerializer

    def post(self, request, *args, **kwargs):
        """Generate a new batch code."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        for value in serializer.validated_data.values():
            if isinstance(value, Model) and not check_user_permission(
                request.user, value.__class__, 'view'
            ):
                raise PermissionDenied()

        data = {'batch_code': generate_batch_code(**serializer.validated_data)}

        return Response(data, status=status.HTTP_201_CREATED)


class GenerateSerialNumber(GenericAPIView):
    """API endpoint for generating serial numbers."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    serializer_class = StockSerializers.GenerateSerialNumberSerializer

    def post(self, request, *args, **kwargs):
        """Generate a new serial number."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        part = serializer.validated_data.get('part')

        if part and not check_user_permission(request.user, part.__class__, 'view'):
            raise PermissionDenied()

        data = {'serial_number': generate_serial_number(**serializer.validated_data)}

        return Response(data, status=status.HTTP_201_CREATED)


class StockItemContextMixin(ActionLockMixin):
    """Mixin class for adding StockItem object to serializer context.

    The stock item row is locked for the duration of the action (see ActionLockMixin).
    """

    role_required = 'stock.change'

    lock_model = StockItem

    queryset = StockItem.objects.none()

    def get_serializer_context(self):
        """Extend serializer context."""
        context = super().get_serializer_context()
        context['request'] = self.request

        try:
            context['item'] = StockItem.objects.get(pk=self.kwargs.get('pk', None))
        except Exception:  # pragma: no cover
            pass

        return context


@extend_schema(responses={201: StockSerializers.StockItemSerializer(many=True)})
class StockItemSerialize(StockItemContextMixin, CreateAPI):
    """API endpoint for serializing a stock item."""

    serializer_class = StockSerializers.SerializeStockItemSerializer
    pagination_class = None

    def create(self, request, *args, **kwargs):
        """Serialize the provided StockItem."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Perform the actual serialization step
        items = serializer.save()

        queryset = StockSerializers.StockItemSerializer.annotate_queryset(items)

        # Apply any additional prefetching required by optional fields which end up
        # included in this response (e.g. 'tags', 'tests') - mirrors what
        # OutputOptionsMixin.get_queryset() does for a normal list/retrieve request,
        # which this manually-constructed response bypasses
        context = self.get_serializer_context()
        probe_serializer = StockSerializers.StockItemSerializer(context=context)
        queryset = probe_serializer.prefetch_queryset(queryset)

        response = StockSerializers.StockItemSerializer(
            queryset, many=True, context=context
        )

        return Response(response.data, status=status.HTTP_201_CREATED)


class StockItemInstall(StockItemContextMixin, CreateAPI):
    """API endpoint for installing a particular stock item into this stock item.

    - stock_item.part must be in the BOM for this part
    - stock_item must currently be "in stock"
    - stock_item must be serialized (and not belong to another item)
    """

    serializer_class = StockSerializers.InstallStockItemSerializer


class StockItemUninstall(StockItemContextMixin, CreateAPI):
    """API endpoint for removing (uninstalling) items from this item."""

    serializer_class = StockSerializers.UninstallStockItemSerializer


class StockItemConvert(StockItemContextMixin, CreateAPI):
    """API endpoint for converting a stock item to a variant part."""

    serializer_class = StockSerializers.ConvertStockItemSerializer


@extend_schema(responses={201: StockSerializers.StockItemSerializer(many=True)})
class StockItemDisassemble(StockItemContextMixin, CreateAPI):
    """API endpoint for disassembling a stock item into its component parts.

    The components are generated based on the BOM lines provided in the request,
    which must be valid BOM lines for the part associated with the stock item.
    """

    serializer_class = StockSerializers.DisassembleStockItemSerializer
    pagination_class = None

    def create(self, request, *args, **kwargs):
        """Disassemble the provided StockItem."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Perform the actual disassembly step
        items = serializer.save()

        queryset = StockSerializers.StockItemSerializer.annotate_queryset(
            StockItem.objects.filter(pk__in=[item.pk for item in items])
        )

        response = StockSerializers.StockItemSerializer(
            queryset, many=True, context=self.get_serializer_context()
        )

        return Response(response.data, status=status.HTTP_201_CREATED)


class StockAdjustView(CreateAPI):
    """A generic class for handling stocktake actions.

    Subclasses exist for:

    - StockCount: count stock items
    - StockAdd: add stock items
    - StockRemove: remove stock items
    - StockTransfer: transfer stock items
    """

    queryset = StockItem.objects.none()

    # Action endpoints use plain serializers, so the required role must be explicit
    role_required = 'stock.change'

    def get_serializer_context(self):
        """Extend serializer context."""
        context = super().get_serializer_context()
        context['request'] = self.request

        return context


class StockChangeStatus(StockAdjustView):
    """API endpoint to change the status code of multiple StockItem objects."""

    serializer_class = StockSerializers.StockChangeStatusSerializer


class StockCount(StockAdjustView):
    """Endpoint for counting stock (performing a stocktake)."""

    serializer_class = StockSerializers.StockCountSerializer


class StockAdd(StockAdjustView):
    """Endpoint for adding a quantity of stock to an existing StockItem."""

    serializer_class = StockSerializers.StockAddSerializer


class StockRemove(StockAdjustView):
    """Endpoint for removing a quantity of stock from an existing StockItem."""

    serializer_class = StockSerializers.StockRemoveSerializer


class StockTransfer(StockAdjustView):
    """API endpoint for performing stock movements."""

    serializer_class = StockSerializers.StockTransferSerializer


class StockReturn(StockAdjustView):
    """API endpoint for returning items into stock.

    This API endpoint is for items that are initially considered "not in stock",
    and the user wants to return them to stock, marking them as
    "available" for further consumption or sale.
    """

    serializer_class = StockSerializers.StockReturnSerializer


class StockAssign(CreateAPI):
    """API endpoint for assigning stock to a particular customer."""

    queryset = StockItem.objects.all()
    serializer_class = StockSerializers.StockAssignmentSerializer
    role_required = 'stock.change'

    def get_serializer_context(self):
        """Extend serializer context."""
        ctx = super().get_serializer_context()
        ctx['request'] = self.request

        return ctx


class StockMerge(CreateAPI):
    """API endpoint for merging multiple stock items."""

    queryset = StockItem.objects.none()
    serializer_class = StockSerializers.StockMergeSerializer
    role_required = 'stock.change'

    def get_serializer_context(self):
        """Extend serializer context."""
        ctx = super().get_serializer_context()
        ctx['request'] = self.request
        return ctx


def annotate_effective_owner(queryset):
    """Ensure that a StockItem or StockLocation queryset has the 'effective_owner' annotation.

    The annotation is usually provided by the serializer annotate_queryset() method,
    but is added here if it is missing.
    """
    if 'effective_owner' in queryset.query.annotations:
        return queryset

    if queryset.model is StockLocation:
        annotation = stock.filters.annotate_location_owner()
    else:
        annotation = stock.filters.annotate_item_owner()

    return queryset.annotate(effective_owner=annotation)


def filter_owned_by_user(queryset, user, value: bool):
    """Filter a StockItem or StockLocation queryset by "effective" owners matching a user.

    Arguments:
        queryset: The queryset to filter
        user: The user to match (directly, or via any of their groups)
        value: If True, include matching items; if False, exclude them
    """
    owners = [owner.pk for owner in Owner.get_owners_matching_user(user)]
    queryset = annotate_effective_owner(queryset)

    if value:
        return queryset.filter(effective_owner__in=owners)

    # Items with no effective owner must be included explicitly,
    # as SQL NULL never matches the negated IN clause
    return queryset.filter(
        Q(effective_owner__isnull=True) | ~Q(effective_owner__in=owners)
    ).distinct()


class StockLocationFilter(FilterSet):
    """Base class for custom API filters for the StockLocation endpoint."""

    class Meta:
        """Meta class options for this filterset."""

        model = StockLocation
        fields = ['name', 'structural', 'external', 'exclude_from_stock']

    location_type = rest_filters.ModelChoiceFilter(
        queryset=StockLocationType.objects.all(), field_name='location_type'
    )

    owner = rest_filters.ModelChoiceFilter(
        queryset=Owner.objects.all(),
        label=_('Owner'),
        method='filter_owner',
        help_text=_(
            'Filter by owner (including owners inherited from parent locations)'
        ),
    )

    def filter_owner(self, queryset, name, owner):
        """Filter by the "effective" owner of the location."""
        return annotate_effective_owner(queryset).filter(effective_owner=owner.pk)

    owned_by_me = rest_filters.BooleanFilter(
        label=_('Owned by me'),
        method='filter_owned_by_me',
        help_text=_('Filter by locations owned by the current user (or their groups)'),
    )

    def filter_owned_by_me(self, queryset, name, value):
        """Filter by locations owned by the current user, or one of their groups."""
        return filter_owned_by_user(queryset, self.request.user, str2bool(value))

    has_location_type = rest_filters.BooleanFilter(
        label='has_location_type', method='filter_has_location_type'
    )

    def filter_has_location_type(self, queryset, name, value):
        """Filter by whether or not the location has a location type."""
        if str2bool(value):
            return queryset.exclude(location_type=None)
        return queryset.filter(location_type=None)

    depth = rest_filters.NumberFilter(
        label=_('Depth'), method='filter_depth', help_text=_('Filter by location depth')
    )

    def filter_depth(self, queryset, name, value):
        """Filter by the "depth" of the StockLocation.

        - This filter is used to limit the depth of the location tree
        - If the "parent" filter is also provided, the depth is calculated from the parent location
        """
        parent = self.data.get('parent', None)

        # Only filter if the parent filter is *not* provided
        if not parent:
            queryset = queryset.filter(level__lte=value)

        return queryset

    top_level = rest_filters.BooleanFilter(
        label=_('Top Level'),
        method='filter_top_level',
        help_text=_('Filter by top-level locations'),
    )

    def filter_top_level(self, queryset, name, value):
        """Filter by top-level locations."""
        cascade = str2bool(self.data.get('cascade', False))

        if value and not cascade:
            return queryset.filter(parent=None)

        return queryset

    cascade = rest_filters.BooleanFilter(
        label=_('Cascade'),
        method='filter_cascade',
        help_text=_('Include sub-locations in filtered results'),
    )

    def filter_cascade(self, queryset, name, value):
        """Filter by whether to include sub-locations in the filtered results.

        Note: If the "parent" filter is provided, we offload the logic to that method.
        """
        parent = self.data.get('parent', None)
        top_level = str2bool(self.data.get('top_level', None))

        # If the parent is *not* provided, update the results based on the "cascade" value
        if (not parent or top_level) and not value:
            # If "cascade" is False, only return top-level location
            queryset = queryset.filter(parent=None)

        return queryset

    parent = rest_filters.ModelChoiceFilter(
        queryset=StockLocation.objects.all(),
        method='filter_parent',
        label=_('Parent Location'),
        help_text=_('Filter by parent location'),
    )

    def filter_parent(self, queryset, name, value):
        """Filter by parent location.

        Note that the filtering behavior here varies,
        depending on whether the 'cascade' value is set.

        So, we have to check the "cascade" value here.
        """
        parent = value
        depth = self.data.get('depth', None)
        cascade = str2bool(self.data.get('cascade', False))

        if cascade:
            # Return recursive sub-locations
            queryset = queryset.filter(
                parent__in=parent.get_descendants(include_self=True)
            )
        else:
            # Return only direct children
            queryset = queryset.filter(parent=parent)

        if depth is not None:
            # Filter by depth from parent
            depth = int(depth)
            queryset = queryset.filter(level__lte=parent.level + depth)

        return queryset

    tag_name = common.filters.TagsFilter()


class StockLocationMixin(SerializerContextMixin):
    """Mixin class for StockLocation API endpoints."""

    queryset = StockLocation.objects.all()
    serializer_class = StockSerializers.LocationSerializer

    def get_queryset(self, *args, **kwargs):
        """Return annotated queryset for the StockLocationList endpoint."""
        queryset = super().get_queryset(*args, **kwargs)
        queryset = StockSerializers.LocationSerializer.annotate_queryset(queryset)
        return queryset


class StockLocationOutputOptions(OutputConfiguration):
    """Output options for StockLocation serializers."""

    OPTIONS = [
        InvenTreeOutputOption(
            description='Include detailed information about the BOM item linked to this build line.',
            flag='path_detail',
        )
    ]


@search_provider(ref_names=['stocklocation'])
class StockLocationList(
    DataExportViewMixin,
    BulkUpdateMixin,
    StockLocationMixin,
    OutputOptionsMixin,
    ListCreateAPI,
):
    """API endpoint for list view of StockLocation objects.

    - GET: Return list of StockLocation objects
    - POST: Create a new StockLocation
    """

    filterset_class = StockLocationFilter
    filter_backends = SEARCH_ORDER_FILTER
    output_options = StockLocationOutputOptions

    search_fields = ['name', 'description', 'pathstring', 'tags__name', 'tags__slug']

    ordering_fields = ['name', 'pathstring', 'items', 'level', 'tree_id', 'lft']

    ordering = ['tree_id', 'lft', 'name']


class StockLocationDetail(
    StockLocationMixin, OutputOptionsMixin, CustomRetrieveUpdateDestroyAPI
):
    """API endpoint for detail view of StockLocation object."""

    output_options = StockLocationOutputOptions

    def destroy(self, request, *args, **kwargs):
        """Delete a Stock location instance via the API."""
        serializer = StockSerializers.LocationDeleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        delete_stock_items = InvenTree.helpers.str2bool(
            serializer.validated_data.get('delete_stock_items', False)
        )

        delete_sub_locations = InvenTree.helpers.str2bool(
            serializer.validated_data.get('delete_sub_locations', False)
        )

        return super().destroy(
            request,
            *args,
            **{
                **kwargs,
                'delete_sub_locations': delete_sub_locations,
                'delete_stock_items': delete_stock_items,
            },
        )


class LocationTreeFilter(FilterSet):
    """Custom filterset class for the StockLocationTree endpoint."""

    class Meta:
        """Metaclass options for this filterset."""

        model = StockLocation
        fields = ['parent', 'tree_id', 'level']

    max_level = rest_filters.NumberFilter(
        label=_('Max Level'),
        method='filter_max_level',
        help_text=_('Limit the depth of the category tree'),
    )

    def filter_max_level(self, queryset, name, value):
        """Filter by the maximum depth of the category tree."""
        return queryset.filter(level__lte=value)


class StockLocationTree(TreeMixin, ListAPI):
    """API endpoint for accessing a list of StockLocation objects, ready for rendering as a tree."""

    model_class = StockLocation
    queryset = StockLocation.objects.all()
    serializer_class = StockSerializers.LocationTreeSerializer
    filterset_class = LocationTreeFilter
    ordering_fields = ['level', 'name', 'sublocations']

    def get_queryset(self, *args, **kwargs):
        """Return annotated queryset for the StockLocationTree endpoint."""
        queryset = super().get_queryset(*args, **kwargs)
        queryset = StockSerializers.LocationTreeSerializer.annotate_queryset(queryset)
        return queryset


class StockLocationTypeOutputOptions(OutputConfiguration):
    """Output options for the stock location type endpoints."""

    OPTIONS = [
        InvenTreeOutputOption(
            flag='parameters', description='Include parameters for each location type'
        )
    ]


class StockLocationTypeMixin:
    """Shared configuration for the stock location type endpoints."""

    queryset = StockLocationType.objects.all()
    serializer_class = StockSerializers.StockLocationTypeSerializer

    def get_serializer_class(self):
        """Include optional parameter data only on read requests."""
        request = getattr(self, 'request', None)
        if request is not None and request.method not in SAFE_METHODS:
            return StockSerializers.StockLocationTypeBriefSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        """Include the number of locations assigned to each type."""
        return self.serializer_class.annotate_queryset(super().get_queryset())


class StockLocationTypeList(StockLocationTypeMixin, OutputOptionsMixin, ListCreateAPI):
    """API endpoint for a list of StockLocationType objects.

    - GET: Return a list of all StockLocationType objects
    - POST: Create a StockLocationType
    """

    filter_backends = SEARCH_ORDER_FILTER
    output_options = StockLocationTypeOutputOptions

    ordering_fields = ['name', 'location_count', 'icon']

    ordering = ['-location_count']

    search_fields = ['name', 'description']


class StockLocationTypeDetail(
    StockLocationTypeMixin, OutputOptionsMixin, RetrieveUpdateDestroyAPI
):
    """API detail endpoint for a StockLocationType object.

    - GET: return a single StockLocationType
    - PUT: update a StockLocationType
    - PATCH: partial update a StockLocationType
    - DELETE: delete a StockLocationType
    """

    output_options = StockLocationTypeOutputOptions


def user_can_view_costs(user) -> bool:
    """Return True if the user may filter or order stock items by cost data."""
    if user is None or not user.is_authenticated:
        return False

    return check_user_role(user, RuleSetEnum.PRICING, 'view')


class StockFilter(FilterSet):
    """FilterSet for StockItem LIST API."""

    class Meta:
        """Metaclass options for this filterset."""

        model = StockItem

        # Simple filter filters
        fields = [
            'supplier_part',
            'parent',
            'belongs_to',
            'build',
            'customer',
            'consumed_by',
            'sales_order',
            'purchase_order',
            'tags__name',
            'tags__slug',
        ]

    # Relationship filters
    owner = rest_filters.ModelChoiceFilter(
        queryset=Owner.objects.all(),
        label=_('Owner'),
        method='filter_owner',
        help_text=_('Filter by owner (including owners inherited from the location)'),
    )

    def filter_owner(self, queryset, name, owner):
        """Filter by the "effective" owner of the stock item.

        Matches items where:
        - The item owner matches; or
        - The item has no owner, and the effective owner of its location matches
        """
        return annotate_effective_owner(queryset).filter(effective_owner=owner.pk)

    owned_by_me = rest_filters.BooleanFilter(
        label=_('Owned by me'),
        method='filter_owned_by_me',
        help_text=_('Filter by stock owned by the current user (or their groups)'),
    )

    def filter_owned_by_me(self, queryset, name, value):
        """Filter by stock owned by the current user, or one of their groups."""
        return filter_owned_by_user(queryset, self.request.user, str2bool(value))

    manufacturer = rest_filters.ModelChoiceFilter(
        label='Manufacturer',
        queryset=Company.objects.all(),
        method='filter_manufacturer',
    )

    @extend_schema_field(OpenApiTypes.INT)
    def filter_manufacturer(self, queryset, name, company):
        """Filter by manufacturer."""
        return queryset.filter(
            Q(supplier_part__manufacturer_part__manufacturer__is_manufacturer=True)
            & Q(supplier_part__manufacturer_part__manufacturer=company)
        )

    manufacturer_part = rest_filters.ModelChoiceFilter(
        label=_('Manufacturer Part'),
        queryset=ManufacturerPart.objects.all(),
        field_name='supplier_part__manufacturer_part',
    )

    supplier = rest_filters.ModelChoiceFilter(
        label=_('Supplier'),
        queryset=Company.objects.filter(is_supplier=True),
        field_name='supplier_part__supplier',
    )

    project_code = rest_filters.ModelChoiceFilter(
        queryset=common.models.ProjectCode.objects.all(),
        field_name='project_code',
        label=_('Project Code'),
    )

    has_project_code = rest_filters.BooleanFilter(
        label=_('Has Project Code'), method='filter_has_project_code'
    )

    def filter_has_project_code(self, queryset, name, value):
        """Filter by whether or not the stock item has a project code."""
        if str2bool(value):
            return queryset.exclude(project_code=None)
        return queryset.filter(project_code=None)

    include_variants = rest_filters.BooleanFilter(
        label=_('Include Variants'), method='filter_include_variants'
    )

    def filter_include_variants(self, queryset, name, value):
        """Filter by whether or not to include variants of the selected part.

        Note:
        - This filter does nothing by itself, and requires the 'part' filter to be set.
        - Refer to the 'filter_part' method for more information.
        """
        return queryset

    part = rest_filters.ModelChoiceFilter(
        label=_('Part'), queryset=Part.objects.all(), method='filter_part'
    )

    def filter_part(self, queryset, name, part):
        """Filter StockItem list by provided Part instance.

        Note:
        - If "part" is a variant, include all variants of the selected part
        - Otherwise, filter by the selected part
        """
        include_variants = str2bool(self.data.get('include_variants', True))

        if include_variants:
            return queryset.filter(part__in=part.get_descendants(include_self=True))
        else:
            return queryset.filter(part=part)

    # Part name filters
    name = rest_filters.CharFilter(
        label=_('Part name (case insensitive)'),
        field_name='part__name',
        lookup_expr='iexact',
    )

    name_contains = rest_filters.CharFilter(
        label=_('Part name contains (case insensitive)'),
        field_name='part__name',
        lookup_expr='icontains',
    )

    name_regex = rest_filters.CharFilter(
        label=_('Part name (regex)'),
        field_name='part__name',
        lookup_expr='iregex',
        validators=[validate_regex],
    )

    # Part IPN filters
    IPN = rest_filters.CharFilter(
        label=_('Part IPN (case insensitive)'),
        field_name='part__IPN',
        lookup_expr='iexact',
    )

    IPN_contains = rest_filters.CharFilter(
        label=_('Part IPN contains (case insensitive)'),
        field_name='part__IPN',
        lookup_expr='icontains',
    )

    IPN_regex = rest_filters.CharFilter(
        label=_('Part IPN (regex)'),
        field_name='part__IPN',
        lookup_expr='iregex',
        validators=[validate_regex],
    )

    # Part attribute filters
    assembly = rest_filters.BooleanFilter(
        label=_('Assembly'), field_name='part__assembly'
    )

    active = rest_filters.BooleanFilter(label=_('Active'), field_name='part__active')
    salable = rest_filters.BooleanFilter(label=_('Salable'), field_name='part__salable')

    min_stock = rest_filters.NumberFilter(
        label=_('Minimum stock'), field_name='quantity', lookup_expr='gte'
    )

    max_stock = rest_filters.NumberFilter(
        label=_('Maximum stock'), field_name='quantity', lookup_expr='lte'
    )

    status = rest_filters.NumberFilter(label=_('Status Code'), method='filter_status')

    def filter_status(self, queryset, name, value):
        """Filter by integer status code.

        Note: Also account for the possibility of a custom status code.
        """
        q1 = Q(status=value, status_custom_key__isnull=True)
        q2 = Q(status_custom_key=value)

        return queryset.filter(q1 | q2).distinct()

    allocated = rest_filters.BooleanFilter(
        label='Is Allocated', method='filter_allocated'
    )

    def filter_allocated(self, queryset, name, value):
        """Filter by whether or not the stock item is 'allocated'."""
        if str2bool(value):
            # Filter StockItem with either build allocations or transfer order allocations or sales order allocations
            return queryset.filter(
                Q(sales_order_allocations__isnull=False)
                | Q(transfer_order_allocations__isnull=False)
                | Q(allocations__isnull=False)
            ).distinct()
        # Filter StockItem without build allocations or transfer order allocations or sales order allocations
        return queryset.filter(
            Q(sales_order_allocations__isnull=True)
            & Q(transfer_order_allocations__isnull=True)
            & Q(allocations__isnull=True)
        )

    expired = rest_filters.BooleanFilter(label='Expired', method='filter_expired')

    def filter_expired(self, queryset, name, value):
        """Filter by whether or not the stock item has expired."""
        if not stock_expiry_enabled():
            return queryset

        if str2bool(value):
            return queryset.filter(StockItem.get_expired_filter())
        return queryset.exclude(StockItem.get_expired_filter())

    external = rest_filters.BooleanFilter(
        label=_('External Location'), method='filter_external'
    )

    def filter_external(self, queryset, name, value):
        """Filter by whether or not the stock item is located in an external location."""
        if str2bool(value):
            return queryset.filter(location__external=True)
        return queryset.exclude(location__external=True)

    exclude_from_stock = rest_filters.BooleanFilter(
        label=_('Exclude from Stock'), method='filter_exclude_from_stock'
    )

    def filter_exclude_from_stock(self, queryset, name, value):
        """Filter by whether or not the stock item is located in an exclude_from_stock location."""
        if str2bool(value):
            return queryset.filter(location__exclude_from_stock=True)
        return queryset.exclude(location__exclude_from_stock=True)

    in_stock = rest_filters.BooleanFilter(label='In Stock', method='filter_in_stock')

    def filter_in_stock(self, queryset, name, value):
        """Filter by if item is in stock."""
        if str2bool(value):
            return queryset.filter(StockItem.IN_STOCK_FILTER)
        return queryset.exclude(StockItem.IN_STOCK_FILTER)

    available = rest_filters.BooleanFilter(label='Available', method='filter_available')

    def filter_available(self, queryset, name, value):
        """Filter by whether the StockItem is "available" or not.

        Here, "available" means that the allocated quantity is less than the total quantity
        """
        if str2bool(value):
            # The 'quantity' field is greater than the calculated 'allocated' field
            # Note that the item must also be "in stock"
            return queryset.filter(StockItem.IN_STOCK_FILTER).filter(
                Q(quantity__gt=F('allocated'))
            )
        # The 'quantity' field is less than (or equal to) the calculated 'allocated' field
        return queryset.filter(Q(quantity__lte=F('allocated')))

    batch = rest_filters.CharFilter(
        label='Batch code filter (case insensitive)', lookup_expr='iexact'
    )

    batch_regex = rest_filters.CharFilter(
        label='Batch code filter (regex)',
        field_name='batch',
        lookup_expr='iregex',
        validators=[validate_regex],
    )

    is_building = rest_filters.BooleanFilter(label='In production')

    # Serial number filtering
    serial_gte = rest_filters.NumberFilter(
        label='Serial number GTE', field_name='serial_int', lookup_expr='gte'
    )
    serial_lte = rest_filters.NumberFilter(
        label='Serial number LTE', field_name='serial_int', lookup_expr='lte'
    )

    serial = rest_filters.CharFilter(
        label='Serial number', field_name='serial', lookup_expr='exact'
    )

    serialized = rest_filters.BooleanFilter(
        label='Has serial number', method='filter_serialized'
    )

    def filter_serialized(self, queryset, name, value):
        """Filter by whether the StockItem has a serial number (or not)."""
        q = Q(serial=None) | Q(serial='')

        if str2bool(value):
            return queryset.exclude(q)

        return queryset.filter(q).distinct()

    has_batch = rest_filters.BooleanFilter(
        label='Has batch code', method='filter_has_batch'
    )

    def filter_has_batch(self, queryset, name, value):
        """Filter by whether the StockItem has a batch code (or not)."""
        q = Q(batch=None) | Q(batch='')

        if str2bool(value):
            return queryset.exclude(q)

        return queryset.filter(q).distinct()

    tracked = rest_filters.BooleanFilter(label='Tracked', method='filter_tracked')

    def filter_tracked(self, queryset, name, value):
        """Filter by whether this stock item is *tracked*.

        Meaning either:
        - It has a serial number
        - It has a batch code
        """
        q_batch = Q(batch=None) | Q(batch='')
        q_serial = Q(serial=None) | Q(serial='')

        if str2bool(value):
            return queryset.exclude(q_batch & q_serial)

        return queryset.filter(q_batch).filter(q_serial).distinct()

    consumed = rest_filters.BooleanFilter(
        label=_('Consumed by Build Order'), method='filter_consumed'
    )

    def filter_consumed(self, queryset, name, value):
        """Filter by whether the stock item has been consumed by a build order."""
        if str2bool(value):
            return queryset.filter(consumed_by__isnull=False)
        return queryset.filter(consumed_by__isnull=True)

    installed = rest_filters.BooleanFilter(
        label=_('Installed in other stock item'), method='filter_installed'
    )

    def filter_installed(self, queryset, name, value):
        """Filter stock items by "belongs_to" field being empty."""
        if str2bool(value):
            return queryset.exclude(belongs_to=None)
        return queryset.filter(belongs_to=None)

    has_installed_items = rest_filters.BooleanFilter(
        label='Has installed items', method='filter_has_installed'
    )

    def filter_has_installed(self, queryset, name, value):
        """Filter stock items by "belongs_to" field being empty."""
        if str2bool(value):
            return queryset.filter(installed_items__gt=0)
        return queryset.filter(installed_items=0)

    has_child_items = rest_filters.BooleanFilter(
        label='Has child items', method='filter_has_child_items'
    )

    def filter_has_child_items(self, queryset, name, value):
        """Filter stock items by "belongs_to" field being empty."""
        if str2bool(value):
            return queryset.filter(child_items__gt=0)
        return queryset.filter(child_items=0)

    sent_to_customer = rest_filters.BooleanFilter(
        label='Sent to customer', method='filter_sent_to_customer'
    )

    def filter_sent_to_customer(self, queryset, name, value):
        """Filter by sent to customer."""
        if str2bool(value):
            return queryset.exclude(customer=None)
        return queryset.filter(customer=None)

    depleted = rest_filters.BooleanFilter(label='Depleted', method='filter_depleted')

    def filter_depleted(self, queryset, name, value):
        """Filter by depleted items."""
        if str2bool(value):
            return queryset.filter(quantity__lte=0)
        return queryset.exclude(quantity__lte=0)

    has_unit_cost = rest_filters.BooleanFilter(
        label=_('Has unit cost'), method='filter_has_unit_cost'
    )

    def filter_has_unit_cost(self, queryset, name, value):
        """Filter by whether the stock item has a (calculated) unit cost.

        Cost data is only available to users with the 'pricing' view role -
        for any other user, this filter is ignored.
        """
        if not user_can_view_costs(getattr(self.request, 'user', None)):
            return queryset

        has_cost = Q(cost__min_cost__isnull=False) | Q(cost__max_cost__isnull=False)

        if str2bool(value):
            return queryset.filter(has_cost)
        return queryset.exclude(has_cost)

    incomplete_cost = rest_filters.BooleanFilter(
        label=_('Incomplete cost'), method='filter_incomplete_cost'
    )

    def filter_incomplete_cost(self, queryset, name, value):
        """Filter by whether the stock item has an incomplete cost.

        The cost is incomplete if any cost entry of the stock item could not be converted
        to the default currency (so the unit cost only covers part of the cost).
        Stock items without any cost entries are not incomplete.

        Cost data is only available to users with the 'pricing' view role -
        for any other user, this filter is ignored.
        """
        if not user_can_view_costs(getattr(self.request, 'user', None)):
            return queryset

        incomplete = Q(cost__incomplete=True)

        if str2bool(value):
            return queryset.filter(incomplete)
        return queryset.exclude(incomplete)

    category = rest_filters.ModelChoiceFilter(
        label=_('Category'),
        queryset=PartCategory.objects.all(),
        method='filter_category',
    )

    @extend_schema_field(OpenApiTypes.INT)
    def filter_category(self, queryset, name, category):
        """Filter based on part category."""
        child_categories = category.get_descendants(include_self=True)

        return queryset.filter(part__category__in=child_categories)

    bom_item = rest_filters.ModelChoiceFilter(
        label=_('BOM Item'), queryset=BomItem.objects.all(), method='filter_bom_item'
    )

    @extend_schema_field(OpenApiTypes.INT)
    def filter_bom_item(self, queryset, name, bom_item):
        """Filter based on BOM item."""
        return queryset.filter(bom_item.get_stock_filter())

    part_tree = rest_filters.ModelChoiceFilter(
        label=_('Part Tree'), queryset=Part.objects.all(), method='filter_part_tree'
    )

    @extend_schema_field(OpenApiTypes.INT)
    def filter_part_tree(self, queryset, name, part_tree):
        """Filter based on part tree."""
        return queryset.filter(part__tree_id=part_tree.tree_id)

    company = rest_filters.ModelChoiceFilter(
        label=_('Company'), queryset=Company.objects.all(), method='filter_company'
    )

    @extend_schema_field(OpenApiTypes.INT)
    def filter_company(self, queryset, name, company):
        """Filter by company (either manufacturer or supplier)."""
        return queryset.filter(
            Q(supplier_part__supplier=company)
            | Q(supplier_part__manufacturer_part__manufacturer=company)
        ).distinct()

    created_before = InvenTreeDateFilter(
        label=_('Created before'), field_name='creation_date', lookup_expr='lt'
    )

    created_after = InvenTreeDateFilter(
        label=_('Created after'), field_name='creation_date', lookup_expr='gt'
    )

    updated_before = InvenTreeDateFilter(
        label=_('Updated before'), field_name='updated', lookup_expr='lt'
    )

    updated_after = InvenTreeDateFilter(
        label=_('Updated after'), field_name='updated', lookup_expr='gt'
    )

    stocktake_before = InvenTreeDateFilter(
        label=_('Stocktake Before'), field_name='stocktake_date', lookup_expr='lt'
    )

    stocktake_after = InvenTreeDateFilter(
        label=_('Stocktake After'), field_name='stocktake_date', lookup_expr='gt'
    )

    has_stocktake = rest_filters.BooleanFilter(
        label=_('Has Stocktake Date'), method='filter_has_stocktake'
    )

    def filter_has_stocktake(self, queryset, name, value):
        """Filter by whether or not the StockItem has a stocktake date."""
        if str2bool(value):
            return queryset.exclude(stocktake_date=None)
        return queryset.filter(stocktake_date=None)

    # Stock "expiry" filters
    expiry_before = InvenTreeDateFilter(
        label=_('Expiry date before'), field_name='expiry_date', lookup_expr='lt'
    )

    expiry_after = InvenTreeDateFilter(
        label=_('Expiry date after'), field_name='expiry_date', lookup_expr='gt'
    )

    stale = rest_filters.BooleanFilter(label=_('Stale'), method='filter_stale')

    def filter_stale(self, queryset, name, value):
        """Filter by stale stock items."""
        stale_filter = StockItem.get_stale_filter()

        if stale_filter is None:
            # Stale stock detection is disabled: no items are stale
            return queryset.none() if str2bool(value) else queryset

        if str2bool(value):
            return queryset.filter(stale_filter)
        else:
            return queryset.exclude(stale_filter)

    cascade = rest_filters.BooleanFilter(
        method='filter_cascade',
        label=_('Cascade Locations'),
        help_text=_('If true, include items in child locations of the given location'),
    )

    location = NumberOrNullFilter(
        method='filter_location',
        label=_('Location'),
        help_text=_("Filter by numeric Location ID or the literal 'null'"),
    )

    def filter_cascade(self, queryset, name, value):
        """Dummy filter method for 'cascade'.

        - Ensures 'cascade' appears in API documentation
        - Does NOT actually filter the queryset directly
        """
        return queryset

    def filter_location(self, queryset, name, value):
        """Filter for location that also applies cascade logic."""
        cascade = str2bool(self.data.get('cascade', True))

        if value == 'null':
            if not cascade:
                return queryset.filter(location=None)
            return queryset

        if not cascade:
            return queryset.filter(location=value)

        try:
            loc_obj = StockLocation.objects.get(pk=value)
        except StockLocation.DoesNotExist:
            return queryset

        children = loc_obj.getUniqueChildren()
        return queryset.filter(location__in=children)

    tag_name = common.filters.TagsFilter()


class StockApiMixin(SerializerContextMixin):
    """Mixin class for StockItem API endpoints."""

    serializer_class = StockSerializers.StockItemSerializer
    queryset = StockItem.objects.all()

    def get_queryset(self, *args, **kwargs):
        """Annotate queryset."""
        queryset = super().get_queryset(*args, **kwargs)
        queryset = StockSerializers.StockItemSerializer.annotate_queryset(queryset)

        return queryset

    def get_serializer_context(self):
        """Extend serializer context."""
        ctx = super().get_serializer_context()
        ctx['user'] = getattr(self.request, 'user', None)

        return ctx


class StockOutputOptions(OutputConfiguration):
    """Output options for StockItem serializers."""

    OPTIONS = [
        InvenTreeOutputOption('part_detail', default=True),
        InvenTreeOutputOption('path_detail'),
        InvenTreeOutputOption('supplier_part_detail'),
        InvenTreeOutputOption('location_detail'),
        InvenTreeOutputOption('project_code_detail', default=True),
        InvenTreeOutputOption('tests'),
        InvenTreeOutputOption('consumed_by_detail'),
    ]


@search_provider(ref_names=['stockitem'])
class StockList(
    DataExportViewMixin,
    BulkUpdateMixin,
    StockApiMixin,
    OutputOptionsMixin,
    ListCreateDestroyAPIView,
):
    """API endpoint for list view of Stock objects.

    - GET: Return a list of all StockItem objects (with optional query filters)
    - POST: Create a new StockItem
    - DELETE: Delete multiple StockItem objects
    """

    filterset_class = StockFilter
    output_options = StockOutputOptions

    def create(self, request, *args, **kwargs):
        """Create a new StockItem object via the API.

        We override the default 'create' implementation.

        If a location is *not* specified, but the linked *part* has a default location,
        we can pre-fill the location automatically.
        """
        user = request.user

        # Copy the request data, to side-step "mutability" issues
        data = OrderedDict()
        # Update with cleaned input data
        data.update(self.clean_data(request.data))

        quantity = data.get('quantity', None)

        if quantity is None:
            raise ValidationError({'quantity': _('Quantity is required')})

        try:
            part = Part.objects.get(pk=data.get('part', None))
        except (ValueError, Part.DoesNotExist):
            raise ValidationError({'part': _('Valid part must be supplied')})

        location = data.get('location', None)
        # Override location if not specified
        if location is None and part.default_location:
            data['location'] = part.default_location.pk

        expiry_date = data.get('expiry_date', None)

        # An expiry date was *not* specified - try to infer it!
        # The default expiry is only applied if the stock expiry feature is enabled
        if expiry_date is None and part.default_expiry > 0 and stock_expiry_enabled():
            data['expiry_date'] = InvenTree.helpers.current_date() + timedelta(
                days=part.default_expiry
            )

        # Attempt to extract serial numbers from submitted data
        serials = None

        # Check if a set of serial numbers was provided
        serial_numbers = data.pop('serial_numbers', '')

        # Exclude 'serial' from submitted data
        # We use 'serial_numbers' for item creation
        data.pop('serial', None)

        # Check if the supplier_part has a package size defined, which is not 1
        if supplier_part_id := data.get('supplier_part', None):
            try:
                supplier_part = SupplierPart.objects.get(pk=supplier_part_id)
            except Exception:
                raise ValidationError({
                    'supplier_part': _('The given supplier part does not exist')
                })

            if supplier_part.base_quantity() != 1:
                # Skip this check if pack size is 1 - makes no difference
                # use_pack_size = True -> Multiply quantity by pack size
                # use_pack_size = False -> Use quantity as is
                if 'use_pack_size' not in data:
                    raise ValidationError({
                        'use_pack_size': _(
                            'The supplier part has a pack size defined, but flag use_pack_size not set'
                        )
                    })
                elif bool(data.get('use_pack_size')):
                    quantity = data['quantity'] = supplier_part.base_quantity(quantity)

        # Now remove the flag from data, so that it doesn't interfere with saving
        # Do this regardless of results above
        data.pop('use_pack_size', None)

        # Extract 'status' flag from data
        status_raw = data.pop('status', None)
        status_custom = data.pop('status_custom_key', None)
        status_value = status_custom or status_raw

        part.validate_serial_required(serial_numbers, field='serial_numbers')

        # Assign serial numbers for a trackable part
        if serial_numbers:
            if not part.trackable:
                raise ValidationError({
                    'serial_numbers': [
                        _('Serial numbers cannot be supplied for a non-trackable part')
                    ]
                })

            # If serial numbers are specified, check that they match!
            try:
                serials = extract_serial_numbers(
                    serial_numbers, quantity, part.get_latest_serial_number(), part=part
                )

                # Determine if any of the specified serial numbers are invalid
                # Note "invalid" means either they already exist, or do not pass custom rules
                invalid = []
                errors = []

                try:
                    invalid = part.find_conflicting_serial_numbers(serials)
                except DjangoValidationError as exc:
                    if hasattr(exc, 'messages'):
                        errors.extend(exc.messages)
                    elif hasattr(exc, 'message'):
                        errors.append(exc.message)

                if len(invalid) > 0:
                    msg = _('The following serial numbers already exist or are invalid')
                    msg += ' : '
                    msg += ','.join([str(e) for e in invalid])

                    errors.append(msg)

                if len(errors) > 0:
                    raise ValidationError({'serial_numbers': errors})

            except DjangoValidationError as e:
                raise ValidationError({
                    'quantity': e.messages,
                    'serial_numbers': e.messages,
                })

        if serials is not None:
            """If the stock item is going to be serialized, set the quantity to 1."""
            data['quantity'] = 1

            if part.is_serial_required:
                # The provided data must include a serial number to be considered valid
                data['serial'] = serials[0]

        # De-serialize the provided data
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)

        # Extract 'duplicate' options (if provided) - these are not valid model fields
        duplicate = serializer.validated_data.pop('duplicate', None)

        # Extract location information
        location = serializer.validated_data.get('location', None)

        def apply_duplicate_options(items):
            """Apply any provided 'duplicate' options to the newly created StockItem(s)."""
            if not duplicate:
                return

            original = duplicate['original']

            for item in items:
                # copy_tests doesn't follow the copy_<x>_from() naming
                # convention (copyTestResultsFrom), so still needs
                # handling here - only copy_notes can go through the shared helper
                apply_duplicate_copy_options(item, duplicate, original, copy_notes=True)

                if duplicate.get('copy_tests', False):
                    item.copyTestResultsFrom(original)

            # Copy the (per unit) cost entries of the original item to every new item.
            # Note: No 'pricing' role is required - the costs are copied as part of creating
            # the stock, and are not exposed to the user
            if duplicate.get('copy_costs', True):
                from pricing.models import StockItemCostEntry

                StockItemCostEntry.objects.copy_costs(
                    (original, item) for item in items
                )

        with transaction.atomic():
            if serials:
                create_data = {**serializer.validated_data}

                if status_value:
                    # Resolve the (possibly custom) status before the items are created,
                    # so that each item is created with the correct status
                    status_item = StockItem()

                    if status_item.set_status(status_value):
                        create_data['status'] = status_item.status
                        create_data['status_custom_key'] = status_item.status_custom_key

                # Create multiple serialized StockItem objects
                # (recording a tracking event for each new item)
                items = StockItem._create_serial_numbers(
                    serials,
                    tracking=lambda item: {
                        'entry_type': StockHistoryCode.CREATED,
                        'user': user,
                        'deltas': {'status': status_value},
                        'quantity': float(item.quantity),
                    },
                    **create_data,
                )

                apply_duplicate_options(items)

                # Annotate the stock items with part information
                queryset = StockSerializers.StockItemSerializer.annotate_queryset(items)

                response = StockSerializers.StockItemSerializer(
                    queryset, many=True, context=self.get_serializer_context()
                )

                response_data = response.data

            else:
                # Create a single StockItem object
                # Note: This automatically creates a tracking entry
                item = StockItem(**serializer.validated_data)

                if status_value and not item.compare_status(status_value, exact=True):
                    item.set_status(status_value)

                item.save(user=user)
                item.refresh_from_db()

                apply_duplicate_options([item])

                response_data = [
                    StockSerializers.StockItemSerializer(
                        item, context=self.get_serializer_context()
                    ).data
                ]

        return Response(
            response_data,
            status=status.HTTP_201_CREATED,
            headers=self.get_success_headers(serializer.data),
        )

    filter_backends = SEARCH_ORDER_FILTER

    ordering_field_aliases = {
        'part': 'part__name',
        'location': 'location__pathstring',
        'IPN': 'part__IPN',
        'SKU': 'supplier_part__SKU',
        'MPN': 'supplier_part__manufacturer_part__MPN',
        'stock': ['quantity', 'serial_int', 'serial'],
        'unit_cost': 'cost__min_cost',
        'project_code': ['project_code__code'],
    }

    @property
    def ordering_fields(self) -> list:
        """Return the valid ordering fields for the requesting user.

        Ordering by cost data ('unit_cost') is only available to users with the 'pricing'
        view role - for any other user, it is ignored. If there is no request, or the API schema
        is being generated, all ordering fields are returned.
        """
        request = getattr(self, 'request', None)

        if (
            request is None
            or InvenTree.ready.isGeneratingSchema()
            or user_can_view_costs(getattr(request, 'user', None))
        ):
            return [*self.BASE_ORDERING_FIELDS, 'unit_cost']

        return list(self.BASE_ORDERING_FIELDS)

    BASE_ORDERING_FIELDS = [
        'batch',
        'location',
        'part',
        'part__name',
        'part__IPN',
        'project_code',
        'updated',
        'creation_date',
        'stocktake_date',
        'expiry_date',
        'packaging',
        'quantity',
        'stock',
        'status',
        'IPN',
        'SKU',
        'MPN',
    ]

    ordering = ['part__name', 'quantity', 'location']

    search_fields = [
        'serial',
        'batch',
        'location__name',
        'part__name',
        'part__IPN',
        'part__description',
        'project_code__code',
        'supplier_part__SKU',
        'supplier_part__supplier__name',
        'supplier_part__manufacturer_part__MPN',
        'supplier_part__manufacturer_part__manufacturer__name',
        'tags__name',
        'tags__slug',
    ]


class StockDetail(StockApiMixin, OutputOptionsMixin, RetrieveUpdateDestroyAPI):
    """API detail endpoint for a single StockItem instance."""

    output_options = StockOutputOptions


class StockItemSerialNumbers(RetrieveAPI):
    """View extra serial number information for a given stock item.

    Provides information on the "previous" and "next" stock items,
    based on the serial number of the given stock item.
    """

    queryset = StockItem.objects.all()
    serializer_class = StockSerializers.StockItemSerialNumbersSerializer


class StockItemTestResultMixin(SerializerContextMixin):
    """Mixin class for the StockItemTestResult API endpoints."""

    queryset = StockItemTestResult.objects.all()
    serializer_class = StockSerializers.StockItemTestResultSerializer

    def get_serializer_context(self):
        """Extend serializer context."""
        ctx = super().get_serializer_context()
        ctx['request'] = self.request
        return ctx


class StockItemTestResultOutputOptions(OutputConfiguration):
    """Output options for StockItemTestResult endpoint."""

    OPTIONS = [
        InvenTreeOutputOption(flag='user_detail'),
        InvenTreeOutputOption(flag='template_detail'),
    ]


class StockItemTestResultDetail(
    StockItemTestResultMixin, OutputOptionsMixin, RetrieveUpdateDestroyAPI
):
    """Detail endpoint for StockItemTestResult."""

    output_options = StockItemTestResultOutputOptions


class StockItemTestResultFilter(FilterSet):
    """API filter for the StockItemTestResult list."""

    class Meta:
        """Metaclass options."""

        model = StockItemTestResult

        # Simple filter fields
        fields = ['user', 'template', 'result', 'value']

    build = rest_filters.ModelChoiceFilter(
        label='Build', queryset=Build.objects.all(), field_name='stock_item__build'
    )

    part = rest_filters.ModelChoiceFilter(
        label='Part', queryset=Part.objects.all(), field_name='stock_item__part'
    )

    required = rest_filters.BooleanFilter(
        label='Required', field_name='template__required'
    )

    enabled = rest_filters.BooleanFilter(
        label='Enabled', field_name='template__enabled'
    )

    test = rest_filters.CharFilter(
        label='Test name (case insensitive)', method='filter_test_name'
    )

    def filter_test_name(self, queryset, name, value):
        """Filter by test name.

        This method is provided for legacy support,
        where the StockItemTestResult model had a "test" field.
        Now the "test" name is stored against the PartTestTemplate model
        """
        key = generateTestKey(value)
        return queryset.filter(template__key=key)

    include_installed = rest_filters.BooleanFilter(
        method='filter_include_installed',
        label=_('Include Installed'),
        help_text=_(
            'If true, include test results for items installed underneath the given stock item'
        ),
    )

    stock_item = rest_filters.NumberFilter(
        method='filter_stock_item',
        label=_('Stock Item'),
        help_text=_('Filter by numeric Stock Item ID'),
    )

    def filter_include_installed(self, queryset, name, value):
        """Dummy filter method for 'include_installed'.

        - Ensures 'include_installed' appears in API documentation
        - Does NOT actually filter the queryset directly
        - The actual logic is handled in filter_stock_item method
        """
        return queryset

    def filter_stock_item(self, queryset, name, value):
        """Filter for stock_item that also applies include_installed logic."""
        include_installed = str2bool(self.data.get('include_installed', False))

        try:
            item = StockItem.objects.get(pk=value)

        except StockItem.DoesNotExist:
            raise ValidationError({
                'stock_item': _('Stock item with ID {id} does not exist').format(
                    id=value
                )
            })

        items = [item]

        if include_installed:
            # Include items which are installed "underneath" this item
            # Note that this function is recursive!
            installed_items = item.get_installed_items(cascade=True)
            items += list(installed_items)

        return queryset.filter(stock_item__in=items)


class StockItemTestResultList(
    BulkCreateMixin,
    StockItemTestResultMixin,
    OutputOptionsMixin,
    ListCreateDestroyAPIView,
):
    """API endpoint for listing (and creating) a StockItemTestResult object."""

    filterset_class = StockItemTestResultFilter
    filter_backends = SEARCH_ORDER_FILTER
    output_options = StockItemTestResultOutputOptions

    filterset_fields = ['user', 'template', 'result', 'value']
    ordering_fields = [
        'date',
        'result',
        'started_datetime',
        'finished_datetime',
        'test_station',
    ]

    ordering = 'date'

    def perform_create(self, serializer):
        """Create a new test result object.

        Also, check if an attachment was uploaded alongside the test result,
        and save it to the database if it were.
        """
        serializer.save(user=self.request.user)


stock_api_urls = [
    path(
        'location/',
        include([
            path('tree/', StockLocationTree.as_view(), name='api-location-tree'),
            # Stock location detail endpoints
            path(
                '<int:pk>/',
                include([
                    meta_path(StockLocation),
                    path('', StockLocationDetail.as_view(), name='api-location-detail'),
                ]),
            ),
            path('', StockLocationList.as_view(), name='api-location-list'),
        ]),
    ),
    # Stock location type endpoints
    path(
        'location-type/',
        include([
            path(
                '<int:pk>/',
                include([
                    meta_path(StockLocationType),
                    path(
                        '',
                        StockLocationTypeDetail.as_view(),
                        name='api-location-type-detail',
                    ),
                ]),
            ),
            path('', StockLocationTypeList.as_view(), name='api-location-type-list'),
        ]),
    ),
    # Endpoints for bulk stock adjustment actions
    path('count/', StockCount.as_view(), name='api-stock-count'),
    path('add/', StockAdd.as_view(), name='api-stock-add'),
    path('remove/', StockRemove.as_view(), name='api-stock-remove'),
    path('transfer/', StockTransfer.as_view(), name='api-stock-transfer'),
    path('return/', StockReturn.as_view(), name='api-stock-return'),
    path('assign/', StockAssign.as_view(), name='api-stock-assign'),
    path('merge/', StockMerge.as_view(), name='api-stock-merge'),
    path('change_status/', StockChangeStatus.as_view(), name='api-stock-change-status'),
    # StockItemTestResult API endpoints
    path(
        'test/',
        include([
            path(
                '<int:pk>/',
                include([
                    meta_path(StockItemTestResult),
                    path(
                        '',
                        StockItemTestResultDetail.as_view(),
                        name='api-stock-test-result-detail',
                    ),
                ]),
            ),
            path(
                '', StockItemTestResultList.as_view(), name='api-stock-test-result-list'
            ),
        ]),
    ),
    # Detail views for a single stock item
    path(
        '<int:pk>/',
        include([
            path('convert/', StockItemConvert.as_view(), name='api-stock-item-convert'),
            path(
                'disassemble/',
                StockItemDisassemble.as_view(),
                name='api-stock-item-disassemble',
            ),
            path('install/', StockItemInstall.as_view(), name='api-stock-item-install'),
            meta_path(StockItem),
            path(
                'serialize/',
                StockItemSerialize.as_view(),
                name='api-stock-item-serialize',
            ),
            path(
                'uninstall/',
                StockItemUninstall.as_view(),
                name='api-stock-item-uninstall',
            ),
            path(
                'serial-numbers/',
                StockItemSerialNumbers.as_view(),
                name='api-stock-item-serial-numbers',
            ),
            path('', StockDetail.as_view(), name='api-stock-detail'),
        ]),
    ),
    # Stock item status code information
    path(
        'status/',
        StatusView.as_view(),
        {StatusView.MODEL_REF: StockStatus},
        name='api-stock-status-codes',
    ),
    # Anything else
    path('', StockList.as_view(), name='api-stock-list'),
]
