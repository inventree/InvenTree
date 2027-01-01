"""JSON serializers for Stock app."""

from decimal import Decimal

from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import BooleanField, Case, Count, Prefetch, Q, Value, When
from django.db.models.functions import Coalesce
from django.utils.translation import gettext_lazy as _

import structlog
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.serializers import ValidationError
from sql_util.utils import SubqueryCount, SubquerySum

import build.models
import common.filters
import company.models
import company.serializers as company_serializers
import InvenTree.helpers
import InvenTree.ready
import InvenTree.serializers
import order.models
import part.filters as part_filters
import part.models as part_models
import part.serializers as part_serializers
import stock.filters
import stock.status_codes
from audit.helpers import audit_event, write_batched
from common.settings import get_global_setting
from generic.states.fields import InvenTreeCustomStatusSerializerMixin
from importer.registry import register_importer
from InvenTree.fields import PrefetchedPrimaryKeyRelatedField
from InvenTree.mixins import DataImportExportSerializerMixin
from InvenTree.serializers import (
    CustomStatusSerializerMixin,
    InvenTreeCurrencySerializer,
    InvenTreeDecimalField,
    OptionalField,
    TreePathSerializer,
)
from InvenTree.tasks import batch_offload_tasks
from order.status_codes import SalesOrderStatusGroups, TransferOrderStatusGroups
from plugin.base.event.events import batch_events
from users.serializers import UserSerializer

from .models import StockItem, StockItemTestResult, StockLocation, StockLocationType

logger = structlog.get_logger('inventree')


class GenerateBatchCodeSerializer(serializers.Serializer):
    """Serializer for generating a batch code.

    Any of the provided write-only fields can be used for additional context.
    """

    class Meta:
        """Metaclass options."""

        fields = [
            'batch_code',
            'build_order',
            'item',
            'location',
            'part',
            'purchase_order',
            'quantity',
        ]

        read_only_fields = ['batch_code']

        write_only_fields = [
            'build_order',
            'item',
            'location',
            'part',
            'purchase_order',
            'quantity',
        ]

    batch_code = serializers.CharField(
        read_only=True, help_text=_('Generated batch code'), label=_('Batch Code')
    )

    build_order = serializers.PrimaryKeyRelatedField(
        queryset=build.models.Build.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Build Order'),
        help_text=_('Select build order'),
    )

    item = serializers.PrimaryKeyRelatedField(
        queryset=StockItem.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Stock Item'),
        help_text=_('Select stock item to generate batch code for'),
    )

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Location'),
        help_text=_('Select location to generate batch code for'),
    )

    part = serializers.PrimaryKeyRelatedField(
        queryset=part_models.Part.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Part'),
        help_text=_('Select part to generate batch code for'),
    )

    purchase_order = serializers.PrimaryKeyRelatedField(
        queryset=order.models.PurchaseOrder.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Purchase Order'),
        help_text=_('Select purchase order'),
    )

    quantity = serializers.FloatField(
        required=False,
        allow_null=True,
        label=_('Quantity'),
        help_text=_('Enter quantity for batch code'),
    )


class GenerateSerialNumberSerializer(serializers.Serializer):
    """Serializer for generating one or multiple serial numbers.

    Any of the provided write-only fields can be used for additional context.

    Note that in the case where multiple serial numbers are required,
    the "serial_number" field will return a string with multiple serial numbers
    separated by a comma.
    """

    class Meta:
        """Metaclass options."""

        fields = ['serial_number', 'part', 'quantity']

        read_only_fields = ['serial_number']

        write_only_fields = ['part', 'quantity']

    serial_number = serializers.CharField(
        read_only=True,
        allow_null=True,
        help_text=_('Generated serial number'),
        label=_('Serial Number'),
    )

    part = serializers.PrimaryKeyRelatedField(
        queryset=part_models.Part.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Part'),
        help_text=_('Select part to generate serial number for'),
    )

    quantity = serializers.IntegerField(
        required=False,
        allow_null=False,
        default=1,
        label=_('Quantity'),
        help_text=_('Quantity of serial numbers to generate'),
    )


class LocationBriefSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Provides a brief serializer for a StockLocation object."""

    class Meta:
        """Metaclass options."""

        model = StockLocation
        fields = ['pk', 'name', 'pathstring']
        read_only_fields = ['pathstring']


@register_importer()
class StockItemTestResultSerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for the StockItemTestResult model."""

    class Meta:
        """Metaclass options."""

        model = StockItemTestResult
        fields = [
            'pk',
            'stock_item',
            'result',
            'value',
            'attachment',
            'notes',
            'test_station',
            'started_datetime',
            'finished_datetime',
            'user',
            'user_detail',
            'date',
            'template',
            'template_detail',
        ]
        read_only_fields = ['pk']

    def __init__(self, *args, **kwargs):
        """Handle custom initialization for the serializer."""
        super().__init__(*args, **kwargs)

        if not self._is_importing:
            # Unless we are importing data, mark the 'user' and 'date' fields as read-only
            self.fields['user'].read_only = True
            self.fields['date'].read_only = True

    user_detail = OptionalField(
        serializer_class=UserSerializer,
        serializer_kwargs={'source': 'user', 'read_only': True, 'allow_null': True},
        prefetch_fields=['user'],
    )

    template = serializers.PrimaryKeyRelatedField(
        queryset=part_models.PartTestTemplate.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        help_text=_('Template'),
        label=_('Test template for this result'),
    )

    template_detail = OptionalField(
        serializer_class=part_serializers.PartTestTemplateSerializer,
        serializer_kwargs={'source': 'template', 'read_only': True, 'allow_null': True},
        prefetch_fields=['template'],
    )

    attachment = InvenTree.serializers.InvenTreeAttachmentSerializerField(
        required=False,
        allow_null=True,
        label=_('Attachment'),
        help_text=_('Test result attachment'),
    )

    def validate(self, data):
        """Validate the test result data."""
        stock_item = data['stock_item']
        template = data.get('template', None)
        test_name = None

        if not template:
            # To support legacy API, we can accept a test name instead of a template
            # In such a case, we use the test name to lookup the appropriate template
            request_data = self.context['request'].data

            if type(request_data) is list and len(request_data) > 0:
                request_data = request_data[0]

            test_name = request_data.get('test', test_name)

            test_key = InvenTree.helpers.generateTestKey(test_name)

            ancestors = stock_item.part.get_ancestors(include_self=True)

            # Find a template based on name
            if template := part_models.PartTestTemplate.objects.filter(
                part__tree_id=stock_item.part.tree_id, part__in=ancestors, key=test_key
            ).first():
                data['template'] = template
            else:
                raise ValidationError({
                    'test': _('No matching test found for this part')
                })

        if not template:
            raise ValidationError(_('Template ID or test name must be provided'))

        data = super().validate(data)

        started = data.get('started_datetime')
        finished = data.get('finished_datetime')

        if started is not None and finished is not None and started > finished:
            raise ValidationError({
                'finished_datetime': _(
                    'The test finished time cannot be earlier than the test started time'
                )
            })
        return data


