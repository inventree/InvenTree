"""JSON serializers for the Order API."""

from decimal import Decimal

from django.core.exceptions import NON_FIELD_ERRORS
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models, transaction
from django.db.models import BooleanField, Case, ExpressionWrapper, F, Q, Value, When
from django.db.models.functions import Coalesce, Greatest
from django.utils.translation import gettext_lazy as _

from rest_framework import serializers
from rest_framework.serializers import ValidationError
from sql_util.utils import SubqueryCount, SubquerySum

import build.serializers
import common.filters
import common.models
import company.models as company_models
import order.models
import part.filters as part_filters
import stock.models
import stock.serializers
from audit.helpers import write_batched
from common.settings import get_global_setting
from company.serializers import (
    AddressBriefSerializer,
    CompanyBriefSerializer,
    ContactSerializer,
    SupplierPartSerializer,
)
from data_exporter.mixins import DataExportSerializerMixin
from generic.states.fields import InvenTreeCustomStatusSerializerMixin
from importer.registry import register_importer
from InvenTree.helpers import extract_serial_numbers, hash_barcode, normalize, str2bool
from InvenTree.mixins import DataImportExportSerializerMixin
from InvenTree.serializers import (
    CustomStatusSerializerMixin,
    DuplicateOptionsSerializer,
    FilterableSerializerMixin,
    InvenTreeCurrencySerializer,
    InvenTreeDecimalField,
    InvenTreeModelSerializer,
    InvenTreeMoneySerializer,
    InvenTreeTaggitSerializer,
    OptionalField,
    apply_duplicate_copy_options,
)
from InvenTree.tasks import batch_offload_tasks
from order.status_codes import (
    PurchaseOrderStatusGroups,
    ReturnOrderLineStatus,
    ReturnOrderStatus,
    SalesOrderStatusGroups,
    TransferOrderStatusGroups,
)
from part.serializers import PartBriefSerializer
from plugin.base.event.events import batch_events
from stock.allocations import StockAllocationUpdateMixin, record_allocations_created
from stock.status_codes import StockStatus
from users.serializers import OwnerSerializer, UserSerializer


class TotalPriceMixin(serializers.Serializer):
    """Serializer mixin which provides total price fields."""

    total_price = InvenTreeMoneySerializer(allow_null=True, read_only=True)

    order_currency = InvenTreeCurrencySerializer(
        allow_blank=True,
        allow_null=True,
        required=False,
        label=_('Order Currency'),
        help_text=_('Currency for this order (leave blank to use company default)'),
    )