class ConsumedByDetailSerializer(serializers.Serializer):
    """Brief detail of the (generic) consumer of a StockItem.

    The consumer may be any model which implements StockConsumerMixin
    (e.g. a Build, SalesOrder, Company or another StockItem).

    - If the consumer has been deleted, only the model type and primary key are provided
    - If the requesting user cannot view the consumer model, None is returned
    """

    class Meta:
        """Metaclass options."""

        fields = ['model_type', 'pk', 'name', 'url', 'deleted']

    model_type = serializers.ChoiceField(
        choices=[], read_only=True, label=_('Model Type')
    )
    pk = serializers.IntegerField(read_only=True, label=_('ID'))
    name = serializers.CharField(read_only=True, allow_null=True, label=_('Name'))
    url = serializers.CharField(read_only=True, allow_null=True, label=_('URL'))
    deleted = serializers.BooleanField(
        read_only=True, label=_('Deleted'), help_text=_('The consumer has been deleted')
    )

    @staticmethod
    def consumer_type_choices() -> list:
        """Return the available consumer model types."""
        from generic.models.modelmixins import StockConsumerMixin
        from InvenTree.helpers_model import getModelsWithMixin

        return [
            (model._meta.model_name, model._meta.verbose_name)
            for model in getModelsWithMixin(StockConsumerMixin)
        ]

    def __init__(self, *args, **kwargs):
        """Initialize the serializer, providing the consumer type choices."""
        super().__init__(*args, **kwargs)
        self.fields['model_type'].choices = self.consumer_type_choices()

    def get_permission_user(self):
        """Return the user against which the consumer view permission is checked."""
        if request := self.context.get('request'):
            return getattr(request, 'user', None)

        parent = self.parent

        while parent is not None:
            if getter := getattr(parent, 'get_permission_user', None):
                return getter()

            parent = parent.parent

        return None

    @staticmethod
    def consumer_name(consumer) -> str:
        """Return a concise name for the consumer (e.g. an order reference, or a company name)."""
        for attr in ['reference', 'name']:
            if value := getattr(consumer, attr, None):
                return str(value)

        return str(consumer)

    def to_representation(self, instance):
        """Render the consumer of the provided StockItem."""
        if not isinstance(instance, StockItem):
            # e.g. rendering the validated data of a write request
            return None

        model = instance.consumer_model

        if model is None:
            return None

        user = self.get_permission_user()

        if user is not None:
            from users.permissions import check_user_permission

            cache = self.__dict__.setdefault('_permission_cache', {})

            if model not in cache:
                cache[model] = check_user_permission(user, model, 'view')

            if not cache[model]:
                return None

        consumer = instance.consumed_by

        if consumer is None:
            # The consumer has been deleted
            return {
                'model_type': model._meta.model_name,
                'pk': instance.consumed_by_model_id,
                'name': None,
                'url': None,
                'deleted': True,
            }

        return {
            'model_type': model._meta.model_name,
            'pk': consumer.pk,
            'name': self.consumer_name(consumer),
            'url': consumer.get_absolute_url()
            if hasattr(consumer, 'get_absolute_url')
            else None,
            'deleted': False,
        }


@register_importer()
class StockItemSerializer(
    CustomStatusSerializerMixin,
    InvenTree.serializers.FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTreeCustomStatusSerializerMixin,
    InvenTree.serializers.InvenTreeTaggitSerializer,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for a StockItem.

    - Includes serialization for the linked part
    - Includes serialization for the item location
    """

    export_exclude_fields = ['tags']

    SKIP_CREATE_FIELDS = ['duplicate']

    export_child_fields = [
        'consumed_by_detail.name',
        'customer_detail.name',
        'part_detail.name',
        'part_detail.description',
        'part_detail.IPN',
        'part_detail.revision',
        'part_detail.pricing_min',
        'part_detail.pricing_max',
        'location_detail.name',
        'location_detail.pathstring',
        'supplier_part_detail.SKU',
        'supplier_part_detail.MPN',
    ]

    import_exclude_fields = ['location_path', 'serial_numbers', 'use_pack_size']

    class Meta:
        """Metaclass options."""

        model = StockItem
        fields = [
            'pk',
            'part',
            'quantity',
            'serial',
            'batch',
            'location',
            'build',
            'consumed_by_model_type',
            'consumed_by_model_id',
            'consumed_by_detail',
            'customer',
            'customer_detail',
            'delete_on_deplete',
            'expiry_date',
            'in_stock',
            'is_building',
            'link',
            'owner',
            'effective_owner',
            'packaging',
            'parent',
            'project_code',
            'purchase_order',
            'purchase_order_reference',
            'status',
            'status_text',
            'status_custom_key',
            'supplier_part',
            'SKU',
            'MPN',
            'barcode_hash',
            'creation_date',
            'stocktake_date',
            'updated',
            'purchase_price',
            'purchase_price_currency',
            'use_pack_size',
            'serial_numbers',
            'duplicate',
            # Annotated fields
            'allocated',
            'expired',
            'installed_items',
            'child_items',
            'stale',
            # Optional fields (FK relationships)
            'location_detail',
            'location_path',
            'part_detail',
            'project_code_detail',
            'project_code_label',
            'supplier_part_detail',
            'tags',
            'tests',
        ]
        read_only_fields = [
            'allocated',
            'barcode_hash',
            'build',
            'consumed_by_model_id',
            'creation_date',
            'is_building',
            'stocktake_date',
            'stocktake_user',
            'updated',
        ]
        """
        These fields are read-only in this context.
        They can be updated by accessing the appropriate API endpoints
        """
        extra_kwargs = {
            'use_pack_size': {'write_only': True},
            'serial_numbers': {'write_only': True},
        }
        """
        Fields used when creating a stock item
        """

    part = serializers.PrimaryKeyRelatedField(
        queryset=part_models.Part.objects.all(),
        many=False,
        allow_null=False,
        help_text=_('Base Part'),
        label=_('Part'),
    )

    parent = serializers.PrimaryKeyRelatedField(
        many=False,
        read_only=True,
        required=False,
        allow_null=True,
        label=_('Parent Item'),
        help_text=_('Parent stock item'),
    )

    location_path = OptionalField(
        serializer_class=TreePathSerializer,
        serializer_kwargs={
            'source': 'location.get_path',
            'extra_fields': ['icon'],
            'many': True,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        filter_name='path_detail',
    )

    in_stock = serializers.BooleanField(read_only=True, label=_('In Stock'))

    """
    Field used when creating a stock item
    """
    use_pack_size = serializers.BooleanField(
        write_only=True,
        required=False,
        allow_null=True,
        help_text=_(
            'Use pack size when adding: the quantity defined is the number of packs'
        ),
        label=_('Use pack size'),
    )

    serial_numbers = serializers.CharField(
        write_only=True,
        required=False,
        allow_null=True,
        help_text=_('Enter serial numbers for new items'),
    )

    # Extra field used only for creation of a new StockItem instance
    duplicate = InvenTree.serializers.DuplicateOptionsSerializer(
        StockItem.objects.all(),
        label=_('Duplicate Stock Item'),
        help_text=_('Copy initial data from another stock item'),
        copy_notes=True,
        copy_fields=[
            {
                'name': 'copy_tests',
                'label': _('Copy Test Results'),
                'help_text': _('Copy test results from the original stock item'),
                'default': False,
            }
        ],
    )

    def validate_part(self, part):
        """Ensure the provided Part instance is valid."""
        if part.virtual:
            raise ValidationError(_('Stock item cannot be created for virtual parts'))

        return part

    # Fields which may be set when a StockItem is created,
    # but may only be changed afterwards via dedicated stock operations.
    # These operations perform the required validation and stock tracking,
    # which would otherwise be bypassed by a direct update.
    UPDATE_PROTECTED_FIELDS = {
        'part': _('Part cannot be changed - use the "convert" stock action'),
        'quantity': _(
            'Quantity cannot be changed directly - use the "count", "add" or "remove" stock actions'
        ),
        'location': _(
            'Location cannot be changed directly - use the "transfer" stock action'
        ),
        'purchase_order': _(
            'Purchase order cannot be changed directly - it is set when stock is received'
        ),
    }

    # Legacy fields which described the consumer of a stock item (see 'consumed_by_model_type').
    # They cannot be written, but attempts to change them are rejected (rather than ignored),
    # so that an API client using these fields does not fail silently.
    UPDATE_PROTECTED_CONSUMER_FIELDS = {
        'belongs_to': _(
            'Installed item cannot be changed directly - use the "install" or "uninstall" stock actions'
        ),
        'customer': _(
            'Customer cannot be changed directly - use the "assign" stock action or a sales order'
        ),
        'sales_order': _(
            'Sales order cannot be changed directly - stock is assigned via sales order shipments'
        ),
        'consumed_by': _(
            'Consuming build order cannot be changed directly - it is set when stock is consumed by a build order'
        ),
    }

    def get_consumer_field_errors(self) -> dict:
        """Return errors for any attempt to change the consumer via a (legacy) consumer field.

        These fields are not writable, so they must be read from the initial data.
        """
        initial_data = getattr(self, 'initial_data', None) or {}

        def get_pk(value):
            """Normalize a provided primary key value."""
            if value in (None, ''):
                return None

            return str(value)

        def consumer_pk(model):
            """Return the primary key of the consumer, if it is of the provided type."""
            if self.instance.consumer_model is model:
                return self.instance.consumed_by_model_id

        current = {
            'belongs_to': lambda: consumer_pk(StockItem),
            'customer': lambda: self.instance.customer_id,
            'sales_order': lambda: consumer_pk(order.models.SalesOrder),
            'consumed_by': lambda: consumer_pk(build.models.Build),
        }

        return {
            field: message
            for field, message in self.UPDATE_PROTECTED_CONSUMER_FIELDS.items()
            if field in initial_data
            and get_pk(initial_data[field]) != get_pk(current[field]())
        }

    def validate(self, data):
        """Prevent changes to protected fields when updating an existing StockItem.

        Values matching the existing values are accepted (e.g. a client sending
        the complete object back), but any change to a protected field is rejected.
        """
        data = super().validate(data)

        if self.instance is not None and isinstance(self.instance, StockItem):
            errors = self.get_consumer_field_errors()

            for field, message in self.UPDATE_PROTECTED_FIELDS.items():
                if field in data and data[field] != getattr(self.instance, field):
                    errors[field] = message

            if errors:
                raise ValidationError(errors)

        return data

    def update(self, instance, validated_data):
        """Custom update method to pass the user information through to the instance."""
        instance._user = self.context.get('user', None)

        status_custom_key = validated_data.pop('status_custom_key', None)
        status = validated_data.pop('status', None)

        if status_code := status_custom_key or status:
            # avoid a second .save() call and perform both status updates at once (to support `old_status` in tracking event)
            # by setting the values in validated_data as computed by set_status()
            instance.set_status(status_code)
            validated_data['status'] = instance.status
            validated_data['status_custom_key'] = (
                status_code  # for compatibility with custom "leader/follower" concept in super().update()
            )

        instance = super().update(instance, validated_data=validated_data)

        return instance

    @staticmethod
    def annotate_queryset(queryset):
        """Add some extra annotations to the queryset, performing database queries as efficiently as possible."""
        # Note: 'part' must be loaded via Prefetch (not select_related),
        # otherwise the select_related cache causes the Prefetch to be skipped,
        # and the 'category_default_location' annotation is silently lost.
        # Prefetching also loads each distinct Part (and PartPricing) only once,
        # rather than once per StockItem row.
        queryset = queryset.prefetch_related(
            'location',
            'purchase_order',
            Prefetch(
                'part',
                queryset=part_models.Part.objects
                .annotate(
                    category_default_location=part_filters.annotate_default_location(
                        'category__'
                    )
                )
                .prefetch_related(None)
                .select_related('pricing_data'),
            ),
            'parent',
            'part__category',
            'supplier_part',
            'supplier_part__manufacturer_part',
            # The (generic) consumer of each stock item, with the related data
            # required to render it (and to derive the customer)
            StockItemSerializer.consumer_prefetch(),
        )

        # Annotate the queryset with the total allocated quantity
        # Note: this must match the calculation in StockItem.allocation_count()
        queryset = queryset.annotate(
            allocated=Coalesce(
                SubquerySum(
                    'sales_order_allocations__quantity',
                    filter=Q(
                        line__order__status__in=SalesOrderStatusGroups.OPEN,
                        shipment__shipment_date=None,
                    ),
                ),
                Decimal(0),
            )
            + Coalesce(
                SubquerySum(
                    'transfer_order_allocations__quantity',
                    filter=Q(line__order__status__in=TransferOrderStatusGroups.OPEN),
                ),
                Decimal(0),
            )
            + Coalesce(SubquerySum('allocations__quantity'), Decimal(0))
        )

        # Annotate the queryset with the number of tracking items

        # Add flag to indicate if the StockItem has expired
        queryset = queryset.annotate(
            expired=Case(
                When(
                    StockItem.get_expired_filter(),
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        # Add flag to indicate if the StockItem is stale
        # (always False if stale stock detection is disabled)
        if (stale_filter := StockItem.get_stale_filter()) is not None:
            stale_value = Case(
                When(stale_filter, then=Value(True, output_field=BooleanField())),
                default=Value(False, output_field=BooleanField()),
            )
        else:
            stale_value = Value(False, output_field=BooleanField())

        queryset = queryset.annotate(stale=stale_value)

        # Annotate with the total number of "installed items"
        queryset = queryset.annotate(
            installed_items=StockItem.installed_items_subquery()
        )

        # Annotate with the total number of "child items" (split stock items)
        queryset = queryset.annotate(child_items=SubqueryCount('children'))

        # Annotate with the "effective" owner (item owner, or inherited from location)
        queryset = queryset.annotate(
            effective_owner=stock.filters.annotate_item_owner()
        )

        return queryset

    SKU = serializers.CharField(
        source='supplier_part.SKU',
        read_only=True,
        label=_('Supplier Part Number'),
        allow_null=True,
    )

    MPN = serializers.CharField(
        source='supplier_part.manufacturer_part.MPN',
        read_only=True,
        label=_('Manufacturer Part Number'),
        allow_null=True,
    )

    # Optional detail fields, which can be appended via query parameters
    supplier_part_detail = OptionalField(
        serializer_class=company_serializers.SupplierPartSerializer,
        serializer_kwargs={
            'label': _('Supplier Part'),
            'source': 'supplier_part',
            'brief': True,
            'supplier_detail': False,
            'manufacturer_detail': False,
            'part_detail': False,
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        prefetch_fields=[
            'supplier_part__supplier',
            'supplier_part__purchase_order_line_items',
            'supplier_part__manufacturer_part__manufacturer',
        ],
    )

    part_detail = OptionalField(
        serializer_class=part_serializers.PartBriefSerializer,
        serializer_kwargs={
            'label': _('Part'),
            'source': 'part',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
    )

    location_detail = OptionalField(
        serializer_class=LocationBriefSerializer,
        serializer_kwargs={
            'label': _('Location'),
            'source': 'location',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        prefetch_fields=['location'],
    )

    tests = OptionalField(
        serializer_class=StockItemTestResultSerializer,
        serializer_kwargs={
            'source': 'test_results',
            'many': True,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        prefetch_fields=[
            'test_results',
            'test_results__user',
            'test_results__template',
        ],
    )

    quantity = InvenTreeDecimalField()

    # Annotated fields
    allocated = serializers.FloatField(
        read_only=True, allow_null=True, label=_('Allocated Quantity')
    )
    expired = serializers.BooleanField(
        read_only=True, allow_null=True, label=_('Expired')
    )
    installed_items = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Installed Items')
    )
    child_items = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Child Items')
    )
    stale = serializers.BooleanField(read_only=True, allow_null=True, label=_('Stale'))

    effective_owner = serializers.IntegerField(
        read_only=True,
        allow_null=True,
        label=_('Effective Owner'),
        help_text=_(
            'Owner of this stock item, or the owner inherited from its location'
        ),
    )

    purchase_price = InvenTree.serializers.InvenTreeMoneySerializer(
        label=_('Purchase Price'),
        allow_null=True,
        help_text=_('Purchase price of this stock item, per unit or pack'),
    )

    purchase_price_currency = InvenTreeCurrencySerializer(
        help_text=_('Purchase currency of this stock item')
    )

    # Read-only fields which describe the (generic) consumer of this stock item

    consumed_by_model_type = serializers.ChoiceField(
        source='consumed_by_model_name',
        choices=[],
        read_only=True,
        allow_null=True,
        label=_('Consumer Type'),
        help_text=_('Type of the object which has consumed this stock item'),
    )

    consumed_by_detail = OptionalField(
        serializer_class=ConsumedByDetailSerializer,
        serializer_kwargs={
            'label': _('Consumed By'),
            'source': '*',
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
    )

    customer = serializers.IntegerField(
        source='customer_id',
        read_only=True,
        allow_null=True,
        label=_('Customer'),
        help_text=_('Customer which this stock item was sent to'),
    )

    customer_detail = OptionalField(
        serializer_class=company_serializers.CompanyBriefSerializer,
        serializer_kwargs={
            'label': _('Customer'),
            'source': 'customer',
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
    )

    @staticmethod
    def consumer_prefetch():
        """Prefetch the (generic) consumer of each stock item, with the data required to render it."""
        return GenericPrefetch(
            'consumed_by',
            [
                build.models.Build.objects.all(),
                order.models.SalesOrder.objects.select_related('customer'),
                company.models.Company.objects.all(),
                StockItem.objects.select_related('part', 'location'),
            ],
        )

    def __init__(self, *args, **kwargs):
        """Initialize the serializer, providing the consumer type choices."""
        super().__init__(*args, **kwargs)

        if field := self.fields.get('consumed_by_model_type'):
            field.choices = ConsumedByDetailSerializer.consumer_type_choices()

    purchase_order_reference = serializers.CharField(
        source='purchase_order.reference', read_only=True, allow_null=True
    )

    tags = common.filters.enable_tags_filter()

    project_code_label = common.filters.enable_project_label_filter()

    project_code_detail = common.filters.enable_project_code_filter()


class SerializeStockItemSerializer(serializers.Serializer):
    """A DRF serializer for "serializing" a StockItem.

    (Sorry for the confusing naming...)

    Here, "serializing" means splitting out a single StockItem,
    into multiple single-quantity items with an assigned serial number

    Note: The base StockItem object is provided to the serializer context
    """

    class Meta:
        """Metaclass options."""

        fields = ['quantity', 'serial_numbers', 'destination', 'notes']

    quantity = serializers.IntegerField(
        min_value=0,
        required=True,
        label=_('Quantity'),
        help_text=_('Enter number of stock items to serialize'),
    )

    def validate_quantity(self, quantity):
        """Validate that the quantity value is correct."""
        item = self.context.get('item')

        if not item:
            raise ValidationError(_('No stock item provided'))

        if quantity < 0:
            raise ValidationError(_('Quantity must be greater than zero'))

        if quantity > item.quantity:
            q = item.quantity
            raise ValidationError(
                _(f'Quantity must not exceed available stock quantity ({q})')
            )

        return quantity

    serial_numbers = serializers.CharField(
        label=_('Serial Numbers'),
        help_text=_('Enter serial numbers for new items'),
        allow_blank=False,
        required=True,
    )

    destination = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Location'),
        help_text=_('Destination stock location'),
    )

    notes = serializers.CharField(
        required=False,
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        allow_blank=True,
        label=_('Notes'),
        help_text=_('Optional note field'),
    )

    def validate(self, data):
        """Check that the supplied serial numbers are valid."""
        data = super().validate(data)

        item = self.context.get('item')

        if not item:
            raise ValidationError(_('No stock item provided'))

        if not item.part.trackable:
            raise ValidationError(_('Serial numbers cannot be assigned to this part'))

        # Serialized items are taken from the source item, which retains its allocations
        validate_allocation_boundary(
            data['quantity'], item.quantity, item.allocation_count()
        )

        # Ensure the serial numbers are valid!
        quantity = data['quantity']
        serial_numbers = data['serial_numbers']

        try:
            serials = InvenTree.helpers.extract_serial_numbers(
                serial_numbers,
                quantity,
                item.part.get_latest_serial_number(),
                part=item.part,
            )
        except DjangoValidationError as e:
            raise ValidationError({'serial_numbers': e.messages})

        existing = item.part.find_conflicting_serial_numbers(serials)

        if len(existing) > 0:
            exists = ','.join([str(x) for x in existing])
            error = _('Serial numbers already exist') + ': ' + exists

            raise ValidationError({'serial_numbers': error})

        return data

    def save(self) -> list[StockItem]:
        """Serialize the provided StockItem.

        Returns:
            A list of StockItem objects that were created as a result of the serialization.
        """
        item = self.context.get('item')

        if not item:
            raise ValidationError(_('No stock item provided'))

        request = self.context.get('request')
        user = request.user if request else None

        data = self.validated_data

        serials = InvenTree.helpers.extract_serial_numbers(
            data['serial_numbers'],
            data['quantity'],
            item.part.get_latest_serial_number(),
            part=item.part,
        )

        with (
            transaction.atomic(),
            batch_events(),
            write_batched(),
            batch_offload_tasks(),
        ):
            return (
                item.serializeStock(
                    data['quantity'],
                    serials,
                    user=user,
                    notes=data.get('notes', ''),
                    location=data['destination'],
                )
                or []
            )


class InstallStockItemSerializer(serializers.Serializer):
    """Serializer for installing a stock item into a given part."""

    stock_item = serializers.PrimaryKeyRelatedField(
        queryset=StockItem.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Stock Item'),
        help_text=_('Select stock item to install'),
    )

    quantity = serializers.IntegerField(
        min_value=1,
        default=1,
        required=False,
        label=_('Quantity to Install'),
        help_text=_('Enter the quantity of items to install'),
    )

    note = serializers.CharField(
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        label=_('Note'),
        help_text=_('Add transaction note (optional)'),
        required=False,
        allow_blank=True,
    )

    def validate_quantity(self, quantity):
        """Validate the quantity value."""
        if quantity < 1:
            raise ValidationError(_('Quantity to install must be at least 1'))

        return quantity

    def validate_stock_item(self, stock_item):
        """Validate the selected stock item."""
        if not stock_item.in_stock:
            # StockItem must be in stock to be "installed"
            raise ValidationError(_('Stock item is unavailable'))

        parent_item = self.context['item']
        parent_part = parent_item.part

        if get_global_setting(
            'STOCK_ENFORCE_BOM_INSTALLATION', backup_value=True, cache=False
        ):
            # Check if the selected part is in the Bill of Materials of the parent item
            if not parent_part.check_if_part_in_bom(stock_item.part):
                raise ValidationError(
                    _('Selected part is not in the Bill of Materials')
                )

        return stock_item

    def validate(self, data):
        """Ensure that the provided dataset is valid."""
        stock_item = data['stock_item']

        quantity = data.get('quantity', stock_item.quantity)

        if quantity > stock_item.quantity:
            raise ValidationError({
                'quantity': _('Quantity to install must not exceed available quantity')
            })

        # Installed stock is no longer available, so must not be allocated
        validate_allocation_boundary(
            quantity, stock_item.quantity, stock_item.allocation_count()
        )

        return data

    @transaction.atomic
    def save(self):
        """Install the selected stock item into this one."""
        data = self.validated_data

        stock_item = data['stock_item']

        # Another request may have installed or reserved the component since
        # validation. Lock it and recheck both availability and quantity.
        try:
            stock_item.refresh_from_db(
                from_queryset=StockItem.objects.select_for_update()
            )
        except StockItem.DoesNotExist:
            raise ValidationError({'stock_item': _('Stock item no longer exists')})

        try:
            self.validate_stock_item(stock_item)
        except ValidationError as exc:
            raise ValidationError({'stock_item': exc.detail}) from exc

        self.validate(data)

        quantity_to_install = data.get('quantity', stock_item.quantity)
        note = data.get('note', '')

        parent_item = self.context['item']
        request = self.context['request']

        parent_item.installStockItem(
            stock_item, quantity_to_install, request.user, note
        )


class UninstallStockItemSerializer(serializers.Serializer):
    """API serializers for uninstalling an installed item from a stock item."""

    class Meta:
        """Metaclass options."""

        fields = ['location', 'note']

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Location'),
        help_text=_('Destination location for uninstalled item'),
    )

    note = serializers.CharField(
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        label=_('Notes'),
        help_text=_('Add transaction note (optional)'),
        required=False,
        allow_blank=True,
    )

    def validate_location(self, location):
        """Validate the provided location."""
        if location and location.structural:
            raise ValidationError(
                _('Structural locations cannot be assigned stock items')
            )

        return location

    def save(self):
        """Uninstall stock item."""
        item = self.context.get('item')

        if not item:
            raise ValidationError(_('No stock item provided'))

        data = self.validated_data
        request = self.context['request']

        location = data['location']

        note = data.get('note', '')

        item.uninstall_into_location(location, request.user, note)


class StockStatusCustomSerializer(serializers.ChoiceField):
    """Serializer to allow annotating the schema to use int where custom values may be entered."""

    def __init__(self, *args, include_no_change: bool = False, **kwargs):
        """Initialize the status selector.

        Arguments:
            include_no_change: If True, prepend a null "No Change" option to the choices

        Note: Choices are evaluated here (rather than being passed in) so that
        custom states which are added at runtime are available. Declared serializer
        fields are deep-copied (re-initialized) for each serializer instance.
        """
        if 'choices' not in kwargs:
            choices = list(stock.status_codes.StockStatus.items(custom=True))

            if include_no_change:
                choices = [(None, _('No Change')), *choices]

            kwargs['choices'] = choices

        if 'label' not in kwargs:
            kwargs['label'] = _('Status')

        if 'help_text' not in kwargs:
            kwargs['help_text'] = _('Stock item status code')

        if InvenTree.ready.isGeneratingSchema():
            kwargs['help_text'] = (
                kwargs['help_text']
                + '\n\n'
                + '\n'.join(
                    f'* `{value}` - {label}' for value, label in kwargs['choices']
                )
                + "\n\nAdditional custom status keys may be retrieved from the 'stock_status_retrieve' call."
            )

        super().__init__(*args, **kwargs)


class DisassemblyLineSerializer(serializers.Serializer):
    """Serializer for a single component line in a stock disassembly operation."""

    class Meta:
        """Metaclass options."""

        fields = [
            'bom_item',
            'quantity',
            'location',
            'status',
            'purchase_price',
            'purchase_price_currency',
        ]

    bom_item = serializers.PrimaryKeyRelatedField(
        queryset=part_models.BomItem.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('BOM Item'),
        help_text=_('BOM line which defines the component part to break out'),
    )

    quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=5,
        min_value=Decimal(0),
        required=True,
        label=_('Quantity'),
        help_text=_('Quantity of the component part to create'),
    )

    def validate_quantity(self, quantity):
        """Validation for the 'quantity' field."""
        if quantity <= 0:
            raise ValidationError(_('Quantity must be greater than zero'))

        return quantity

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.all(),
        many=False,
        allow_null=True,
        required=False,
        label=_('Location'),
        help_text=_('Destination location for the component items'),
    )

    status = StockStatusCustomSerializer(
        required=False, help_text=_('Status code for the component items')
    )

    purchase_price = InvenTree.serializers.InvenTreeMoneySerializer(
        label=_('Purchase Price'),
        required=False,
        allow_null=True,
        default=None,
        help_text=_(
            'Unit purchase price for the component items (leave blank for automatic cost allocation)'
        ),
    )

    purchase_price_currency = InvenTreeCurrencySerializer(
        required=False, help_text=_('Purchase price currency')
    )


class DisassembleStockItemSerializer(serializers.Serializer):
    """DRF serializer class for disassembling a StockItem into component parts.

    Note: The stock item being disassembled is provided via the serializer context
    """

    class Meta:
        """Metaclass options."""

        fields = ['items', 'quantity', 'location', 'notes']

    items = DisassemblyLineSerializer(many=True)

    quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=5,
        min_value=Decimal(0),
        required=True,
        label=_('Quantity'),
        help_text=_('Number of assemblies to disassemble'),
    )

    def validate_quantity(self, quantity):
        """Validation for the 'quantity' field."""
        item = self.context.get('item')

        if not item:
            raise ValidationError(_('No stock item provided'))

        if quantity <= 0:
            raise ValidationError(_('Quantity must be greater than zero'))

        if quantity > item.quantity:
            raise ValidationError(
                _('Quantity must not exceed available stock quantity')
                + f' ({item.quantity})'
            )

        return quantity

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.all(),
        many=False,
        allow_null=True,
        required=False,
        label=_('Location'),
        help_text=_('Default destination location for the component items'),
    )

    notes = serializers.CharField(
        required=False,
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        allow_blank=True,
        label=_('Notes'),
        help_text=_('Optional note field'),
    )

    def validate(self, data):
        """Validate the disassembly operation.

        - The stock item must be "in stock"
        - The part must be an assembly
        - Each line must reference a valid BOM item for the part
        - Each BOM item may only be referenced once
        """
        data = super().validate(data)

        item = self.context.get('item')

        if not item:
            raise ValidationError(_('No stock item provided'))

        if not item.in_stock:
            raise ValidationError(_('Stock item is unavailable'))

        if not item.part.assembly:
            raise ValidationError(
                _('Only stock items for assembly parts can be disassembled')
            )

        # Disassembled stock is taken from the item, which retains its allocations
        validate_allocation_boundary(
            data['quantity'], item.quantity, item.allocation_count()
        )

        items = data.get('items', [])

        if len(items) == 0:
            raise ValidationError(_('Line items must be provided'))

        # The set of valid BOM items for this part.
        # Consumable BOM lines (and lines pointing to a virtual part) are excluded,
        # as these components are not expected to be tracked as physical stock
        bom_items = item.part.get_bom_items(include_virtual=False).filter(
            part_models.BomItem.consumable_filter(consumable=False)
        )

        bom_item_pks = set()

        for line in items:
            bom_item = line['bom_item']

            if not bom_items.filter(pk=bom_item.pk).exists():
                raise ValidationError(
                    _('BOM item is not valid for the selected stock item')
                )

            if bom_item.pk in bom_item_pks:
                raise ValidationError(_('Duplicate BOM items provided'))

            bom_item_pks.add(bom_item.pk)

        return data

    def save(self) -> list[StockItem]:
        """Disassemble the provided StockItem into its component parts.

        Returns:
            A list of StockItem objects created by the disassembly operation.
        """
        item = self.context['item']
        request = self.context.get('request')

        data = self.validated_data

        try:
            return item.disassemble(
                data['quantity'],
                data['items'],
                request.user if request else None,
                location=data.get('location', None),
                notes=data.get('notes', ''),
            )
        except DjangoValidationError as exc:
            # Catch model errors and re-throw as DRF errors
            raise ValidationError(detail=serializers.as_serializer_error(exc))


class ConvertStockItemSerializer(serializers.Serializer):
    """DRF serializer class for converting a StockItem to a valid variant part."""

    class Meta:
        """Metaclass options."""

        fields = ['part']

    part = serializers.PrimaryKeyRelatedField(
        queryset=part_models.Part.objects.all(),
        label=_('Part'),
        help_text=_('Select part to convert stock item into'),
        many=False,
        required=True,
        allow_null=False,
    )

    def validate_part(self, part):
        """Ensure that the provided part is a valid option for the stock item."""
        stock_item = self.context['item']
        valid_options = stock_item.part.get_conversion_options()

        if part not in valid_options:
            raise ValidationError(
                _('Selected part is not a valid option for conversion')
            )

        return part

    def validate(self, data):
        """Ensure that the stock item is valid for conversion.

        Rules:
        - If a SupplierPart is assigned, we cannot convert!
        """
        data = super().validate(data)

        stock_item = self.context['item']

        if stock_item.supplier_part is not None:
            raise ValidationError(
                _('Cannot convert stock item with assigned SupplierPart')
            )

        return data

    def save(self):
        """Save the serializer to convert the StockItem to the selected Part."""
        data = self.validated_data

        part = data['part']

        stock_item = self.context['item']
        request = self.context['request']

        stock_item.convert_to_variant(part, request.user)


@extend_schema_field(
    serializers.IntegerField(
        help_text='Status key, chosen from the list of StockStatus keys'
    )
)
class StockChangeStatusSerializer(serializers.Serializer):
    """Serializer for changing status of multiple StockItem objects."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'status', 'note']

    items = serializers.PrimaryKeyRelatedField(
        queryset=StockItem.objects.all(),
        many=True,
        required=True,
        allow_null=False,
        label=_('Stock Items'),
        help_text=_('Select stock items to change status'),
    )

    def validate_items(self, items):
        """Validate the selected stock items."""
        if len(items) == 0:
            raise ValidationError(_('No stock items selected'))

        return items

    status = StockStatusCustomSerializer(
        default=stock.status_codes.StockStatus.OK.value
    )

    note = serializers.CharField(
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        label=_('Notes'),
        help_text=_('Add transaction note (optional)'),
        required=False,
        allow_blank=True,
    )

    @transaction.atomic
    def save(self):
        """Save the serializer to change the status of the selected stock items."""
        data = self.validated_data

        items = data['items']
        status = data['status']

        request = self.context['request']
        user = getattr(request, 'user', None)

        note = data.get('note', '')

        # Pre-cache the custom status values (to reduce DB hits)
        custom_status_codes = StockItem.STATUS_CLASS.custom_values()

        # Audit log entries are written in a single query
        with write_batched():
            for item in items:
                # Ignore items which are already in the desired status
                if item.compare_status(status, exact=True):
                    continue

                item.set_status(status, custom_values=custom_status_codes)

                # The status change is recorded as a regular update (with the provided note)
                with audit_event(item, None, notes=note, actor=user):
                    item.save(add_note=False)


class StockLocationTypeBriefSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for location type writes and embedded stock location details."""

    class Meta:
        """Serializer metaclass."""

        model = StockLocationType
        fields = ['pk', 'name', 'description', 'icon', 'location_count']

        read_only_fields = ['location_count']

    location_count = serializers.IntegerField(read_only=True, allow_null=True)


class StockLocationTypeSerializer(
    InvenTree.serializers.FilterableSerializerMixin, StockLocationTypeBriefSerializer
):
    """Serializer for the location type endpoints, with optional parameter data."""

    class Meta(StockLocationTypeBriefSerializer.Meta):
        """Metaclass options."""

        fields = [*StockLocationTypeBriefSerializer.Meta.fields, 'parameters']

    parameters = common.filters.enable_parameters_filter()

    @staticmethod
    def annotate_queryset(queryset):
        """Add location count to each location type."""
        return queryset.annotate(location_count=Count('stock_locations'))


class LocationTreeSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for a simple tree view."""

    class Meta:
        """Metaclass options."""

        model = StockLocation
        fields = [
            'pk',
            'name',
            'description',
            'pathstring',
            'parent',
            'tree_id',
            'level',
            'icon',
            'structural',
            'sublocations',
        ]

        read_only_fields = ['pathstring']

    sublocations = serializers.IntegerField(label=_('Sublocations'), read_only=True)

    @staticmethod
    def annotate_queryset(queryset):
        """Annotate the queryset with the number of sublocations."""
        return queryset.annotate(sublocations=stock.filters.annotate_sub_locations())


class LocationDeleteSerializer(serializers.Serializer):
    """Serializer for deleting a stock location."""

    class Meta:
        """Metaclass options."""

        fields = ['delete_stock_items', 'delete_sub_locations']

    delete_stock_items = serializers.BooleanField(
        required=True,
        label=_('Delete Stock Items'),
        help_text=_('Delete all stock items contained within this location'),
    )

    delete_sub_locations = serializers.BooleanField(
        required=True,
        label=_('Delete Sublocations'),
        help_text=_('Delete all sub-locations contained within this location'),
    )


@register_importer()
class LocationSerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTree.serializers.InvenTreeTaggitSerializer,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Detailed information about a stock location."""

    import_exclude_fields = []

    class Meta:
        """Metaclass options."""

        model = StockLocation
        fields = [
            'pk',
            'barcode_hash',
            'name',
            'level',
            'description',
            'parent',
            'pathstring',
            'path',
            'items',
            'sublocations',
            'owner',
            'effective_owner',
            'icon',
            'custom_icon',
            'structural',
            'external',
            'exclude_from_stock',
            'location_type',
            # Optional fields
            'location_type_detail',
            'tags',
            'parameters',
        ]
        read_only_fields = ['barcode_hash', 'icon', 'level', 'pathstring']

    @staticmethod
    def annotate_queryset(queryset):
        """Annotate extra information to the queryset."""
        # Annotate the number of stock items which exist in this category (including subcategories)

        queryset = queryset.prefetch_related('tags', 'location_type')

        queryset = queryset.annotate(
            items=stock.filters.annotate_location_items(),
            sublocations=stock.filters.annotate_sub_locations(),
            effective_owner=stock.filters.annotate_location_owner(),
        )

        return queryset

    parent = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.all(),
        many=False,
        allow_null=True,
        required=False,
        label=_('Parent Location'),
        help_text=_('Parent stock location'),
    )

    items = serializers.IntegerField(read_only=True, label=_('Stock Items'))

    sublocations = serializers.IntegerField(read_only=True, label=_('Sublocations'))

    effective_owner = serializers.IntegerField(
        read_only=True,
        allow_null=True,
        label=_('Effective Owner'),
        help_text=_(
            'Owner of this location, or the owner inherited from a parent location'
        ),
    )

    level = serializers.IntegerField(read_only=True)

    tags = common.filters.enable_tags_filter()

    path = OptionalField(
        serializer_class=TreePathSerializer,
        serializer_kwargs={
            'many': True,
            'source': 'get_path',
            'extra_fields': ['icon'],
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        filter_name='path_detail',
    )

    parameters = common.filters.enable_parameters_filter()

    # explicitly set this field, so it gets included for AutoSchema
    icon = serializers.CharField(read_only=True)

    # Detail for location type
    location_type_detail = StockLocationTypeBriefSerializer(
        source='location_type', read_only=True, allow_null=True, many=False
    )


class StockAssignmentItemSerializer(serializers.Serializer):
    """Serializer for a single StockItem with in StockAssignment request.

    Here, the particular StockItem is being assigned (manually) to a customer

    Fields:
        - item: StockItem object
    """

    class Meta:
        """Metaclass options."""

        fields = ['item']

    item = serializers.PrimaryKeyRelatedField(
        queryset=StockItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Stock Item'),
    )

    def validate_item(self, item):
        """Validate item.

        Ensures:
        - is in stock
        - Is salable
        - Is not allocated
        """
        # The item must currently be "in stock"
        if not item.in_stock:
            raise ValidationError(_('Item must be in stock'))

        # The base part must be "salable"
        if not item.part.salable:
            raise ValidationError(_('Part must be salable'))

        # The item must not be allocated to a sales order
        if item.sales_order_allocations.count() > 0:
            raise ValidationError(_('Item is allocated to a sales order'))

        # The item must not be allocated to a transfer order
        if item.transfer_order_allocations.count() > 0:
            raise ValidationError(_('Item is allocated to a transfer order'))

        # The item must not be allocated to a build order
        if item.allocations.count() > 0:
            raise ValidationError(_('Item is allocated to a build order'))

        return item


class StockAssignmentSerializer(serializers.Serializer):
    """Serializer for assigning one (or more) stock items to a customer.

    This is a manual assignment process, separate for (for example) a Sales Order
    """

    class Meta:
        """Metaclass options."""

        fields = ['items', 'customer', 'notes']

    items = StockAssignmentItemSerializer(many=True, required=True)

    customer = serializers.PrimaryKeyRelatedField(
        queryset=company.models.Company.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Customer'),
        help_text=_('Customer to assign stock items'),
    )

    def validate_customer(self, customer):
        """Make sure provided company is customer."""
        if customer and not customer.is_customer:
            raise ValidationError(_('Selected company is not a customer'))

        return customer

    notes = serializers.CharField(
        required=False,
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        allow_blank=True,
        label=_('Notes'),
        help_text=_('Stock assignment notes'),
    )

    def validate(self, data):
        """Make sure items were provided."""
        data = super().validate(data)

        items = data.get('items', [])

        if len(items) == 0:
            raise ValidationError(_('A list of stock items must be provided'))

        return data

    def save(self):
        """Assign stock."""
        request = self.context['request']

        user = getattr(request, 'user', None)

        data = self.validated_data

        items = data['items']
        customer = data['customer']
        notes = data.get('notes', '')

        from stock.consume import ConsumeRequest, consume_stock

        # Consume all of the items (in full) in a single batched operation
        consume_stock(
            [
                ConsumeRequest(item['item'], item['item'].quantity, customer)
                for item in items
            ],
            user=user,
            notes=notes,
        )


class StockMergeItemSerializer(serializers.Serializer):
    """Serializer for a single StockItem within the StockMergeSerializer class.

    Here, the individual StockItem is being checked for merge compatibility.
    """

    class Meta:
        """Metaclass options."""

        fields = ['item']

    item = serializers.PrimaryKeyRelatedField(
        queryset=StockItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Stock Item'),
    )

    def validate_item(self, item):
        """Make sure item can be merged."""
        # Check that the stock item is able to be merged
        item.can_merge(raise_error=True)

        return item


class StockMergeSerializer(serializers.Serializer):
    """Serializer for merging two (or more) stock items together."""

    class Meta:
        """Metaclass options."""

        fields = [
            'items',
            'location',
            'notes',
            'allow_mismatched_suppliers',
            'allow_mismatched_status',
        ]

    items = StockMergeItemSerializer(many=True, required=True)

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Location'),
        help_text=_('Destination stock location'),
    )

    notes = serializers.CharField(
        required=False,
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        allow_blank=True,
        label=_('Notes'),
        help_text=_('Stock merging notes'),
    )

    allow_mismatched_suppliers = serializers.BooleanField(
        required=False,
        label=_('Allow mismatched suppliers'),
        help_text=_('Allow stock items with different supplier parts to be merged'),
    )

    allow_mismatched_status = serializers.BooleanField(
        required=False,
        label=_('Allow mismatched status'),
        help_text=_('Allow stock items with different status codes to be merged'),
    )

    def validate(self, data):
        """Make sure all needed values are provided and that the items can be merged."""
        data = super().validate(data)

        items = data['items']

        if len(items) < 2:
            raise ValidationError(_('At least two stock items must be provided'))

        unique_items = set()

        # The "base item" is the first item
        base_item = items[0]['item']

        data['base_item'] = base_item

        # Ensure stock items are unique!
        for element in items:
            item = element['item']

            if item.pk in unique_items:
                raise ValidationError(_('Duplicate stock items'))

            unique_items.add(item.pk)

            # Checks from here refer to the "base_item"
            if item == base_item:
                continue

            # Check that this item can be merged with the base_item
            item.can_merge(
                raise_error=True,
                other=base_item,
                allow_mismatched_suppliers=data.get(
                    'allow_mismatched_suppliers', False
                ),
                allow_mismatched_status=data.get('allow_mismatched_status', False),
            )

        return data

    def save(self):
        """Actually perform the stock merging action.

        At this point we are confident that the merge can take place
        """
        data = self.validated_data

        base_item = data['base_item']
        items = data['items'][1:]

        request = self.context['request']
        user = getattr(request, 'user', None)

        items = []

        for item in data['items'][1:]:
            items.append(item['item'])

        base_item.merge_stock_items(
            items,
            allow_mismatched_suppliers=data.get('allow_mismatched_suppliers', False),
            allow_mismatched_status=data.get('allow_mismatched_status', False),
            user=user,
            location=data['location'],
            notes=data.get('notes', None),
        )


def validate_allocation_boundary(
    quantity, item_quantity, allocated, allow_entire: bool = False
) -> None:
    """Ensure that an operation does not take stock which is allocated.

    Allocations remain attached to the original stock item when it is split or reduced,
    so an operation which takes part of an allocated item must not take more than
    the unallocated quantity - otherwise the remaining allocations are left short.

    Arguments:
        quantity: The quantity to be taken from the stock item
        item_quantity: The (current) quantity of the stock item
        allocated: The total quantity allocated against the stock item
        allow_entire: If True, taking the entire item is permitted
            (e.g. a transfer, where the allocations move with the item)

    Raises:
        ValidationError: Against the 'quantity' field, if the allocation boundary is crossed
    """
    if allocated <= 0:
        return

    item_quantity = Decimal(item_quantity)

    if allow_entire and quantity >= item_quantity:
        return

    unallocated = max(item_quantity - Decimal(allocated), Decimal(0))

    if quantity <= unallocated:
        return

    unallocated = InvenTree.helpers.normalize(unallocated)

    if allow_entire:
        msg = _(
            'Stock item is allocated: move the entire quantity, '
            'or no more than the unallocated quantity ({unallocated})'
        ).format(unallocated=unallocated)
    else:
        msg = _(
            'Stock item is allocated: quantity must not exceed the unallocated quantity ({unallocated})'
        ).format(unallocated=unallocated)

    raise ValidationError({'quantity': msg})


class StockAdjustmentItemSerializer(serializers.Serializer):
    """Serializer for a single StockItem within a stock adjustment request.

    Required Fields:
        - item: StockItem object
        - quantity: Numerical quantity

    Optional Fields (may be used by external tools)
        - status: Change StockItem status code
        - packaging: Change StockItem packaging
        - batch: Change StockItem batch code

    The optional fields can be used to adjust values for individual stock items
    """

    class Meta:
        """Metaclass options."""

        fields = ['pk', 'quantity', 'batch', 'status', 'packaging', 'merge']

    def __init__(self, *args, **kwargs):
        """Initialize the serializer."""
        # Store the 'require_in_stock' status
        # Either True / False / None
        self.require_in_stock = kwargs.pop('require_in_stock', True)
        self.require_non_zero = kwargs.pop('require_non_zero', False)
        self.check_allocations = kwargs.pop('check_allocations', False)
        # If True, the entire quantity of an allocated item may be taken
        # (e.g. a transfer, where the allocations move with the item)
        self.allow_entire_allocated = kwargs.pop('allow_entire_allocated', True)

        super().__init__(*args, **kwargs)

    def validate(self, data):
        """Validate a single stock adjustment row."""
        data = super().validate(data)

        if self.check_allocations:
            self.check_row_allocations(data['pk'], data['quantity'])

        return data

    def check_row_allocations(self, stock_item: StockItem, quantity) -> None:
        """Prevent a partial move from splitting stock across an allocation boundary.

        Allocated quantities are bulk-fetched by the parent serializer into the
        '_stock_allocated' context cache. The remaining quantity of each item is
        tracked in the '_stock_remaining' context cache, as the same item may
        appear in multiple rows.
        """
        allocated_cache = self.context.get('_stock_allocated')

        if allocated_cache is None:
            allocated = stock_item.allocation_count()
        else:
            allocated = allocated_cache.get(stock_item.pk, Decimal(0))

        if allocated <= 0:
            return

        remaining = self.context.setdefault('_stock_remaining', {})
        item_qty = remaining.get(stock_item.pk, Decimal(stock_item.quantity))

        validate_allocation_boundary(
            quantity, item_qty, allocated, allow_entire=self.allow_entire_allocated
        )

        # A partial move (or removal) reduces the remaining quantity.
        # A full move relocates the entire item, which retains its quantity
        # (and allocations), so any subsequent row is still checked against it.
        if quantity < item_qty or not self.allow_entire_allocated:
            remaining[stock_item.pk] = item_qty - quantity

    pk = PrefetchedPrimaryKeyRelatedField(
        cache_key='_stockitems',
        queryset=StockItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label='stock_item',
        help_text=_('StockItem primary key value'),
    )

    def validate_pk(self, stock_item: StockItem) -> StockItem:
        """Ensure the stock item is valid."""
        if self.require_in_stock == True:
            allow_out_of_stock_transfer = get_global_setting(
                'STOCK_ALLOW_OUT_OF_STOCK_TRANSFER', backup_value=False, cache=False
            )

            if not allow_out_of_stock_transfer and not stock_item.is_in_stock(
                check_status=False, check_quantity=False, check_in_production=False
            ):
                raise ValidationError(_('Stock item is not in stock'))
        elif self.require_in_stock == False and stock_item.is_in_stock():
            raise ValidationError(_('Stock item is already in stock'))

        return stock_item

    quantity = serializers.DecimalField(
        max_digits=15, decimal_places=5, min_value=Decimal(0), required=True
    )

    def validate_quantity(self, quantity):
        """Validate the quantity value."""
        if self.require_non_zero and quantity <= 0:
            raise ValidationError(_('Quantity must be greater than zero'))

        if quantity < 0:
            raise ValidationError(_('Quantity must not be negative'))

        return quantity

    batch = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        label=_('Batch Code'),
        help_text=_('Batch code for this stock item'),
    )

    status = StockStatusCustomSerializer(
        include_no_change=True, default=None, required=False, allow_blank=True
    )

    packaging = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        label=_('Packaging'),
        help_text=_('Packaging this stock item is stored in'),
    )

    merge = serializers.BooleanField(
        default=False,
        required=False,
        label=_('Merge into existing stock'),
        help_text=_(
            'Merge this item into existing stock at the destination if possible'
        ),
    )


class StockAdjustmentSerializer(serializers.Serializer):
    """Base class for managing stock adjustment actions via the API."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'notes']

    items = StockAdjustmentItemSerializer(many=True)

    notes = serializers.CharField(
        required=False,
        max_length=StockItem.TRACKING_NOTES_MAX_LENGTH,
        allow_blank=True,
        label=_('Notes'),
        help_text=_('Stock transaction notes'),
    )

    def to_internal_value(self, data):
        """Bulk-fetch referenced StockItem objects before per-item validation.

        Populates the '_stockitems' context cache that PrefetchedPrimaryKeyRelatedField
        looks up against, avoiding one .get() query per item in the 'items' list.
        """
        pks = set()

        for item in data.get('items', []):
            try:
                pks.add(int(item.get('pk')))
            except (TypeError, ValueError):
                pass

        if pks:
            self.context['_stockitems'] = {
                obj.pk: obj
                for obj in StockItem.objects.filter(pk__in=pks).select_related(
                    'part', 'location'
                )
            }

        if getattr(self.fields['items'].child, 'check_allocations', False):
            # Bulk-fetch allocated quantities for the per-row allocation boundary check
            self.context['_stock_allocated'] = StockItem.bulk_allocation_count(
                self.context.get('_stockitems', {}).values()
            )
            self.context['_stock_remaining'] = {}

        return super().to_internal_value(data)

    def validate(self, data):
        """Make sure items are provided."""
        super().validate(data)

        items = data.get('items', [])

        if len(items) == 0:
            raise ValidationError(_('A list of stock items must be provided'))

        # Process items in stable (pk) order, so that concurrent multi-item
        # requests acquire database row locks in the same order (deadlock avoidance)
        data['items'] = sorted(items, key=lambda entry: entry['pk'].pk)

        return data


class StockCountSerializer(StockAdjustmentSerializer):
    """Serializer for counting stock items."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'notes', 'location']

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.filter(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Location'),
        help_text=_('Set stock location for counted items (optional)'),
    )

    def validate_location(self, location):
        """Validate the provided location."""
        if location and location.structural:
            raise ValidationError(
                _('Structural locations cannot be assigned stock items')
            )

        return location

    def save(self):
        """Count stock."""
        request = self.context['request']

        data = self.validated_data
        items = data['items']
        notes = data.get('notes', '')
        location = data.get('location', None)

        with (
            transaction.atomic(),
            batch_events(),
            write_batched(),
            batch_offload_tasks(),
        ):
            for item in items:
                stock_item = item['pk']
                quantity = item['quantity']

                # Optional fields
                extra = {}

                for field_name in StockItem.optional_transfer_fields():
                    if field_value := item.get(field_name, None):
                        extra[field_name] = field_value

                if location is not None:
                    extra['location'] = location

                stock_item.stocktake(quantity, request.user, notes=notes, **extra)


class StockAddSerializer(StockAdjustmentSerializer):
    """Serializer for adding stock to stock item(s)."""

    def save(self):
        """Add stock."""
        request = self.context['request']

        data = self.validated_data
        notes = data.get('notes', '')

        with (
            transaction.atomic(),
            batch_events(),
            write_batched(),
            batch_offload_tasks(),
        ):
            for item in data['items']:
                stock_item = item['pk']
                quantity = item['quantity']

                if quantity is None or quantity <= 0:
                    # Ignore in this case - no stock to add
                    continue

                # Optional fields
                extra = {}

                for field_name in StockItem.optional_transfer_fields():
                    if field_value := item.get(field_name, None):
                        extra[field_name] = field_value

                stock_item.add_stock(quantity, request.user, notes=notes, **extra)


class StockRemoveItemSerializer(StockAdjustmentItemSerializer):
    """Include the quantity actually removed for each requested adjustment."""

    removed_quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=5,
        read_only=True,
        default=Decimal(0),
        help_text=_(
            'Quantity actually removed, which may be less than the requested quantity'
        ),
    )


class StockRemoveSerializer(StockAdjustmentSerializer):
    """Serializer for removing stock from stock item(s)."""

    # Check allocations per-row during validation,
    # so that any error is reported against the offending row
    items = StockRemoveItemSerializer(
        many=True, check_allocations=True, allow_entire_allocated=False
    )

    def save(self):
        """Remove stock."""
        request = self.context['request']

        data = self.validated_data
        notes = data.get('notes', '')

        with (
            transaction.atomic(),
            batch_events(),
            write_batched(),
            batch_offload_tasks(),
        ):
            # Ignore items with no stock to remove
            items = [
                item
                for item in data['items']
                if item['quantity'] is not None and item['quantity'] > 0
            ]

            # Lock each row first (items are already sorted by pk - deadlock avoidance),
            # so that the allocation check below sees the current committed quantity
            items = [item for item in items if item['pk'].lock_quantity()]

            # Fetch allocated quantities for all items at once (3 queries in total),
            # rather than calling allocation_count() for each item (3 queries per item)
            allocated = StockItem.bulk_allocation_count([item['pk'] for item in items])

            for item in items:
                stock_item = item['pk']
                quantity = item['quantity']

                # Re-check against the locked (committed) quantity,
                # in case allocations changed after validation
                try:
                    validate_allocation_boundary(
                        quantity, stock_item.quantity, allocated.get(stock_item.pk, 0)
                    )
                except ValidationError as exc:
                    # Rows have been re-ordered, so the error cannot be mapped to a row
                    raise ValidationError({
                        'non_field_errors': [
                            f'{stock_item}: {msg}'
                            for msg in exc.detail.get('quantity', [])
                        ]
                    })

                # Optional fields
                extra = {}

                for field_name in StockItem.optional_transfer_fields():
                    if field_value := item.get(field_name, None):
                        extra[field_name] = field_value

                # The row is locked above. Measure each removal separately, even
                # when multiple entries refer to the same stock item.
                before = stock_item.quantity
                stock_item.take_stock(quantity, request.user, notes=notes, **extra)
                item['removed_quantity'] = before - stock_item.quantity


class StockTransferSerializer(StockAdjustmentSerializer):
    """Serializer for transferring (moving) stock item(s)."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'notes', 'location']

    items = StockAdjustmentItemSerializer(
        many=True, require_non_zero=True, check_allocations=True
    )

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.filter(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Location'),
        help_text=_('Destination stock location'),
    )

    def validate_location(self, location):
        """Validate the provided location."""
        if location and location.structural:
            raise ValidationError(
                _('Structural locations cannot be assigned stock items')
            )

        return location

    def save(self):
        """Transfer stock."""
        request = self.context['request']

        data = self.validated_data

        items = data['items']
        notes = data.get('notes', '')
        location = data['location']

        with (
            transaction.atomic(),
            batch_events(),
            write_batched(),
            batch_offload_tasks(),
        ):
            for item in items:
                # Required fields
                stock_item = item['pk']
                quantity = item['quantity']
                merge = item.get('merge', False)

                # Optional fields
                kwargs = {}

                for field_name in StockItem.optional_transfer_fields():
                    if field_value := item.get(field_name, None):
                        kwargs[field_name] = field_value

                if merge:
                    target = stock_item.find_merge_target(
                        location, status=kwargs.get('status')
                    )

                    if target:
                        merge_kwargs = {
                            'location': location,
                            'notes': notes,
                            'user': request.user,
                            **kwargs,
                        }

                        if quantity < stock_item.quantity:
                            transfer_deltas = {}

                            piece = stock_item.splitStock(
                                quantity,
                                location,
                                request.user,
                                notes=notes,
                                allow_production=True,
                                record_tracking=False,
                                split_transfer_deltas=transfer_deltas,
                                **kwargs,
                            )

                            if not piece:
                                continue

                            merge_kwargs['transfer_deltas'] = transfer_deltas
                            target.merge_stock_items([piece], **merge_kwargs)
                        else:
                            transfer_deltas = {'stockitem': stock_item}

                            if location:
                                transfer_deltas['location'] = location

                            for field_name in StockItem.optional_transfer_fields():
                                if field_name in kwargs:
                                    transfer_deltas[field_name] = kwargs[field_name]

                            # If the transfer changes the status, persist the transition
                            # before merging/deleting the item so the status change is audited
                            if (status := kwargs.get('status')) and not (
                                stock_item.compare_status(status, exact=True)
                            ):
                                if stock_item.set_status(status):
                                    with audit_event(
                                        stock_item,
                                        None,
                                        notes=notes,
                                        actor=request.user,
                                    ):
                                        stock_item.save(add_note=False)

                            merge_kwargs['transfer_deltas'] = transfer_deltas
                            target.merge_stock_items([stock_item], **merge_kwargs)

                        continue

                stock_item.move(
                    location, notes, request.user, quantity=quantity, **kwargs
                )


class StockReturnSerializer(StockAdjustmentSerializer):
    """Serializer class for returning stock item(s) into stock."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'notes', 'location']

    items = StockAdjustmentItemSerializer(
        many=True, require_in_stock=False, require_non_zero=True
    )

    location = serializers.PrimaryKeyRelatedField(
        queryset=StockLocation.objects.filter(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Location'),
        help_text=_('Destination stock location'),
    )

    def validate_location(self, location):
        """Validate the provided location."""
        if location and location.structural:
            raise ValidationError(
                _('Structural locations cannot be assigned stock items')
            )

        return location

    merge = serializers.BooleanField(
        default=False,
        required=False,
        label=_('Merge into existing stock'),
        help_text=_('Merge returned items into existing stock items if possible'),
    )

    def save(self):
        """Return the provided items into stock."""
        request = self.context['request']
        data = self.validated_data
        items = data['items']
        merge = data.get('merge', False)
        notes = data.get('notes', '')
        location = data['location']

        with transaction.atomic():
            for item in items:
                stock_item = item['pk']
                quantity = item.get('quantity', None)

                # Optional fields
                kwargs = {'notes': notes}

                for field_name in StockItem.optional_transfer_fields():
                    if field_value := item.get(field_name, None):
                        kwargs[field_name] = field_value

                stock_item.return_to_stock(
                    location,
                    quantity=quantity,
                    merge=merge,
                    user=request.user,
                    **kwargs,
                )


class StockItemSerialNumbersSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for extra serial number information about a stock item."""

    class Meta:
        """Metaclass options."""

        model = StockItem
        fields = ['next', 'previous']

    next = StockItemSerializer(
        read_only=True, source='get_next_stock_item', label=_('Next Serial Number')
    )

    previous = StockItemSerializer(
        read_only=True,
        source='get_previous_stock_item',
        label=_('Previous Serial Number'),
    )