class AbstractOrderSerializer(
    CustomStatusSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTreeTaggitSerializer,
    FilterableSerializerMixin,
    serializers.Serializer,
):
    """Abstract serializer class which provides fields common to all order types."""

    export_exclude_fields = ['notes']
    import_exclude_fields = ['notes']

    # Number of line items in this order
    line_items = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Line Items')
    )

    # Number of completed line items (this is an annotated field)
    completed_lines = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Completed Lines')
    )

    # status field cannot be set directly
    status = serializers.IntegerField(read_only=True, label=_('Order Status'))

    # can be set directly, but must be valid for the current order status
    status_custom_key = serializers.IntegerField(
        label=_('Custom Status Key'),
        help_text=_('Update order status to a custom value for this logical value'),
        allow_null=True,
        default=None,
    )

    # Reference string is *required*
    reference = serializers.CharField(required=True)

    # Detail for point-of-contact field
    contact_detail = OptionalField(
        serializer_class=ContactSerializer,
        serializer_kwargs={
            'source': 'contact',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['contact'],
    )

    # Detail for responsible field
    responsible_detail = OptionalField(
        serializer_class=OwnerSerializer,
        serializer_kwargs={
            'source': 'responsible',
            'read_only': True,
            'allow_null': True,
            'many': False,
        },
        default_include=True,
        prefetch_fields=['responsible', 'responsible__owner'],
    )

    project_code_label = common.filters.enable_project_label_filter()
    project_code_detail = common.filters.enable_project_code_filter()

    # Detail for address field
    address_detail = OptionalField(
        serializer_class=AddressBriefSerializer,
        serializer_kwargs={
            'source': 'address',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['address'],
    )

    parameters = common.filters.enable_parameters_filter()

    tags = common.filters.enable_tags_filter()

    # Boolean field indicating if this order is overdue (Note: must be annotated)
    overdue = serializers.BooleanField(read_only=True, allow_null=True)

    barcode_hash = serializers.CharField(read_only=True)

    # Note: The creation date may be specified (e.g. when creating a historical order),
    # otherwise it defaults to the current date when the order is created
    creation_date = serializers.DateField(
        required=False, allow_null=True, label=_('Creation Date')
    )

    created_by = UserSerializer(read_only=True)

    # Note: The 'duplicate' field must be defined by each concrete serializer class,
    # as it requires a queryset specific to the order model type

    def validate_reference(self, reference):
        """Custom validation for the reference field."""
        self.Meta.model.validate_reference_field(reference)
        return reference

    def validate_status_custom_key(self, value):
        """Validate the status_custom_key field.

        Ensure the custom status key is valid for the logical order status.
        """
        if value is None:
            return value

        from generic.states.custom import get_logical_value

        if not isinstance(value, int):
            raise ValidationError(_('Custom status key must be an integer'))

        try:
            custom_status = get_logical_value(
                value, model=self.Meta.model._meta.model_name
            )
        except Exception:
            raise ValidationError(_('Invalid custom status key'))

        if custom_status.logical_key is not self.instance.status:
            raise ValidationError(_('Invalid custom status key for this order status'))

        return value

    def get_fields(self):
        """Dynamically set creation_date as read-only on update operations."""
        fields = super().get_fields()

        # Make creation_date read-only when updating an existing order
        if self.instance is not None and 'creation_date' in fields:
            fields['creation_date'].read_only = True

        return fields

    @staticmethod
    def annotate_queryset(queryset):
        """Add extra information to the queryset."""
        queryset = queryset.annotate(line_items=SubqueryCount('lines'))
        queryset = queryset.select_related('created_by')

        return queryset

    @staticmethod
    def order_fields(extra_fields):
        """Construct a set of fields for this serializer."""
        return [
            'pk',
            'created_by',
            'creation_date',
            'issue_date',
            'start_date',
            'target_date',
            'description',
            'line_items',
            'completed_lines',
            'link',
            'project_code',
            'reference',
            'responsible',
            'contact',
            'address',
            'status',
            'status_text',
            'status_custom_key',
            'barcode_hash',
            'overdue',
            'duplicate',
            # Extra detail fields
            'address_detail',
            'contact_detail',
            'project_code_detail',
            'project_code_label',
            'responsible_detail',
            'parameters',
            'tags',
            *extra_fields,
        ]

    def clean_line_item(self, line):
        """Clean a line item object (when duplicating)."""
        line.pk = None
        line.order = self

    @transaction.atomic
    def create(self, validated_data):
        """Create a new order object.

        Optionally, copy line items from an existing order.
        """
        duplicate = validated_data.pop('duplicate', None)

        instance = super().create(validated_data)

        if duplicate:
            original = duplicate['original']

            if duplicate.get('copy_lines', False):
                for line in original.lines.all():
                    instance.clean_line_item(line)
                    line.save()

            if duplicate.get('copy_extra_lines', False):
                for line in original.extra_lines.all():
                    line.pk = None
                    line.order = instance
                    line.save()

            apply_duplicate_copy_options(
                instance,
                duplicate,
                original,
                copy_notes=False,
                copy_parameters=False,
                copy_attachments=False,
            )

        return instance


class AbstractLineItemSerializer(FilterableSerializerMixin, serializers.Serializer):
    """Abstract serializer for LineItem object."""

    @staticmethod
    def line_fields(extra_fields):
        """Construct a set of fields for this serializer."""
        return [
            'pk',
            'line',
            'link',
            'notes',
            'order',
            'project_code',
            'quantity',
            'reference',
            'target_date',
            # Filterable detail fields
            'order_detail',
            'project_code_label',
            'project_code_detail',
            *extra_fields,
        ]

    target_date = serializers.DateField(
        required=False, allow_null=True, label=_('Target Date')
    )

    discount = InvenTreeDecimalField(required=False)

    project_code_label = common.filters.enable_project_label_filter()

    project_code_detail = common.filters.enable_project_code_filter()


class AbstractExtraLineSerializer(
    DataImportExportSerializerMixin, FilterableSerializerMixin, serializers.Serializer
):
    """Abstract Serializer for a ExtraLine object."""

    @staticmethod
    def extra_line_fields(extra_fields):
        """Construct a set of fields for this serializer."""
        return [
            'pk',
            'line',
            'description',
            'discount',
            'link',
            'notes',
            'order',
            'price',
            'price_currency',
            'project_code',
            'quantity',
            'reference',
            'target_date',
            'total_price',
            # Filterable detail fields
            'order_detail',
            'project_code_label',
            'project_code_detail',
            *extra_fields,
        ]

    quantity = serializers.FloatField()

    discount = InvenTreeDecimalField(required=False)

    price = InvenTreeMoneySerializer(allow_null=True)

    price_currency = InvenTreeCurrencySerializer()

    total_price = InvenTreeMoneySerializer(
        source='total_line_price', allow_null=True, read_only=True
    )

    project_code_label = common.filters.enable_project_label_filter()

    project_code_detail = common.filters.enable_project_code_filter()


class AbstractExtraLineMeta:
    """Abstract Meta for ExtraLine."""

    fields = [
        'pk',
        'description',
        'discount',
        'quantity',
        'reference',
        'notes',
        'context',
        'order',
        'order_detail',
        'price',
        'price_currency',
        'total_price',
        'link',
    ]


@register_importer()
class PurchaseOrderSerializer(
    TotalPriceMixin,
    InvenTreeCustomStatusSerializerMixin,
    AbstractOrderSerializer,
    InvenTreeModelSerializer,
):
    """Serializer for a PurchaseOrder object."""

    class Meta:
        """Metaclass options."""

        model = order.models.PurchaseOrder
        fields = AbstractOrderSerializer.order_fields([
            'complete_date',
            'supplier',
            'supplier_detail',
            'supplier_reference',
            'supplier_name',
            'total_price',
            'order_currency',
            'destination',
            'receiving_company',
            'receiving_company_detail',
            'delivery_address',
            'delivery_address_detail',
            'updated_at',
        ])
        read_only_fields = ['issue_date', 'complete_date', 'updated_at']
        extra_kwargs = {
            'supplier': {'required': True},
            'order_currency': {'required': False},
        }

    def skip_create_fields(self):
        """Skip these fields when instantiating a new object."""
        fields = super().skip_create_fields()

        return [*fields, 'duplicate']

    def __init__(self, *args, **kwargs):
        """Set a dynamic default for the 'destination' field, on creation only."""
        super().__init__(*args, **kwargs)

        if self.instance is None:
            location_pk = get_global_setting(
                'PURCHASEORDER_DEFAULT_RECEIVE_LOCATION', backup_value=None
            )

            if location_pk:
                self.fields[
                    'destination'
                ].default = stock.models.StockLocation.objects.filter(
                    pk=location_pk
                ).first()

    duplicate = DuplicateOptionsSerializer(
        order.models.PurchaseOrder.objects.all(),
        copy_lines=True,
        copy_extra_lines=True,
        copy_parameters=True,
        copy_notes=True,
        copy_attachments=True,
    )

    @staticmethod
    def annotate_queryset(queryset):
        """Add extra information to the queryset.

        - Number of lines in the PurchaseOrder
        - Overdue status of the PurchaseOrder
        """
        queryset = AbstractOrderSerializer.annotate_queryset(queryset)

        queryset = queryset.annotate(
            completed_lines=SubqueryCount(
                'lines', filter=Q(quantity__lte=F('received'))
            )
        )

        queryset = queryset.annotate(
            overdue=Case(
                When(
                    order.models.PurchaseOrder.overdue_filter(),
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        queryset = queryset.prefetch_related('created_by')

        return queryset

    supplier_name = serializers.CharField(
        source='supplier.name', read_only=True, label=_('Supplier Name')
    )

    supplier_detail = OptionalField(
        serializer_class=CompanyBriefSerializer,
        serializer_kwargs={
            'source': 'supplier',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['supplier'],
    )

    receiving_company_detail = OptionalField(
        serializer_class=CompanyBriefSerializer,
        serializer_kwargs={
            'source': 'receiving_company',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['receiving_company'],
    )

    delivery_address_detail = OptionalField(
        serializer_class=AddressBriefSerializer,
        serializer_kwargs={
            'source': 'delivery_address',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['delivery_address'],
    )


class OrderAdjustSerializer(serializers.Serializer):
    """Generic serializer class for adjusting the status of an order."""

    class Meta:
        """Metaclass options.

        By default, there are no fields required for this serializer type.
        """

        fields = []

    @property
    def order(self):
        """Return the order object associated with this serializer.

        Note: It is passed in via the serializer context data.
        """
        return self.context['order']


class PurchaseOrderCompleteSerializer(OrderAdjustSerializer):
    """Serializer for completing a purchase order."""

    class Meta:
        """Metaclass options."""

        fields = ['accept_incomplete']

    accept_incomplete = serializers.BooleanField(
        label=_('Accept Incomplete'),
        help_text=_('Allow order to be closed with incomplete line items'),
        required=False,
        default=False,
    )

    def validate_accept_incomplete(self, value):
        """Check if the 'accept_incomplete' field is required."""
        order = self.context['order']

        if not value and not order.is_complete:
            raise ValidationError(_('Order has incomplete line items'))

        return value

    def get_context_data(self):
        """Custom context information for this serializer."""
        order = self.context['order']

        return {'is_complete': order.is_complete}


@register_importer()
class PurchaseOrderLineItemSerializer(
    DataImportExportSerializerMixin,
    AbstractLineItemSerializer,
    InvenTreeModelSerializer,
):
    """Serializer class for the PurchaseOrderLineItem model."""

    class Meta:
        """Metaclass options."""

        model = order.models.PurchaseOrderLineItem
        fields = AbstractLineItemSerializer.line_fields([
            'part',
            'build_order',
            'discount',
            'overdue',
            'received',
            'purchase_price',
            'purchase_price_currency',
            'auto_pricing',
            'destination',
            'total_price',
            'merge_items',
            'sku',
            'mpn',
            'ipn',
            'internal_part',
            'internal_part_name',
            # Filterable detail fields
            'build_order_detail',
            'destination_detail',
            'part_detail',
            'supplier_part_detail',
        ])

    def skip_create_fields(self):
        """Return a list of fields to skip when creating a new object."""
        return ['auto_pricing', 'merge_items', *super().skip_create_fields()]

    @staticmethod
    def annotate_queryset(queryset):
        """Add some extra annotations to this queryset.

        - "overdue" status (boolean field)
        """
        queryset = queryset.prefetch_related(
            'order',
            'order__responsible',
            'order__stock_items',
            'part',
            'part__part',
            'part__part__pricing_data',
            'part__part__default_location',
            'part__supplier',
            'part__manufacturer_part',
            'part__manufacturer_part__manufacturer',
        )

        queryset = queryset.annotate(
            overdue=Case(
                When(
                    order.models.PurchaseOrderLineItem.get_overdue_filter(),
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        return queryset

    part = serializers.PrimaryKeyRelatedField(
        queryset=company_models.SupplierPart.objects.all(),
        many=False,
        required=True,
        allow_null=True,
        label=_('Supplier Part'),
    )

    quantity = serializers.FloatField(min_value=0, required=True)

    def validate_quantity(self, quantity):
        """Validation for the 'quantity' field."""
        if quantity <= 0:
            raise ValidationError(_('Quantity must be greater than zero'))

        return quantity

    def validate_purchase_order(self, purchase_order):
        """Validation for the 'purchase_order' field."""
        if purchase_order.status not in PurchaseOrderStatusGroups.OPEN:
            raise ValidationError(_('Order is not open'))

        return purchase_order

    received = serializers.FloatField(default=0, read_only=True)

    overdue = serializers.BooleanField(read_only=True, allow_null=True)

    total_price = InvenTreeMoneySerializer(
        source='total_line_price', allow_null=True, read_only=True
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'get_base_part',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        filter_name='part_detail',
    )

    supplier_part_detail = OptionalField(
        serializer_class=SupplierPartSerializer,
        serializer_kwargs={
            'source': 'part',
            'brief': True,
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        filter_name='part_detail',
    )

    purchase_price = InvenTreeMoneySerializer(allow_null=True)

    auto_pricing = serializers.BooleanField(
        label=_('Auto Pricing'),
        help_text=_(
            'Automatically calculate purchase price based on supplier part data'
        ),
        default=False,
    )

    destination_detail = OptionalField(
        serializer_class=stock.serializers.LocationBriefSerializer,
        serializer_kwargs={
            'source': 'get_destination',
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['destination', 'order__destination'],
    )

    purchase_price_currency = InvenTreeCurrencySerializer(
        help_text=_('Purchase price currency')
    )

    order_detail = OptionalField(
        serializer_class=PurchaseOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'read_only': True,
            'allow_null': True,
            'many': False,
        },
        default_include=True,
    )

    build_order_detail = OptionalField(
        serializer_class=build.serializers.BuildSerializer,
        serializer_kwargs={
            'source': 'build_order',
            'read_only': True,
            'allow_null': True,
            'many': False,
        },
        default_include=True,
        prefetch_fields=[
            'build_order__responsible',
            'build_order__issued_by',
            'build_order__part',
        ],
    )

    merge_items = serializers.BooleanField(
        label=_('Merge Items'),
        help_text=_(
            'Merge items with the same part, destination and target date into one line item'
        ),
        default=True,
        write_only=True,
    )

    def __init__(self, *args, **kwargs):
        """Set dynamic defaults for create-only fields."""
        super().__init__(*args, **kwargs)

        self.fields['merge_items'].default = get_global_setting(
            'PURCHASEORDER_MERGE_LINE_ITEMS', backup_value=True
        )

    sku = serializers.CharField(
        source='part.SKU', read_only=True, allow_null=True, label=_('SKU')
    )

    mpn = serializers.CharField(
        source='part.manufacturer_part.MPN',
        read_only=True,
        allow_null=True,
        label=_('MPN'),
    )

    ipn = serializers.CharField(
        source='part.part.IPN',
        read_only=True,
        allow_null=True,
        label=_('Internal Part Number'),
    )

    internal_part = serializers.PrimaryKeyRelatedField(
        source='part.part', read_only=True, many=False, label=_('Internal Part')
    )

    internal_part_name = serializers.CharField(
        source='part.part.name', read_only=True, label=_('Internal Part Name')
    )

    def validate(self, data):
        """Custom validation for the serializer.

        - Ensure the supplier_part field is supplied
        - Ensure the purchase_order field is supplied
        - Ensure that the supplier_part and supplier references match
        """
        data = super().validate(data)

        supplier_part = data.get('part', None)
        purchase_order = data.get('order', None)

        if not supplier_part:
            raise ValidationError({'part': _('Supplier part must be specified')})

        if not purchase_order:
            raise ValidationError({'order': _('Purchase order must be specified')})

        # Check that the supplier part and purchase order match
        if (
            supplier_part is not None
            and supplier_part.supplier != purchase_order.supplier
        ):
            raise ValidationError({
                'part': _('Supplier must match purchase order'),
                'order': _('Purchase order must match supplier'),
            })

        return data


@register_importer()
class PurchaseOrderExtraLineSerializer(
    AbstractExtraLineSerializer, InvenTreeModelSerializer
):
    """Serializer for a PurchaseOrderExtraLine object."""

    class Meta(AbstractExtraLineMeta):
        """Metaclass options."""

        model = order.models.PurchaseOrderExtraLine
        fields = AbstractExtraLineSerializer.extra_line_fields([])

    order_detail = OptionalField(
        serializer_class=PurchaseOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )


class PurchaseOrderLineItemReceiveSerializer(serializers.Serializer):
    """A serializer for receiving a single purchase order line item against a purchase order."""

    class Meta:
        """Metaclass options."""

        fields = [
            'barcode',
            'line_item',
            'location',
            'quantity',
            'status',
            'batch_code',
            'expiry_date',
            'serial_numbers',
            'packaging',
            'note',
            'project_code',
        ]

    line_item = serializers.PrimaryKeyRelatedField(
        queryset=order.models.PurchaseOrderLineItem.objects.select_related(
            'part__part'
        ),
        allow_null=False,
        required=True,
        label=_('Line Item'),
    )

    location = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockLocation.objects.all(),
        many=False,
        allow_null=True,
        required=False,
        label=_('Location'),
        help_text=_('Select destination location for received items'),
    )

    quantity = serializers.DecimalField(
        max_digits=15, decimal_places=5, min_value=Decimal(0), required=True
    )

    def validate_quantity(self, quantity):
        """Validation for the 'quantity' field."""
        if quantity <= 0:
            raise ValidationError(_('Quantity must be greater than zero'))

        return quantity

    batch_code = serializers.CharField(
        max_length=stock.models.StockItem._meta.get_field('batch').max_length,
        label=_('Batch Code'),
        help_text=_('Enter batch code for incoming stock items'),
        required=False,
        default='',
        allow_blank=True,
    )

    expiry_date = serializers.DateField(
        label=_('Expiry Date'),
        help_text=_('Enter expiry date for incoming stock items'),
        required=False,
        allow_null=True,
        default=None,
    )

    serial_numbers = serializers.CharField(
        label=_('Serial Numbers'),
        help_text=_('Enter serial numbers for incoming stock items'),
        required=False,
        default='',
        allow_blank=True,
    )

    status = stock.serializers.StockStatusCustomSerializer(default=StockStatus.OK.value)

    packaging = serializers.CharField(
        max_length=stock.models.StockItem._meta.get_field('packaging').max_length,
        label=_('Packaging'),
        help_text=_('Override packaging information for incoming stock items'),
        required=False,
        default='',
        allow_blank=True,
    )

    note = serializers.CharField(
        max_length=stock.models.StockItem.TRACKING_NOTES_MAX_LENGTH,
        label=_('Note'),
        help_text=_('Additional note for incoming stock items'),
        required=False,
        default='',
        allow_blank=True,
    )

    project_code = serializers.PrimaryKeyRelatedField(
        queryset=common.models.ProjectCode.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Project Code'),
        help_text=_('Select project code for incoming stock items'),
    )

    barcode = serializers.CharField(
        max_length=stock.models.StockItem._meta.get_field('barcode_data').max_length,
        label=_('Barcode'),
        help_text=_('Scanned barcode'),
        default='',
        required=False,
        allow_null=True,
        allow_blank=True,
    )

    def validate_barcode(self, barcode):
        """Cannot check in a LineItem with a barcode that is already assigned."""
        # Ignore empty barcode values
        if not barcode or barcode.strip() == '':
            return None

        barcode_hash = hash_barcode(barcode)

        if stock.models.StockItem.lookup_barcode(barcode_hash) is not None:
            raise ValidationError(_('Barcode is already in use'))

        return barcode

    def validate(self, data):
        """Custom validation for the serializer.

        - Integer quantity must be provided for serialized stock
        - Validate serial numbers (if provided, or if required by the part)
        """
        data = super().validate(data)

        line_item = data['line_item']
        quantity = data['quantity']
        serial_numbers = data.get('serial_numbers', '').strip()

        # Virtual parts are not received into stock
        if line_item.part and not line_item.part.part.virtual:
            line_item.part.part.validate_serial_required(
                serial_numbers, field='serial_numbers'
            )

        # If serial numbers are provided
        if serial_numbers:
            supplier_part = line_item.part
            base_part = supplier_part.part
            base_quantity = supplier_part.base_quantity(quantity)

            try:
                # Pass the serial numbers through to the parent serializer once validated
                data['serials'] = extract_serial_numbers(
                    serial_numbers,
                    base_quantity,
                    base_part.get_latest_serial_number(),
                    part=base_part,
                )
            except DjangoValidationError as e:
                raise ValidationError({'serial_numbers': e.messages})

            invalid_serials = []

            # Check the serial numbers are valid
            for serial in data['serials']:
                try:
                    base_part.validate_serial_number(serial, raise_error=True)
                except (ValidationError, DjangoValidationError):
                    invalid_serials.append(serial)

            if len(invalid_serials) > 0:
                msg = _('The following serial numbers already exist or are invalid')
                msg += ': ' + ', '.join(invalid_serials)
                raise ValidationError({'serial_numbers': msg})

        return data


class PurchaseOrderReceiveSerializer(serializers.Serializer):
    """Serializer for receiving items against a PurchaseOrder."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'location', 'batch_code', 'project_code']

    items = PurchaseOrderLineItemReceiveSerializer(many=True)

    location = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockLocation.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Location'),
        help_text=_('Select destination location for received items'),
    )

    batch_code = serializers.CharField(
        max_length=stock.models.StockItem._meta.get_field('batch').max_length,
        label=_('Batch Code'),
        help_text=_(
            'Enter batch code for incoming stock items - applied to any line item which does not specify its own batch code'
        ),
        required=False,
        default='',
        allow_blank=True,
    )

    project_code = serializers.PrimaryKeyRelatedField(
        queryset=common.models.ProjectCode.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Project Code'),
        help_text=_(
            'Select project code for incoming stock items - applied to any line item which does not specify its own project code'
        ),
    )

    def validate(self, data):
        """Custom validation for the serializer.

        - Ensure line items are provided
        - Check that a location is specified
        """
        super().validate(data)

        order = self.context['order']
        items = data.get('items', [])

        location = data.get('location', order.destination)
        batch_code = data.get('batch_code', '')
        has_top_level_project_code = 'project_code' in data
        top_level_project_code = data.get('project_code', None)

        if len(items) == 0:
            raise ValidationError(_('Line items must be provided'))

        # Ensure barcodes are unique
        unique_barcodes = set()

        # Ensure serial numbers are unique across all line items in this request
        # (each line is only validated against the *database* individually)
        unique_serials = set()
        serials_globally_unique = get_global_setting(
            'SERIAL_NUMBER_GLOBALLY_UNIQUE', False
        )

        # Check if the location is not specified for any particular item
        for item in items:
            line = item['line_item']

            if not item.get('location', None):
                # If a global location is specified, use that
                item['location'] = location

            if not item['location']:
                # The line item specifies a location?
                item['location'] = line.get_destination()

            if not item['location']:
                raise ValidationError({
                    'location': _('Destination location must be specified')
                })

            # If no batch code is specified for this line item, fall back to the top-level value
            if not item.get('batch_code'):
                item['batch_code'] = batch_code

            # Resolve project code for this line item:
            # - If explicitly set to a ProjectCode on the line item, keep it
            # - Else if top-level project_code was provided (even as None), apply it
            # - Else if project_code was omitted on the line item, fall back to line -> order
            if not item.get('project_code'):
                if has_top_level_project_code:
                    item['project_code'] = top_level_project_code
                elif 'project_code' not in item:
                    item['project_code'] = line.project_code or order.project_code

            barcode = item.get('barcode', '')

            if barcode:
                if barcode in unique_barcodes:
                    raise ValidationError(_('Supplied barcode values must be unique'))
                else:
                    unique_barcodes.add(barcode)

            if serials := item.get('serials'):
                if line.part:
                    # Scope uniqueness the same way as the database check:
                    # per part tree, or globally (if so configured)
                    for serial in serials:
                        key = (
                            str(serial)
                            if serials_globally_unique
                            else (line.part.part.tree_id, str(serial))
                        )

                        if key in unique_serials:
                            raise ValidationError(
                                _('Supplied serial numbers must be unique')
                                + f': {serial}'
                            )

                        unique_serials.add(key)

        self.validate_plugins(items)

        return data

    def validate_plugins(self, items: list) -> None:
        """Run plugin validation against each line item being received.

        Errors are collected for every line item, and reported against the
        matching row of the 'items' field, so that the user can see which
        line item(s) were rejected (and why).
        """
        errors = [{} for _item in items]
        has_errors = False

        for idx, item in enumerate(items):
            try:
                item['line_item'].validate_receive(item)
            except DjangoValidationError as exc:
                has_errors = True

                if hasattr(exc, 'error_dict'):
                    for field, field_errors in exc.message_dict.items():
                        # Map model-level keys onto serializer field names
                        if field == 'serials':
                            field = 'serial_numbers'
                        elif field == NON_FIELD_ERRORS:
                            field = 'non_field_errors'

                        errors[idx].setdefault(field, []).extend(field_errors)
                else:
                    errors[idx].setdefault('non_field_errors', []).extend(exc.messages)

        if has_errors:
            raise ValidationError({'items': errors})

    def save(self) -> list[stock.models.StockItem]:
        """Perform the actual database transaction to receive purchase order items."""
        data = self.validated_data

        request = self.context.get('request')
        order = self.context['order']

        items = data['items']

        # Location can be provided, or default to the order destination
        location = data.get('location', order.destination)

        try:
            with (
                transaction.atomic(),
                batch_events(),
                write_batched(),
                batch_offload_tasks(),
            ):
                # Plugin validation has already been performed in validate()
                items = order.receive_line_items(
                    location,
                    items,
                    request.user if request else None,
                    validate_plugins=False,
                )
        except (ValidationError, DjangoValidationError) as exc:
            # Catch model errors and re-throw as DRF errors
            raise ValidationError(detail=serializers.as_serializer_error(exc))

        # Returns a list of the created items
        return items


@register_importer()
class SalesOrderSerializer(
    TotalPriceMixin,
    InvenTreeCustomStatusSerializerMixin,
    AbstractOrderSerializer,
    InvenTreeTaggitSerializer,
    InvenTreeModelSerializer,
):
    """Serializer for the SalesOrder model class."""

    class Meta:
        """Metaclass options."""

        model = order.models.SalesOrder
        fields = AbstractOrderSerializer.order_fields([
            'customer',
            'customer_detail',
            'customer_reference',
            'shipment_date',
            'total_price',
            'order_currency',
            'shipments_count',
            'completed_shipments_count',
            'allocated_lines',
            'updated_at',
            'tags',
        ])
        read_only_fields = ['status', 'issue_date', 'shipment_date', 'updated_at']
        extra_kwargs = {'order_currency': {'required': False}}

    def skip_create_fields(self):
        """Skip these fields when instantiating a new object."""
        fields = super().skip_create_fields()

        return [*fields, 'duplicate']

    duplicate = DuplicateOptionsSerializer(
        order.models.SalesOrder.objects.all(),
        copy_lines=True,
        copy_extra_lines=True,
        copy_parameters=True,
        copy_notes=True,
        copy_attachments=True,
    )

    @staticmethod
    def annotate_queryset(queryset):
        """Add extra information to the queryset.

        - Number of line items in the SalesOrder
        - Number of fully allocated line items
        - Number of completed line items in the SalesOrder
        - Overdue status of the SalesOrder
        """
        queryset = AbstractOrderSerializer.annotate_queryset(queryset)

        queryset = queryset.annotate(
            completed_lines=SubqueryCount('lines', filter=Q(quantity__lte=F('shipped')))
        )

        queryset = queryset.annotate(
            allocated_lines=SubqueryCount(
                'lines',
                filter=Q(part__virtual=True)
                | Q(shipped__gte=F('quantity'))
                | Q(
                    quantity__lte=Coalesce(
                        SubquerySum('allocations__quantity'), Decimal(0)
                    )
                ),
            )
        )

        queryset = queryset.annotate(
            overdue=Case(
                When(
                    order.models.SalesOrder.overdue_filter(),
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        # Annotate shipment details
        queryset = queryset.annotate(
            shipments_count=SubqueryCount('shipments'),
            completed_shipments_count=SubqueryCount(
                'shipments', filter=Q(shipment_date__isnull=False)
            ),
        )

        return queryset

    customer_detail = OptionalField(
        serializer_class=CompanyBriefSerializer,
        serializer_kwargs={
            'source': 'customer',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['customer'],
    )

    shipments_count = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Shipments')
    )

    completed_shipments_count = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Completed Shipments')
    )

    allocated_lines = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Allocated Lines')
    )

    tags = common.filters.enable_tags_filter()


class SalesOrderIssueSerializer(OrderAdjustSerializer):
    """Serializer for issuing a SalesOrder."""

    def save(self):
        """Save the serializer to 'issue' the order."""
        self.order.issue_order()


@register_importer()
class SalesOrderLineItemSerializer(
    DataImportExportSerializerMixin,
    AbstractLineItemSerializer,
    InvenTreeModelSerializer,
):
    """Serializer for a SalesOrderLineItem object."""

    class Meta:
        """Metaclass options."""

        model = order.models.SalesOrderLineItem
        fields = AbstractLineItemSerializer.line_fields([
            'allocated',
            'customer_detail',
            'discount',
            'overdue',
            'part',
            'part_detail',
            'sale_price',
            'sale_price_currency',
            'shipped',
            # Annotated fields for part stocking information
            'available_stock',
            'available_variant_stock',
            'building',
            'on_order',
            # Filterable detail fields
        ])

    @staticmethod
    def annotate_queryset(queryset):
        """Add some extra annotations to this queryset.

        - "overdue" status (boolean field)
        - "available_quantity"
        - "building"
        - "on_order"
        """
        queryset = queryset.annotate(
            overdue=Case(
                When(
                    Q(order__status__in=SalesOrderStatusGroups.OPEN)
                    & order.models.SalesOrderLineItem.get_overdue_filter(),
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        # Annotate each line with the available stock quantity
        # To do this, we need to look at the total stock and any allocations
        queryset = queryset.alias(
            total_stock=part_filters.annotate_total_stock(reference='part__'),
            allocated_to_sales_orders=part_filters.annotate_sales_order_allocations(
                reference='part__'
            ),
            allocated_to_build_orders=part_filters.annotate_build_order_allocations(
                reference='part__'
            ),
        )

        queryset = queryset.annotate(
            available_stock=Greatest(
                ExpressionWrapper(
                    F('total_stock')
                    - F('allocated_to_sales_orders')
                    - F('allocated_to_build_orders'),
                    output_field=models.DecimalField(),
                ),
                0,
                output_field=models.DecimalField(),
            )
        )

        # Filter for "variant" stock: Variant stock items must be salable and active
        variant_stock_query = part_filters.variant_stock_query(
            reference='part__'
        ).filter(part__salable=True, part__active=True)

        # Also add in available "variant" stock
        queryset = queryset.alias(
            variant_stock_total=part_filters.annotate_variant_quantity(
                variant_stock_query, reference='quantity'
            ),
            variant_bo_allocations=part_filters.annotate_variant_quantity(
                variant_stock_query, reference='sales_order_allocations__quantity'
            ),
            variant_so_allocations=part_filters.annotate_variant_quantity(
                variant_stock_query, reference='allocations__quantity'
            ),
        )

        queryset = queryset.annotate(
            available_variant_stock=Greatest(
                ExpressionWrapper(
                    F('variant_stock_total')
                    - F('variant_bo_allocations')
                    - F('variant_so_allocations'),
                    output_field=models.DecimalField(),
                ),
                0,
                output_field=models.DecimalField(),
            )
        )

        # Add information about the quantity of parts currently on order
        queryset = queryset.annotate(
            on_order=part_filters.annotate_on_order_quantity(reference='part__')
        )

        # Add information about the quantity of parts currently in production
        queryset = queryset.annotate(
            building=part_filters.annotate_in_production_quantity(reference='part__')
        )

        # Annotate total 'allocated' stock quantity
        queryset = queryset.annotate(
            allocated=Coalesce(
                SubquerySum('allocations__quantity'),
                Decimal(0),
                output_field=models.DecimalField(),
            )
        )

        return queryset

    order_detail = OptionalField(
        serializer_class=SalesOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=[
            'order__created_by',
            'order__responsible',
            'order__address',
            'order__project_code',
            'order__contact',
        ],
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'part',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['part__pricing_data'],
    )

    customer_detail = OptionalField(
        serializer_class=CompanyBriefSerializer,
        serializer_kwargs={
            'source': 'order.customer',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['order__customer'],
    )

    # Annotated fields
    overdue = serializers.BooleanField(read_only=True, allow_null=True)
    available_stock = serializers.FloatField(read_only=True)
    available_variant_stock = serializers.FloatField(read_only=True)
    on_order = serializers.FloatField(label=_('On Order'), read_only=True)
    building = serializers.FloatField(label=_('In Production'), read_only=True)

    quantity = InvenTreeDecimalField()

    allocated = serializers.FloatField(read_only=True)

    shipped = InvenTreeDecimalField(read_only=True)

    sale_price = InvenTreeMoneySerializer(allow_null=True)

    sale_price_currency = InvenTreeCurrencySerializer(
        help_text=_('Sale price currency')
    )


@register_importer()
class SalesOrderShipmentSerializer(
    DataImportExportSerializerMixin,
    FilterableSerializerMixin,
    InvenTreeTaggitSerializer,
    InvenTreeModelSerializer,
):
    """Serializer for the SalesOrderShipment class."""

    SKIP_CREATE_FIELDS = ['duplicate']

    class Meta:
        """Metaclass options."""

        model = order.models.SalesOrderShipment
        fields = [
            'pk',
            'order',
            'allocated_items',
            'shipment_date',
            'shipment_address',
            'contact',
            'delivery_date',
            'checked_by',
            'duplicate',
            'reference',
            'tracking_number',
            'invoice_number',
            'barcode_hash',
            'link',
            # Extra detail fields
            'parameters',
            'checked_by_detail',
            'contact_detail',
            'customer_detail',
            'order_detail',
            'shipment_address_detail',
            'tags',
        ]

        # Note: Barcodes are assigned via the dedicated barcode endpoints
        read_only_fields = ['barcode_hash']

    @staticmethod
    def annotate_queryset(queryset):
        """Annotate the queryset with extra information."""
        queryset = queryset.annotate(allocated_items=SubqueryCount('allocations'))

        return queryset

    allocated_items = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Allocated Items')
    )

    checked_by_detail = OptionalField(
        serializer_class=UserSerializer,
        serializer_kwargs={
            'source': 'checked_by',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['checked_by'],
    )

    order_detail = OptionalField(
        serializer_class=SalesOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=[
            'order',
            'order__customer',
            'order__created_by',
            'order__responsible',
            'order__project_code',
        ],
    )

    customer_detail = OptionalField(
        serializer_class=CompanyBriefSerializer,
        serializer_kwargs={
            'source': 'order.customer',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        prefetch_fields=['order__customer'],
    )

    shipment_address_detail = OptionalField(
        serializer_class=AddressBriefSerializer,
        serializer_kwargs={
            'source': 'shipment_address',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['shipment_address'],
    )

    contact_detail = OptionalField(
        serializer_class=ContactSerializer,
        serializer_kwargs={
            'source': 'contact',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['contact'],
    )

    parameters = common.filters.enable_parameters_filter()

    tags = common.filters.enable_tags_filter()

    duplicate = DuplicateOptionsSerializer(
        order.models.SalesOrderShipment.objects.all(),
        copy_parameters=True,
        copy_notes=True,
        copy_attachments=True,
    )

    @transaction.atomic
    def create(self, validated_data):
        """Create a new SalesOrderShipment instance, optionally copying data from an existing shipment."""
        duplicate = validated_data.pop('duplicate', None)

        instance = super().create(validated_data)

        if duplicate:
            apply_duplicate_copy_options(
                instance,
                duplicate,
                duplicate['original'],
                copy_notes=True,
                copy_parameters=True,
                copy_attachments=False,
            )

        return instance


class SalesOrderAllocationSerializer(
    StockAllocationUpdateMixin,
    DataExportSerializerMixin,
    FilterableSerializerMixin,
    InvenTreeModelSerializer,
):
    """Serializer for the SalesOrderAllocation model.

    This includes some fields from the related model objects.
    """

    class Meta:
        """Metaclass options."""

        model = order.models.SalesOrderAllocation
        fields = [
            'pk',
            'item',
            'quantity',
            'shipment',
            # Annotated read-only fields
            'line',
            'part',
            'order',
            'serial',
            'location',
            # Extra detail fields
            'item_detail',
            'part_detail',
            'order_detail',
            'customer_detail',
            'location_detail',
            'shipment_detail',
        ]
        read_only_fields = ['line']

    part = serializers.PrimaryKeyRelatedField(source='item.part', read_only=True)
    order = serializers.PrimaryKeyRelatedField(
        source='line.order', many=False, read_only=True
    )
    serial = serializers.CharField(source='get_serial', read_only=True, allow_null=True)
    quantity = serializers.FloatField(read_only=False)
    location = serializers.PrimaryKeyRelatedField(
        source='item.location', many=False, read_only=True
    )

    # Extra detail fields
    order_detail = OptionalField(
        serializer_class=SalesOrderSerializer,
        serializer_kwargs={
            'source': 'line.order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'item.part',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
    )

    item_detail = OptionalField(
        serializer_class=stock.serializers.StockItemSerializer,
        serializer_kwargs={
            'source': 'item',
            'many': False,
            'read_only': True,
            'allow_null': True,
            'part_detail': False,
            'location_detail': False,
            'supplier_part_detail': False,
            'project_code_detail': False,
        },
        default_include=True,
    )
    location_detail = OptionalField(
        serializer_class=stock.serializers.LocationBriefSerializer,
        serializer_kwargs={
            'source': 'item.location',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )

    customer_detail = OptionalField(
        serializer_class=CompanyBriefSerializer,
        serializer_kwargs={
            'source': 'line.order.customer',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )

    shipment_detail = OptionalField(
        serializer_class=SalesOrderShipmentSerializer,
        serializer_kwargs={
            'source': 'shipment',
            'order_detail': False,
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['shipment'],
    )


class SalesOrderShipmentCompleteSerializer(serializers.ModelSerializer):
    """Serializer for completing (shipping) a SalesOrderShipment."""

    class Meta:
        """Metaclass options."""

        model = order.models.SalesOrderShipment

        fields = [
            'shipment_date',
            'delivery_date',
            'tracking_number',
            'invoice_number',
            'link',
        ]

    def validate(self, data):
        """Custom validation for the serializer.

        - Ensure the shipment reference is provided
        """
        data = super().validate(data)

        shipment = self.context.get('shipment', None)

        if not shipment:
            raise ValidationError(_('No shipment details provided'))

        shipment.check_can_complete(raise_error=True)

        return data


class SalesOrderShipmentAllocationItemSerializer(serializers.Serializer):
    """A serializer for allocating a single stock-item against a SalesOrder shipment."""

    class Meta:
        """Metaclass options."""

        fields = ['line_item', 'stock_item', 'quantity']

    line_item = serializers.PrimaryKeyRelatedField(
        queryset=order.models.SalesOrderLineItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Stock Item'),
    )

    def validate_line_item(self, line_item):
        """Custom validation for the 'line_item' field.

        - Ensure the line_item is associated with the particular SalesOrder
        """
        order = self.context['order']

        # Ensure that the line item points to the correct order
        if line_item.order != order:
            raise ValidationError(_('Line item is not associated with this order'))

        return line_item

    stock_item = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Stock Item'),
    )

    quantity = serializers.DecimalField(
        max_digits=15, decimal_places=5, min_value=Decimal(0), required=True
    )

    def validate_quantity(self, quantity):
        """Custom validation for the 'quantity' field."""
        if quantity <= 0:
            raise ValidationError(_('Quantity must be positive'))

        return quantity

    def validate(self, data):
        """Custom validation for the serializer.

        - Ensure that the quantity is 1 for serialized stock
        - Quantity cannot exceed the available amount
        """
        data = super().validate(data)

        stock_item = data['stock_item']
        quantity = data['quantity']

        if get_global_setting('SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS') and (
            stock_item.hasRequiredTests() and not stock_item.passedAllRequiredTests()
        ):
            raise ValidationError({
                'stock_item': _('Stock item has not passed all required tests')
            })

        if stock_item.serialized and quantity != 1:
            raise ValidationError({
                'quantity': _('Quantity must be 1 for serialized stock item')
            })

        # Expired stock may only be allocated if permitted
        stock_item.check_expired_allowed('STOCK_ALLOW_EXPIRED_SALE', field='stock_item')

        q = normalize(stock_item.unallocated_quantity())

        if quantity > q:
            raise ValidationError({'quantity': _(f'Available quantity ({q}) exceeded')})

        return data


class SalesOrderCompleteSerializer(OrderAdjustSerializer):
    """DRF serializer for manually marking a sales order as complete."""

    class Meta:
        """Serializer metaclass options."""

        fields = ['accept_incomplete']

    accept_incomplete = serializers.BooleanField(
        label=_('Accept Incomplete'),
        help_text=_('Allow order to be closed with incomplete line items'),
        required=False,
        default=False,
    )

    def validate_accept_incomplete(self, value):
        """Check if the 'accept_incomplete' field is required."""
        order = self.context['order']

        if not value and not order.is_completed():
            raise ValidationError(_('Order has incomplete line items'))

        return value

    def get_context_data(self):
        """Custom context data for this serializer."""
        order = self.context['order']

        return {
            'is_complete': order.is_completed(),
            'pending_shipments': order.pending_shipment_count,
        }

    def validate(self, data):
        """Custom validation for the serializer."""
        data = super().validate(data)
        self.order.can_complete(
            raise_error=True,
            allow_incomplete_lines=str2bool(data.get('accept_incomplete', False)),
        )

        return data

    def save(self):
        """Save the serializer to complete the SalesOrder."""
        request = self.context.get('request')
        data = self.validated_data

        user = request.user if request else None

        self.order.ship_order(
            user, allow_incomplete_lines=str2bool(data.get('accept_incomplete', False))
        )


class SalesOrderHoldSerializer(OrderAdjustSerializer):
    """Serializer for placing a SalesOrder on hold."""

    def save(self):
        """Save the serializer to place the SalesOrder on hold."""
        self.order.hold_order()


class SalesOrderCancelSerializer(OrderAdjustSerializer):
    """Serializer for marking a SalesOrder as cancelled."""

    def get_context_data(self):
        """Add extra context data to the serializer."""
        order = self.context['order']

        return {'can_cancel': order.can_cancel}

    def save(self):
        """Save the serializer to cancel the order."""
        self.order.cancel_order()


class SalesOrderSerialAllocationSerializer(serializers.Serializer):
    """DRF serializer for allocation of serial numbers against a sales order / shipment."""

    class Meta:
        """Metaclass options."""

        fields = ['line_item', 'quantity', 'serial_numbers', 'shipment']

    line_item = serializers.PrimaryKeyRelatedField(
        queryset=order.models.SalesOrderLineItem.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Line Item'),
    )

    def validate_line_item(self, line_item):
        """Ensure that the line_item is valid."""
        order = self.context['order']

        # Ensure that the line item points to the correct order
        if line_item.order != order:
            raise ValidationError(_('Line item is not associated with this order'))

        return line_item

    quantity = serializers.IntegerField(
        min_value=1, required=True, allow_null=False, label=_('Quantity')
    )

    serial_numbers = serializers.CharField(
        label=_('Serial Numbers'),
        help_text=_('Enter serial numbers to allocate'),
        required=True,
        allow_blank=False,
    )

    shipment = serializers.PrimaryKeyRelatedField(
        queryset=order.models.SalesOrderShipment.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Shipment'),
    )

    def validate_shipment(self, shipment):
        """Validate the shipment.

        - Must point to the same order
        - Must not be shipped
        """
        order = self.context['order']

        if shipment and shipment.shipment_date is not None:
            raise ValidationError(_('Shipment has already been shipped'))

        if shipment and shipment.order != order:
            raise ValidationError(_('Shipment is not associated with this order'))

        return shipment

    def save(self):
        """Allocate stock items against the sales order, by serial number."""
        data = self.validated_data

        sales_order = self.context['order']
        line_item = data['line_item']
        quantity = data['quantity']
        serial_numbers = data['serial_numbers']
        shipment = data.get('shipment', None)

        try:
            return sales_order.allocate_serial_numbers(
                line_item, quantity, serial_numbers, shipment=shipment
            )
        except (ValidationError, DjangoValidationError) as exc:
            # Catch model errors and re-throw as DRF errors
            raise ValidationError(detail=serializers.as_serializer_error(exc))


class SalesOrderShipmentAllocationSerializer(serializers.Serializer):
    """DRF serializer for allocation of stock items against a sales order / shipment."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'shipment']

    items = SalesOrderShipmentAllocationItemSerializer(many=True)

    shipment = serializers.PrimaryKeyRelatedField(
        queryset=order.models.SalesOrderShipment.objects.all(),
        many=False,
        required=False,
        allow_null=True,
        label=_('Shipment'),
    )

    def validate_shipment(self, shipment):
        """Run validation against the provided shipment instance."""
        order = self.context['order']

        if shipment and shipment.shipment_date is not None:
            raise ValidationError(_('Shipment has already been shipped'))

        if shipment and shipment.order != order:
            raise ValidationError(_('Shipment is not associated with this order'))

        return shipment

    def validate(self, data):
        """Serializer validation."""
        data = super().validate(data)

        # Extract SalesOrder from serializer context
        # order = self.context['order']

        items = data.get('items', [])

        if len(items) == 0:
            raise ValidationError(_('Allocation items must be provided'))

        return data

    def save(self):
        """Perform the allocation of items against this order."""
        data = self.validated_data

        items = data['items']
        shipment = data.get('shipment')

        with transaction.atomic():
            for entry in items:
                stock_item = entry.get('stock_item')

                # Lock the StockItem row, so that concurrent allocation requests are
                # serialized against each other, and full_clean() below re-validates
                # against the now-current (and now-locked) allocation counts
                if not stock_item.lock_quantity():
                    raise ValidationError({
                        'stock_item': _('Stock item no longer exists')
                    })

                # Create a new SalesOrderAllocation
                allocation = order.models.SalesOrderAllocation(
                    line=entry.get('line_item'),
                    item=stock_item,
                    quantity=entry.get('quantity'),
                    shipment=shipment,
                )

                allocation.full_clean()
                allocation.save()


class SalesOrderAutoAllocationSerializer(serializers.Serializer):
    """DRF serializer for auto-allocating stock items against a SalesOrder."""

    class Meta:
        """Serializer metaclass."""

        fields = [
            'location',
            'exclude_location',
            'shipment',
            'interchangeable',
            'stock_sort_by',
            'serialized_stock',
            'line_items',
        ]

    location = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockLocation.objects.all(),
        many=False,
        allow_null=True,
        required=False,
        label=_('Source Location'),
        help_text=_(
            'Stock location where items are sourced (leave blank to use any location)'
        ),
    )

    exclude_location = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockLocation.objects.all(),
        many=False,
        allow_null=True,
        required=False,
        label=_('Exclude Location'),
        help_text=_('Exclude stock items from this location'),
    )

    shipment = serializers.PrimaryKeyRelatedField(
        queryset=order.models.SalesOrderShipment.objects.all(),
        many=False,
        allow_null=True,
        required=False,
        label=_('Shipment'),
        help_text=_('Assign allocations to this shipment'),
    )

    interchangeable = serializers.BooleanField(
        default=True,
        label=_('Interchangeable Stock'),
        help_text=_(
            'Allow stock to be taken from multiple locations to fulfil a single line item'
        ),
    )

    stock_sort_by = serializers.ChoiceField(
        default=stock.models.STOCK_SORT_DEFAULT,
        choices=stock.models.STOCK_SORT_CHOICES,
        label=_('Stock Priority'),
        help_text=_('Preferred order in which matching stock items are consumed'),
    )

    serialized_stock = serializers.ChoiceField(
        default=order.models.SERIALIZED_STOCK_DEFAULT,
        choices=order.models.SERIALIZED_STOCK_CHOICES,
        label=_('Serialized Stock'),
        help_text=_(
            'Control whether serialized stock items are included in auto-allocation'
        ),
    )

    line_items = serializers.PrimaryKeyRelatedField(
        queryset=order.models.SalesOrderLineItem.objects.all(),
        many=True,
        required=False,
        default=list,
        label=_('Line Items'),
        help_text=_(
            'Limit allocation to these line items (leave blank to allocate all lines)'
        ),
    )

    def validate_shipment(self, shipment):
        """Validate that the shipment belongs to this order and is not yet shipped."""
        order_obj = self.context.get('order')

        if shipment is None:
            return shipment

        if shipment.shipment_date is not None:
            raise ValidationError(_('Shipment has already been shipped'))

        if order_obj and shipment.order != order_obj:
            raise ValidationError(_('Shipment is not associated with this order'))

        return shipment

    def validate_line_items(self, line_items):
        """Validate that all provided line items belong to this order."""
        order_obj = self.context.get('order')

        if order_obj and line_items:
            for line in line_items:
                if line.order != order_obj:
                    raise ValidationError(_('Line item does not belong to this order'))

        return line_items


@register_importer()
class SalesOrderExtraLineSerializer(
    AbstractExtraLineSerializer, InvenTreeModelSerializer
):
    """Serializer for a SalesOrderExtraLine object."""

    class Meta(AbstractExtraLineMeta):
        """Metaclass options."""

        model = order.models.SalesOrderExtraLine
        fields = AbstractExtraLineSerializer.extra_line_fields([])

    order_detail = OptionalField(
        serializer_class=SalesOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )


@register_importer()
class ReturnOrderSerializer(
    InvenTreeCustomStatusSerializerMixin,
    AbstractOrderSerializer,
    TotalPriceMixin,
    InvenTreeModelSerializer,
):
    """Serializer for the ReturnOrder model class."""

    class Meta:
        """Metaclass options."""

        model = order.models.ReturnOrder
        fields = AbstractOrderSerializer.order_fields([
            'complete_date',
            'customer',
            'customer_detail',
            'customer_reference',
            'order_currency',
            'total_price',
            'updated_at',
        ])
        read_only_fields = ['issue_date', 'complete_date', 'updated_at']

    def skip_create_fields(self):
        """Skip these fields when instantiating a new object."""
        fields = super().skip_create_fields()

        return [*fields, 'duplicate']

    # Note: line items cannot be duplicated from a ReturnOrder,
    # as they are linked to specific stock items
    duplicate = DuplicateOptionsSerializer(
        order.models.ReturnOrder.objects.all(),
        copy_extra_lines=True,
        copy_parameters=True,
        copy_notes=True,
        copy_attachments=True,
    )

    @staticmethod
    def annotate_queryset(queryset):
        """Custom annotation for the serializer queryset."""
        queryset = AbstractOrderSerializer.annotate_queryset(queryset)

        queryset = queryset.annotate(
            completed_lines=SubqueryCount(
                'lines', filter=~Q(outcome=ReturnOrderLineStatus.PENDING.value)
            )
        )

        queryset = queryset.annotate(
            overdue=Case(
                When(
                    order.models.ReturnOrder.overdue_filter(),
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        return queryset

    customer_detail = OptionalField(
        serializer_class=CompanyBriefSerializer,
        serializer_kwargs={
            'source': 'customer',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['customer'],
    )


class ReturnOrderHoldSerializer(OrderAdjustSerializer):
    """Serializers for holding a ReturnOrder."""

    def save(self):
        """Save the serializer to 'hold' the order."""
        self.order.hold_order()


class ReturnOrderIssueSerializer(OrderAdjustSerializer):
    """Serializer for issuing a ReturnOrder."""

    def save(self):
        """Save the serializer to 'issue' the order."""
        self.order.issue_order()


class ReturnOrderCancelSerializer(OrderAdjustSerializer):
    """Serializer for cancelling a ReturnOrder."""

    def save(self):
        """Save the serializer to 'cancel' the order."""
        self.order.cancel_order()


class ReturnOrderCompleteSerializer(OrderAdjustSerializer):
    """Serializer for completing a ReturnOrder."""

    def save(self):
        """Save the serializer to 'complete' the order."""
        self.order.complete_order()


class ReturnOrderLineItemReceiveSerializer(serializers.Serializer):
    """Serializer for receiving a single line item against a ReturnOrder."""

    class Meta:
        """Metaclass options."""

        fields = ['item', 'status']

    item = serializers.PrimaryKeyRelatedField(
        queryset=order.models.ReturnOrderLineItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Return order line item'),
    )

    status = stock.serializers.StockStatusCustomSerializer(
        default=None, required=False, allow_blank=True
    )

    def validate_item(self, item):
        """Validation for a single line item."""
        if item.order != self.context['order']:
            raise ValidationError(_('Line item does not match return order'))

        if item.received:
            raise ValidationError(_('Line item has already been received'))

        if item.item.customer_id != item.order.customer_id:
            raise ValidationError(
                _('Stock item is not assigned to the return order customer')
            )

        return item


class ReturnOrderReceiveSerializer(serializers.Serializer):
    """Serializer for receiving items against a ReturnOrder."""

    class Meta:
        """Metaclass options."""

        fields = ['items', 'location', 'note']

    items = ReturnOrderLineItemReceiveSerializer(many=True)

    location = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockLocation.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Location'),
        help_text=_('Select destination location for received items'),
    )

    note = serializers.CharField(
        max_length=stock.models.StockItem.TRACKING_NOTES_MAX_LENGTH,
        label=_('Note'),
        help_text=_('Additional note for incoming stock items'),
        required=False,
        default='',
        allow_blank=True,
    )

    def validate(self, data):
        """Perform data validation for this serializer."""
        order = self.context['order']
        if order.status != ReturnOrderStatus.IN_PROGRESS:
            raise ValidationError(
                _('Items can only be received against orders which are in progress')
            )

        data = super().validate(data)

        items = data.get('items', [])

        if len(items) == 0:
            raise ValidationError(_('Line items must be provided'))

        return data

    @transaction.atomic
    def save(self):
        """Saving this serializer marks the returned items as received."""
        order = self.context['order']
        request = self.context.get('request')

        data = self.validated_data
        items = data['items']
        location = data['location']

        with transaction.atomic():
            for item in items:
                line_item = item['item']

                order.receive_line_item(
                    line_item,
                    location,
                    request.user if request else None,
                    note=data.get('note', ''),
                    status=item.get('status', None),
                )


@register_importer()
class ReturnOrderLineItemSerializer(
    DataImportExportSerializerMixin,
    AbstractLineItemSerializer,
    InvenTreeModelSerializer,
):
    """Serializer for a ReturnOrderLineItem object."""

    class Meta:
        """Metaclass options."""

        model = order.models.ReturnOrderLineItem
        fields = AbstractLineItemSerializer.line_fields([
            'item',
            'received_date',
            'outcome',
            'discount',
            'price',
            'price_currency',
            # Filterable detail fields
            'item_detail',
            'part_detail',
        ])

        # Note: Line items are marked as received via the 'receive' endpoint
        read_only_fields = ['received_date']

    order_detail = OptionalField(
        serializer_class=ReturnOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=[
            'order__created_by',
            'order__responsible',
            'order__address',
            'order__project_code',
            'order__contact',
        ],
    )

    quantity = serializers.FloatField(
        label=_('Quantity'), help_text=_('Quantity to return')
    )

    item_detail = OptionalField(
        serializer_class=stock.serializers.StockItemSerializer,
        serializer_kwargs={
            'source': 'item',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['item__supplier_part', 'item__project_code'],
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'item.part',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )

    price = InvenTreeMoneySerializer(allow_null=True)
    price_currency = InvenTreeCurrencySerializer(help_text=_('Line price currency'))


@register_importer()
class ReturnOrderExtraLineSerializer(
    AbstractExtraLineSerializer, InvenTreeModelSerializer
):
    """Serializer for a ReturnOrderExtraLine object."""

    class Meta(AbstractExtraLineMeta):
        """Metaclass options."""

        model = order.models.ReturnOrderExtraLine
        fields = AbstractExtraLineSerializer.extra_line_fields([])

    order_detail = OptionalField(
        serializer_class=ReturnOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )


@register_importer()
class TransferOrderSerializer(
    InvenTreeCustomStatusSerializerMixin,
    AbstractOrderSerializer,
    InvenTreeModelSerializer,
):
    """Serializer for a TransferOrder object."""

    class Meta:
        """Metaclass options."""

        model = order.models.TransferOrder
        fields = AbstractOrderSerializer.order_fields([
            'take_from',
            'take_from_detail',
            'destination',
            'destination_detail',
            'consume',
            'complete_date',
        ])
        read_only_fields = ['issue_date', 'complete_date']
        extra_kwargs = {}

    def skip_create_fields(self):
        """Skip these fields when instantiating a new object."""
        fields = super().skip_create_fields()

        return [*fields, 'duplicate']

    # Note: TransferOrder does not have "extra" line items
    duplicate = DuplicateOptionsSerializer(
        order.models.TransferOrder.objects.all(),
        copy_lines=True,
        copy_parameters=True,
        copy_notes=True,
        copy_attachments=True,
    )

    @staticmethod
    def annotate_queryset(queryset):
        """Add extra information to the queryset.

        - Number of line items in the TransferOrder
        - Number of completed line items in the TransferOrder
        - Overdue status of the TransferOrder
        """
        queryset = AbstractOrderSerializer.annotate_queryset(queryset)

        queryset = queryset.annotate(
            completed_lines=SubqueryCount(
                'lines', filter=Q(quantity__lte=F('transferred'))
            )
        )

        queryset = queryset.annotate(
            overdue=Case(
                When(
                    order.models.TransferOrder.overdue_filter(),
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        return queryset

    take_from_detail = OptionalField(
        serializer_class=stock.serializers.LocationSerializer,
        serializer_kwargs={
            'source': 'take_from',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['take_from', 'take_from__location_type'],
    )

    destination_detail = OptionalField(
        serializer_class=stock.serializers.LocationSerializer,
        serializer_kwargs={
            'source': 'destination',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['destination', 'destination__location_type'],
    )


class TransferOrderHoldSerializer(OrderAdjustSerializer):
    """Serializer for placing a TransferOrder on hold."""

    def save(self):
        """Save the serializer to 'hold' the order."""
        self.order.hold_order()


class TransferOrderIssueSerializer(OrderAdjustSerializer):
    """Serializer for issuing a transfer order."""

    def save(self):
        """Save the serializer to 'issue' the order."""
        self.order.issue_order()


class TransferOrderCancelSerializer(OrderAdjustSerializer):
    """Serializer for cancelling a TransferOrder."""

    def save(self):
        """Save the serializer to 'cancel' the order."""
        if not self.order.can_cancel:
            raise ValidationError(_('Order cannot be cancelled'))

        self.order.cancel_order()


class TransferOrderCompleteSerializer(OrderAdjustSerializer):
    """Serializer for completing a transfer order."""

    class Meta:
        """Metaclass options."""

        fields = ['accept_incomplete_allocation']

    accept_incomplete_allocation = serializers.BooleanField(
        label=_('Accept Incomplete Allocation'),
        help_text=_('Allow order to complete with incomplete allocations'),
        required=False,
        default=False,
    )

    def validate_accept_incomplete_allocation(self, value):
        """Check if the 'accept_incomplete_allocation' field is required."""
        order = self.context['order']

        if not value and not order.is_fully_allocated():
            raise ValidationError(_('Order has incomplete allocations'))

        return value

    def get_context_data(self):
        """Custom context information for this serializer."""
        order = self.context['order']

        return {'is_complete': order.is_completed()}

    def validate(self, data):
        """Custom validation for the serializer."""
        data = super().validate(data)
        self.order.can_complete(
            raise_error=True,
            allow_incomplete_lines=str2bool(
                data.get('accept_incomplete_allocation', False)
            ),
        )
        return data

    def save(self):
        """Save the serializer to 'complete' the order."""
        request = self.context.get('request')
        data = self.validated_data
        user = request.user if request else None

        self.order.complete_order(
            user=user,
            allow_incomplete_lines=data.get('accept_incomplete_allocation', False),
        )


@register_importer()
class TransferOrderLineItemSerializer(
    DataImportExportSerializerMixin,
    AbstractLineItemSerializer,
    InvenTreeModelSerializer,
):
    """Serializer for a TransferOrderLineItem object."""

    class Meta:
        """Metaclass options."""

        model = order.models.TransferOrderLineItem
        fields = AbstractLineItemSerializer.line_fields([
            'allocated',
            'overdue',
            'part',
            'part_detail',
            'transferred',
            # Annotated fields for part stocking information
            'available_stock',
            'available_variant_stock',
            'building',
            'on_order',
            # Filterable detail fields
        ])

    @staticmethod
    def annotate_queryset(queryset):
        """Add some extra annotations to this queryset.

        - "overdue" status (boolean field)
        - "available_quantity"
        - "building"
        - "on_order"
        """
        queryset = queryset.annotate(
            overdue=Case(
                When(
                    Q(order__status__in=TransferOrderStatusGroups.OPEN)
                    & order.models.TransferOrderLineItem.OVERDUE_FILTER,
                    then=Value(True, output_field=BooleanField()),
                ),
                default=Value(False, output_field=BooleanField()),
            )
        )

        # Annotate each line with the available stock quantity
        # To do this, we need to look at the total stock and any allocations
        queryset = queryset.alias(
            total_stock=part_filters.annotate_total_stock(reference='part__'),
            allocated_to_sales_orders=part_filters.annotate_sales_order_allocations(
                reference='part__'
            ),
            allocated_to_build_orders=part_filters.annotate_build_order_allocations(
                reference='part__'
            ),
        )

        queryset = queryset.annotate(
            available_stock=Greatest(
                ExpressionWrapper(
                    F('total_stock')
                    - F('allocated_to_sales_orders')
                    - F('allocated_to_build_orders'),
                    output_field=models.DecimalField(),
                ),
                0,
                output_field=models.DecimalField(),
            )
        )

        # Add information about the quantity of parts currently on order
        queryset = queryset.annotate(
            on_order=part_filters.annotate_on_order_quantity(reference='part__')
        )

        # Add information about the quantity of parts currently in production
        queryset = queryset.annotate(
            building=part_filters.annotate_in_production_quantity(reference='part__')
        )

        # Annotate total 'allocated' stock quantity
        queryset = queryset.annotate(
            allocated=Coalesce(
                SubquerySum('allocations__quantity'),
                Decimal(0),
                output_field=models.DecimalField(),
            )
        )

        return queryset

    order_detail = OptionalField(
        serializer_class=TransferOrderSerializer,
        serializer_kwargs={
            'source': 'order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=[
            'order__created_by',
            'order__responsible',
            'order__project_code',
        ],
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'part',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['part__pricing_data'],
    )

    # Annotated fields
    overdue = serializers.BooleanField(read_only=True, allow_null=True)
    available_stock = serializers.FloatField(read_only=True)
    available_variant_stock = serializers.FloatField(read_only=True)
    on_order = serializers.FloatField(label=_('On Order'), read_only=True)
    building = serializers.FloatField(label=_('In Production'), read_only=True)

    quantity = InvenTreeDecimalField()

    allocated = serializers.FloatField(read_only=True)

    transferred = InvenTreeDecimalField(read_only=True)


class TransferOrderAllocationItemSerializer(serializers.Serializer):
    """A serializer for allocating a single stock-item against a TransferOrder line item."""

    class Meta:
        """Metaclass options."""

        fields = ['line_item', 'stock_item', 'quantity']

    line_item = serializers.PrimaryKeyRelatedField(
        queryset=order.models.TransferOrderLineItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Stock Item'),
    )

    def validate_line_item(self, line_item):
        """Custom validation for the 'line_item' field.

        - Ensure the line_item is associated with the particular TransferOrder
        """
        order = self.context['order']

        # Ensure that the line item points to the correct order
        if line_item.order != order:
            raise ValidationError(_('Line item is not associated with this order'))

        return line_item

    stock_item = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockItem.objects.all(),
        many=False,
        allow_null=False,
        required=True,
        label=_('Stock Item'),
    )

    quantity = serializers.DecimalField(
        max_digits=15, decimal_places=5, min_value=Decimal(0), required=True
    )

    def validate_quantity(self, quantity):
        """Custom validation for the 'quantity' field."""
        if quantity <= 0:
            raise ValidationError(_('Quantity must be positive'))

        return quantity

    def validate(self, data):
        """Custom validation for the serializer.

        - Ensure that the quantity is 1 for serialized stock
        - Quantity cannot exceed the available amount
        """
        data = super().validate(data)

        stock_item = data['stock_item']
        quantity = data['quantity']

        if stock_item.serialized and quantity != 1:
            raise ValidationError({
                'quantity': _('Quantity must be 1 for serialized stock item')
            })

        q = normalize(stock_item.unallocated_quantity())

        if quantity > q:
            raise ValidationError({'quantity': _(f'Available quantity ({q}) exceeded')})

        return data


class TransferOrderLineItemAllocationSerializer(serializers.Serializer):
    """DRF serializer for allocation of stock items against a transfer order line item."""

    class Meta:
        """Metaclass options."""

        fields = ['items']

    items = TransferOrderAllocationItemSerializer(many=True)

    def validate(self, data):
        """Serializer validation."""
        data = super().validate(data)

        # Extract TransferOrder from serializer context
        # order = self.context['order']

        items = data.get('items', [])

        if len(items) == 0:
            raise ValidationError(_('Allocation items must be provided'))

        return data

    def save(self):
        """Perform the allocation of items against this order."""
        data = self.validated_data

        items = data['items']

        with transaction.atomic():
            for entry in items:
                stock_item = entry.get('stock_item')

                # Lock the StockItem row, so that concurrent allocation requests are
                # serialized against each other, and full_clean() below re-validates
                # against the now-current (and now-locked) allocation counts
                if not stock_item.lock_quantity():
                    raise ValidationError({
                        'stock_item': _('Stock item no longer exists')
                    })

                # Create a new TransferOrderAllocation
                allocation = order.models.TransferOrderAllocation(
                    line=entry.get('line_item'),
                    item=stock_item,
                    quantity=entry.get('quantity'),
                )

                allocation.full_clean()
                allocation.save()


class TransferOrderAllocationSerializer(
    StockAllocationUpdateMixin, FilterableSerializerMixin, InvenTreeModelSerializer
):
    """Serializer for the TransferOrderAllocation model.

    This includes some fields from the related model objects.
    """

    class Meta:
        """Metaclass options."""

        model = order.models.TransferOrderAllocation
        fields = [
            'pk',
            'item',
            'quantity',
            # Annotated read-only fields
            'line',
            'part',
            'order',
            'serial',
            'location',
            # Extra detail fields
            'item_detail',
            'part_detail',
            'order_detail',
            'location_detail',
        ]
        read_only_fields = ['line']

    part = serializers.PrimaryKeyRelatedField(source='item.part', read_only=True)
    order = serializers.PrimaryKeyRelatedField(
        source='line.order', many=False, read_only=True
    )
    serial = serializers.CharField(source='get_serial', read_only=True, allow_null=True)
    quantity = serializers.FloatField(read_only=False)
    location = serializers.PrimaryKeyRelatedField(
        source='item.location', many=False, read_only=True
    )

    # Extra detail fields
    order_detail = OptionalField(
        serializer_class=TransferOrderSerializer,
        serializer_kwargs={
            'source': 'line.order',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'item.part',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )

    item_detail = OptionalField(
        serializer_class=stock.serializers.StockItemSerializer,
        serializer_kwargs={
            'source': 'item',
            'many': False,
            'read_only': True,
            'allow_null': True,
            'part_detail': False,
            'location_detail': False,
            'supplier_part_detail': False,
            'project_code_detail': False,
        },
    )

    location_detail = OptionalField(
        serializer_class=stock.serializers.LocationBriefSerializer,
        serializer_kwargs={
            'source': 'item.location',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )


class TransferOrderSerialAllocationSerializer(serializers.Serializer):
    """DRF serializer for allocation of serial numbers against a transfer order."""

    class Meta:
        """Metaclass options."""

        fields = ['line_item', 'quantity', 'serial_numbers']

    line_item = serializers.PrimaryKeyRelatedField(
        queryset=order.models.TransferOrderLineItem.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Line Item'),
    )

    def validate_line_item(self, line_item):
        """Ensure that the line_item is valid."""
        order = self.context['order']

        # Ensure that the line item points to the correct order
        if line_item.order != order:
            raise ValidationError(_('Line item is not associated with this order'))

        return line_item

    quantity = serializers.IntegerField(
        min_value=1, required=True, allow_null=False, label=_('Quantity')
    )

    serial_numbers = serializers.CharField(
        label=_('Serial Numbers'),
        help_text=_('Enter serial numbers to allocate'),
        required=True,
        allow_blank=False,
    )

    def validate(self, data):
        """Validation for the serializer.

        - Ensure the serial_numbers and quantity fields match

        Note: Resolving serial numbers to StockItem objects (and checking their
        availability) is deferred to save(), where it can be done under a
        database lock - see save() for details.
        """
        data = super().validate(data)

        line_item = data['line_item']
        quantity = data['quantity']
        serial_numbers = data['serial_numbers']

        part = line_item.part

        try:
            data['serials'] = extract_serial_numbers(
                serial_numbers, quantity, part.get_latest_serial_number(), part=part
            )
        except DjangoValidationError as e:
            raise ValidationError({'serial_numbers': e.messages})

        return data

    @transaction.atomic
    def save(self):
        """Allocate stock items against the transfer order.

        Stock items are resolved from the requested serial numbers, and locked
        (select_for_update, via StockItem.lock_quantity()) before their
        availability is checked - this serializes concurrent allocation requests
        against each other, so two requests cannot both allocate the same
        serialized StockItem.
        """
        data = self.validated_data

        line_item = data['line_item']
        serials = data['serials']
        part = line_item.part

        serials_not_exist = set()
        serials_unavailable = set()
        allocations = []

        for serial in serials:
            serial = str(serial).strip()

            items = stock.models.StockItem.objects.select_related(
                'part', 'location', 'purchase_order__supplier'
            ).filter(part=part, serial=serial, quantity=1)

            if not items.exists():
                serials_not_exist.add(str(serial))
                continue

            stock_item = items[0]

            if not stock_item.in_stock:
                serials_unavailable.add(str(serial))
                continue

            if not stock_item.lock_quantity():
                serials_unavailable.add(str(serial))
                continue

            if stock_item.unallocated_quantity() < 1:
                serials_unavailable.add(str(serial))
                continue

            # At this point, the serial number is valid, and can be added to the list
            allocations.append(
                order.models.TransferOrderAllocation(
                    line=line_item, item=stock_item, quantity=1
                )
            )

        if len(serials_not_exist) > 0:
            error_msg = _('No match found for the following serial numbers')
            error_msg += ': '
            error_msg += ','.join(sorted(serials_not_exist))

            raise ValidationError({'serial_numbers': error_msg})

        if len(serials_unavailable) > 0:
            error_msg = _('The following serial numbers are unavailable')
            error_msg += ': '
            error_msg += ','.join(sorted(serials_unavailable))

            raise ValidationError({'serial_numbers': error_msg})

        order.models.TransferOrderAllocation.objects.bulk_create(allocations)
        record_allocations_created(allocations)
