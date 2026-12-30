"""DRF data serializers for Part app."""

import os
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import ExpressionWrapper, F, Q
from django.db.models.functions import Greatest
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

import structlog
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from sql_util.utils import SubqueryCount

import common.filters
import common.serializers
import company.models
import InvenTree.conversion
import InvenTree.helpers
import InvenTree.serializers
import part.filters as part_filters
import part.helpers as part_helpers
import stock.models
import users.models
import users.permissions
from common.settings import get_global_setting
from data_exporter.mixins import DataExportSerializerMixin
from importer.registry import register_importer
from InvenTree.mixins import DataImportExportSerializerMixin
from InvenTree.ready import isGeneratingSchema
from InvenTree.serializers import OptionalField, TreePathSerializer
from pricing.models import PartPricing
from pricing.serializers import PartSalePriceSerializer
from users.serializers import UserSerializer

from .models import (
    BomItem,
    BomItemSubstitute,
    BomSnapshot,
    Part,
    PartCategory,
    PartCategoryParameterTemplate,
    PartRelated,
    PartStar,
    PartStocktake,
    PartTestTemplate,
)

logger = structlog.get_logger('inventree')


class CategoryDeleteSerializer(serializers.Serializer):
    """Serializer for deleting a PartCategory instance."""

    class Meta:
        """Metaclass options."""

        fields = ['delete_child_categories', 'delete_parts']

    delete_child_categories = serializers.BooleanField(
        label=_('Delete Subcategories'),
        help_text=_('Delete all sub-categories contained within this category'),
        required=True,
    )

    delete_parts = serializers.BooleanField(
        label=_('Delete Parts'),
        help_text=_('Delete all parts contained within this category'),
        required=True,
    )


@register_importer()
class CategorySerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for PartCategory."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = PartCategory
        fields = [
            'pk',
            'name',
            'description',
            'default_location',
            'default_keywords',
            'level',
            'parent',
            'part_count',
            'subcategories',
            'pathstring',
            'path',
            'starred',
            'structural',
            'icon',
            'parent_default_location',
            # Optional fields
            'parameters',
        ]
        read_only_fields = ['level', 'pathstring']

    @staticmethod
    def annotate_queryset(queryset):
        """Annotate extra information to the queryset."""
        # Annotate the number of 'parts' which exist in each category (including subcategories!)
        queryset = queryset.annotate(
            part_count=part_filters.annotate_category_parts(),
            subcategories=part_filters.annotate_sub_categories(),
        )

        queryset = queryset.annotate(
            parent_default_location=part_filters.annotate_default_location('parent__')
        )

        return queryset

    parent = serializers.PrimaryKeyRelatedField(
        queryset=PartCategory.objects.all(),
        required=False,
        allow_null=True,
        label=_('Parent Category'),
        help_text=_('Parent part category'),
    )

    part_count = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Parts')
    )

    subcategories = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Subcategories')
    )

    level = serializers.IntegerField(read_only=True)

    starred = serializers.SerializerMethodField()

    def get_starred(self, category) -> bool:
        """Return True if the category is directly "starred" by the current user."""
        if not self.request or not self.request.user:
            return False

        # Cache the "starred_categories" list for the current user
        if not hasattr(self, 'starred_categories'):
            self.starred_categories = [
                star.category.pk for star in self.request.user.starred_categories.all()
            ]

        return category.pk in self.starred_categories

    path = OptionalField(
        serializer_class=TreePathSerializer,
        serializer_kwargs={
            'source': 'get_path',
            'many': True,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        filter_name='path_detail',
    )

    icon = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text=_('Icon (optional)'),
        max_length=100,
    )

    parent_default_location = serializers.IntegerField(read_only=True, allow_null=True)

    parameters = common.filters.enable_parameters_filter()


class CategoryTreeSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for PartCategory tree."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = PartCategory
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
            'subcategories',
        ]

        read_only_fields = ['pathstring']

    subcategories = serializers.IntegerField(label=_('Subcategories'), read_only=True)

    icon = serializers.CharField(
        required=False, allow_blank=True, help_text=_('Icon (optional)'), max_length=100
    )

    @staticmethod
    def annotate_queryset(queryset):
        """Annotate the queryset with the number of subcategories."""
        return queryset.annotate(subcategories=part_filters.annotate_sub_categories())


@register_importer()
class PartTestTemplateSerializer(
    DataImportExportSerializerMixin, InvenTree.serializers.InvenTreeModelSerializer
):
    """Serializer for the PartTestTemplate class."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = PartTestTemplate

        fields = [
            'pk',
            'key',
            'part',
            'test_name',
            'description',
            'enabled',
            'required',
            'requires_value',
            'requires_attachment',
            'results',
            'choices',
        ]

    key = serializers.CharField(read_only=True)
    results = serializers.IntegerField(
        label=_('Results'),
        help_text=_('Number of results recorded against this template'),
        read_only=True,
    )

    @staticmethod
    def annotate_queryset(queryset):
        """Custom query annotations for the PartTestTemplate serializer."""
        return queryset.annotate(results=SubqueryCount('test_results'))


class PartThumbSerializer(serializers.Serializer):
    """Serializer for the 'image' field of the Part model.

    Used to serve and display existing Part images.
    """

    image = InvenTree.serializers.InvenTreeImageSerializerField(read_only=True)
    count = serializers.IntegerField(read_only=True)


class PartThumbSerializerUpdate(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for updating Part thumbnail."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = Part
        fields = ['image']

    def validate_image(self, value):
        """Check that file is an image."""
        validate = InvenTree.helpers.TestIfImage(value)
        if not validate:
            raise serializers.ValidationError(_('File is not an image'))
        return value

    image = InvenTree.serializers.InvenTreeAttachmentSerializerField(required=True)


class PartBriefSerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for Part (brief detail)."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = Part
        fields = [
            'pk',
            'IPN',
            'barcode_hash',
            'category_default_location',
            'default_location',
            'default_expiry',
            'name',
            'revision',
            'full_name',
            'description',
            'image',
            'thumbnail',
            'active',
            'locked',
            'assembly',
            'component',
            'minimum_stock',
            'is_template',
            'purchaseable',
            'salable',
            'testable',
            'trackable',
            'require_serial',
            'virtual',
            'consumable',
            'units',
            'pricing_min',
            'pricing_max',
        ]
        read_only_fields = ['barcode_hash']

    category_default_location = serializers.IntegerField(
        read_only=True, allow_null=True
    )

    image = InvenTree.serializers.InvenTreeImageSerializerField(
        read_only=True, allow_null=True
    )
    thumbnail = InvenTree.serializers.InvenTreeThumbnailField()

    IPN = serializers.CharField(
        required=False,
        allow_null=True,
        help_text=_('Internal Part Number'),
        max_length=100,
    )

    revision = serializers.CharField(
        required=False, default='', allow_blank=True, allow_null=True, max_length=100
    )

    # Pricing fields
    pricing_min = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={
            'source': 'pricing_data.overall_min',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    pricing_max = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={
            'source': 'pricing_data.overall_max',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )


class InitialStockSerializer(serializers.Serializer):
    """Serializer for creating initial stock quantity."""

    class Meta:
        """Metaclass options."""

        fields = ['quantity', 'location']

    quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
        label=_('Initial Stock Quantity'),
        help_text=_(
            'Specify initial stock quantity for this Part. If quantity is zero, no stock is added.'
        ),
        required=True,
    )

    location = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockLocation.objects.all(),
        label=_('Initial Stock Location'),
        help_text=_('Specify initial stock location for this Part'),
        allow_null=True,
        required=False,
    )


class InitialSupplierSerializer(serializers.Serializer):
    """Serializer for adding initial supplier / manufacturer information."""

    class Meta:
        """Metaclass options."""

        fields = ['supplier', 'sku', 'manufacturer', 'mpn']

    supplier = serializers.PrimaryKeyRelatedField(
        queryset=company.models.Company.objects.all(),
        label=_('Supplier'),
        help_text=_('Select supplier (or leave blank to skip)'),
        allow_null=True,
        required=False,
    )

    sku = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        label=_('SKU'),
        help_text=_('Supplier stock keeping unit'),
    )

    manufacturer = serializers.PrimaryKeyRelatedField(
        queryset=company.models.Company.objects.all(),
        label=_('Manufacturer'),
        help_text=_('Select manufacturer (or leave blank to skip)'),
        allow_null=True,
        required=False,
    )

    mpn = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        label=_('MPN'),
        help_text=_('Manufacturer part number'),
    )

    def validate_supplier(self, company):
        """Validation for the provided Supplier."""
        if company and not company.is_supplier:
            raise serializers.ValidationError(
                _('Selected company is not a valid supplier')
            )

        return company

    def validate_manufacturer(self, company):
        """Validation for the provided Manufacturer."""
        if company and not company.is_manufacturer:
            raise serializers.ValidationError(
                _('Selected company is not a valid manufacturer')
            )

        return company

    def validate(self, data):
        """Extra validation for this serializer."""
        if company.models.ManufacturerPart.objects.filter(
            manufacturer=data.get('manufacturer', None), MPN=data.get('mpn', '')
        ).exists():
            raise serializers.ValidationError({
                'mpn': _('Manufacturer part matching this MPN already exists')
            })

        if company.models.SupplierPart.objects.filter(
            supplier=data.get('supplier', None), SKU=data.get('sku', '')
        ).exists():
            raise serializers.ValidationError({
                'sku': _('Supplier part matching this SKU already exists')
            })

        return data


class DefaultLocationSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Brief serializer for a StockLocation object.

    Defined here, rather than stock.serializers, to negotiate circular imports.
    """

    class Meta:
        """Metaclass options."""

        import stock.models as stock_models

        model = stock_models.StockLocation
        fields = ['pk', 'name', 'pathstring']
        read_only_fields = ['pathstring']


@register_importer()
class PartSerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTree.serializers.InvenTreeTaggitSerializer,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for complete detail information of a part.

    Used when displaying all details of a single component.
    """

    import_exclude_fields = ['creation_date', 'creation_user']

    class Meta:
        """Metaclass defining serializer fields."""

        model = Part
        partial = True
        fields = [
            'active',
            'assembly',
            'barcode_hash',
            'category',
            'category_detail',
            'category_path',
            'category_name',
            'component',
            'creation_date',
            'creation_user',
            'default_expiry',
            'default_location',
            'default_location_detail',
            'description',
            'full_name',
            'image',
            'existing_image',
            'IPN',
            'is_template',
            'keywords',
            'link',
            'locked',
            'minimum_stock',
            'maximum_stock',
            'name',
            'parameters',
            'pk',
            'purchaseable',
            'revision',
            'revision_of',
            'revision_count',
            'salable',
            'starred',
            'thumbnail',
            'testable',
            'trackable',
            'require_serial',
            'units',
            'variant_of',
            'virtual',
            'consumable',
            'pricing_min',
            'pricing_max',
            'pricing_updated',
            'responsible',
            'price_breaks',
            # Annotated fields
            'allocated_to_build_orders',
            'allocated_to_sales_orders',
            'building',
            'scheduled_to_build',
            'category_default_location',
            'in_stock',
            'ordering',
            'required_for_build_orders',
            'required_for_sales_orders',
            'stock_item_count',
            'total_in_stock',
            'external_stock',
            'unallocated_stock',
            'variant_stock',
            # Fields only used for Part creation
            'duplicate',
            'initial_stock',
            'initial_supplier',
            'copy_category_parameters',
            'tags',
        ]
        read_only_fields = ['barcode_hash', 'creation_date', 'creation_user']

    def __init__(self, *args, **kwargs):
        """Custom initialization method for PartSerializer.

        - Allows us to optionally pass extra fields based on the query.
        """
        create = kwargs.pop('create', False)

        super().__init__(*args, **kwargs)

        if isGeneratingSchema():
            return

        if not create:
            # These fields are only used for the LIST API endpoint
            for f in self.skip_create_fields():
                # Fields required for certain operations, but are not part of the model
                if f in ['existing_image']:
                    continue
                self.fields.pop(f, None)

    def get_api_url(self):
        """Return the API url associated with this serializer."""
        return reverse_lazy('api-part-list')

    def skip_create_fields(self):
        """Skip these fields when instantiating a new Part instance."""
        fields = super().skip_create_fields()

        fields += [
            'duplicate',
            'initial_stock',
            'initial_supplier',
            'copy_category_parameters',
            'existing_image',
        ]

        return fields

    @staticmethod
    def annotate_queryset(queryset):
        """Add some extra annotations to the queryset.

        Performing database queries as efficiently as possible, to reduce database trips.
        """
        # Annotate with the total number of revisions
        queryset = queryset.annotate(revision_count=SubqueryCount('revisions'))

        # Annotate with the total number of stock items
        queryset = queryset.annotate(stock_item_count=SubqueryCount('stock_items'))

        # Annotate with the total variant stock quantity
        variant_query = part_filters.variant_stock_query()

        queryset = queryset.annotate(
            variant_stock=part_filters.annotate_variant_quantity(
                variant_query, reference='quantity'
            )
        )

        # Annotate with the total 'building' quantity
        queryset = queryset.annotate(
            building=part_filters.annotate_in_production_quantity()
        )

        queryset = queryset.annotate(
            scheduled_to_build=part_filters.annotate_scheduled_to_build_quantity()
        )

        queryset = queryset.annotate(
            ordering=part_filters.annotate_on_order_quantity(),
            in_stock=part_filters.annotate_total_stock(),
            allocated_to_sales_orders=part_filters.annotate_sales_order_allocations(),
            # NOTE: for now, decided that allocations to Transfer Orders don't reduce available stock
            # allocated_to_transfer_orders=part_filters.annotate_transfer_order_allocations(),
            allocated_to_build_orders=part_filters.annotate_build_order_allocations(),
        )

        # Annotate the queryset with the 'total_in_stock' quantity
        # This is the 'in_stock' quantity summed with the 'variant_stock' quantity
        queryset = queryset.annotate(
            total_in_stock=ExpressionWrapper(
                F('in_stock') + F('variant_stock'), output_field=models.DecimalField()
            )
        )

        queryset = queryset.annotate(
            external_stock=part_filters.annotate_total_stock(
                filter=Q(location__external=True)
            )
        )

        # Annotate with the total 'available stock' quantity
        # This is the current stock, minus any allocations
        queryset = queryset.annotate(
            unallocated_stock=Greatest(
                ExpressionWrapper(
                    F('total_in_stock')
                    - F('allocated_to_sales_orders')
                    # NOTE: for now, decided that allocations to Transfer Orders don't reduce available stock
                    # - F('allocated_to_transfer_orders'),
                    - F('allocated_to_build_orders'),
                    output_field=models.DecimalField(),
                ),
                Decimal(0),
                output_field=models.DecimalField(),
            )
        )

        # Annotate with the total 'required for builds' quantity
        # NOTE: for now, we don't consider transfer orders for required quantities
        #       and they are assumed to operate on stock that already exists.
        queryset = queryset.annotate(
            required_for_build_orders=part_filters.annotate_build_order_requirements(),
            required_for_sales_orders=part_filters.annotate_sales_order_requirements(),
        )

        queryset = queryset.annotate(
            category_default_location=part_filters.annotate_default_location(
                'category__'
            )
        )

        return queryset

    def get_starred(self, part) -> bool:
        """Return "true" if the part is starred by the current user."""
        if not self.request or not self.request.user:
            return False

        # Cache the "starred_parts" list for the current user
        if not hasattr(self, 'starred_parts'):
            self.starred_parts = [
                star.part.pk for star in self.request.user.starred_parts.all()
            ]

        return part.pk in self.starred_parts

    # Extra detail for the category
    category_detail = OptionalField(
        serializer_class=CategorySerializer,
        serializer_kwargs={
            'source': 'category',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        prefetch_fields=['category'],
    )

    category_path = OptionalField(
        serializer_class=TreePathSerializer,
        serializer_kwargs={
            'source': 'category.get_path',
            'many': True,
            'read_only': True,
            'allow_null': True,
        },
        filter_name='path_detail',
        prefetch_fields=['category'],
    )

    default_location_detail = OptionalField(
        serializer_class=DefaultLocationSerializer,
        serializer_kwargs={
            'source': 'default_location',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        filter_name='location_detail',
        prefetch_fields=['default_location'],
    )

    category_name = serializers.CharField(
        source='category.name', read_only=True, label=_('Category Name')
    )

    responsible = serializers.PrimaryKeyRelatedField(
        queryset=users.models.Owner.objects.all(),
        required=False,
        allow_null=True,
        source='responsible_owner',
    )

    creation_user = serializers.PrimaryKeyRelatedField(
        queryset=users.models.User.objects.all(), required=False, allow_null=True
    )

    IPN = serializers.CharField(
        required=False, default='', allow_blank=True, label=_('IPN'), max_length=100
    )

    revision = serializers.CharField(
        required=False, default='', allow_blank=True, allow_null=True, max_length=100
    )

    # Annotated fields
    allocated_to_build_orders = serializers.FloatField(read_only=True, allow_null=True)
    allocated_to_sales_orders = serializers.FloatField(read_only=True, allow_null=True)

    building = serializers.FloatField(
        read_only=True,
        allow_null=True,
        label=_('Building'),
        help_text=_('Quantity of this part currently being in production'),
    )

    scheduled_to_build = serializers.FloatField(
        read_only=True,
        allow_null=True,
        label=_('Scheduled to Build'),
        help_text=_('Outstanding quantity of this part scheduled to be built'),
    )

    in_stock = serializers.FloatField(
        read_only=True, allow_null=True, label=_('In Stock')
    )

    ordering = serializers.FloatField(
        read_only=True, allow_null=True, label=_('On Order')
    )

    required_for_build_orders = serializers.IntegerField(
        read_only=True, allow_null=True
    )

    required_for_sales_orders = serializers.IntegerField(
        read_only=True, allow_null=True
    )

    stock_item_count = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Stock Items')
    )

    revision_count = serializers.IntegerField(
        read_only=True, allow_null=True, label=_('Revisions')
    )

    total_in_stock = serializers.FloatField(
        read_only=True, allow_null=True, label=_('Total Stock')
    )

    external_stock = serializers.FloatField(
        read_only=True, allow_null=True, label=_('External Stock')
    )

    unallocated_stock = serializers.FloatField(
        read_only=True, allow_null=True, label=_('Unallocated Stock')
    )

    category_default_location = serializers.IntegerField(
        read_only=True, allow_null=True
    )

    variant_stock = serializers.FloatField(
        read_only=True, allow_null=True, label=_('Variant Stock')
    )

    minimum_stock = InvenTree.serializers.InvenTreeDecimalField(
        required=False, label=_('Minimum Stock'), default=0
    )

    maximum_stock = InvenTree.serializers.InvenTreeDecimalField(
        required=False, label=_('Maximum Stock'), default=0
    )

    image = InvenTree.serializers.InvenTreeImageSerializerField(
        required=False, allow_null=True
    )
    thumbnail = InvenTree.serializers.InvenTreeThumbnailField()
    starred = serializers.SerializerMethodField()

    # PrimaryKeyRelated fields (Note: enforcing field type here results in much faster queries, somehow...)
    category = serializers.PrimaryKeyRelatedField(
        queryset=PartCategory.objects.all(), required=False, allow_null=True
    )

    # Pricing fields
    pricing_min = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={
            'source': 'pricing_data.overall_min',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    pricing_max = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={
            'source': 'pricing_data.overall_max',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    pricing_updated = OptionalField(
        serializer_class=serializers.DateTimeField,
        serializer_kwargs={
            'source': 'pricing_data.updated',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    parameters = common.filters.enable_parameters_filter()

    tags = common.filters.enable_tags_filter()

    price_breaks = OptionalField(
        serializer_class=PartSalePriceSerializer,
        serializer_kwargs={
            'source': 'salepricebreaks',
            'many': True,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
        filter_name='price_breaks',
        prefetch_fields=['salepricebreaks'],
    )

    # Extra fields used only for creation of a new Part instance
    duplicate = InvenTree.serializers.DuplicateOptionsSerializer(
        Part.objects.all(),
        label=_('Duplicate Part'),
        help_text=_('Copy initial data from another Part'),
        copy_parameters=True,
        copy_fields=[
            {
                'name': 'copy_image',
                'label': _('Copy Image'),
                'help_text': _('Copy image from original part'),
                'default': False,
            },
            {
                'name': 'copy_bom',
                'label': _('Copy BOM'),
                'help_text': _('Copy bill of materials from original part'),
                'default': False,
            },
            {
                'name': 'copy_notes',
                'label': _('Copy Notes'),
                'help_text': _('Copy notes from original part'),
                'default': True,
            },
            {
                'name': 'copy_tests',
                'label': _('Copy Tests'),
                'help_text': _('Copy test templates from original part'),
                'default': False,
            },
        ],
    )

    initial_stock = InitialStockSerializer(
        label=_('Initial Stock'),
        help_text=_('Create Part with initial stock quantity'),
        write_only=True,
        required=False,
    )

    initial_supplier = InitialSupplierSerializer(
        label=_('Supplier Information'),
        help_text=_('Add initial supplier information for this part'),
        write_only=True,
        required=False,
    )

    copy_category_parameters = serializers.BooleanField(
        default=True,
        required=False,
        write_only=True,
        label=_('Copy Category Parameters'),
        help_text=_('Copy parameter templates from selected part category'),
    )

    # Allow selection of an existing part image file
    existing_image = serializers.CharField(
        label=_('Existing Image'),
        help_text=_('Filename of an existing part image'),
        write_only=True,
        required=False,
        allow_blank=False,
    )

    def validate_IPN(self, value):
        """Ensure that the IPN of an existing part can only be changed if permitted."""
        part = self.instance

        if isinstance(part, Part) and part.pk:
            if (value or '') != (part.IPN or '') and not get_global_setting(
                'PART_ALLOW_EDIT_IPN', True, cache=False
            ):
                raise serializers.ValidationError(
                    _('The IPN of an existing part cannot be changed')
                )

        return value

    def validate_duplicate(self, duplicate):
        """Ensure the user has permission to copy the BOM, if requested.

        Copying the BOM creates new BomItem (and substitute) records,
        which requires the 'bom' role in addition to the 'part' role.
        """
        if duplicate and duplicate.get('copy_bom', False):
            request = self.context.get('request')
            user = getattr(request, 'user', None)

            if not users.permissions.check_user_role(user, 'bom', 'add'):
                raise PermissionDenied(
                    _('You do not have permission to copy the bill of materials')
                )

        return duplicate

    def validate_initial_stock(self, initial_stock):
        """Ensure the user has permission to create stock, if requested.

        Creating initial stock generates a new StockItem record,
        which requires the 'stock' role in addition to the 'part' role.

        Note: No stock is created if the quantity is zero, so no permission is required.
        """
        if initial_stock and initial_stock['quantity'] > 0:
            request = self.context.get('request')
            user = getattr(request, 'user', None)

            if not users.permissions.check_user_role(user, 'stock', 'add'):
                raise PermissionDenied(
                    _('You do not have permission to create initial stock')
                )

        return initial_stock

    def validate_existing_image(self, img):
        """Validate the selected image file."""
        if not img:
            return img

        img = img.split(os.path.sep)[-1]

        # Ensure that the file actually exists
        img_path = os.path.join(part_helpers.get_part_image_directory(), img)

        if not os.path.exists(img_path) or not os.path.isfile(img_path):
            raise ValidationError(_('Image file does not exist'))

        return img

    @transaction.atomic
    def create(self, validated_data):
        """Custom method for creating a new Part instance using this serializer."""
        duplicate = validated_data.pop('duplicate', None)
        initial_stock = validated_data.pop('initial_stock', None)
        initial_supplier = validated_data.pop('initial_supplier', None)
        copy_category_parameters = validated_data.pop('copy_category_parameters', False)

        # Additional data to apply to the serializer
        extra_data = {}

        if request := self.context.get('request'):
            extra_data['creation_user'] = request.user

        instance = super().create({**validated_data, **extra_data})

        # Copy data from original Part
        if duplicate:
            original = duplicate['original']

            if duplicate.get('copy_bom', False):
                instance.copy_bom_from(original)

            InvenTree.serializers.apply_duplicate_copy_options(
                instance, duplicate, original, copy_notes=False, copy_parameters=False
            )

            if duplicate.get('copy_image', False):
                instance.image = original.image
                instance.save()

            if duplicate.get('copy_tests', False):
                instance.copy_tests_from(original)

        # Duplicate parameter data from part category (and parents)
        if copy_category_parameters and instance.category is not None:
            # Get flattened list of parent categories
            instance.copy_category_parameters(instance.category)

        # Create initial stock entry
        if initial_stock:
            quantity = initial_stock['quantity']
            location = initial_stock.get('location', None) or instance.default_location

            if quantity > 0:
                # Initial stock is created without a serial number
                instance.validate_serial_required(None, field='initial_stock')

                stockitem = stock.models.StockItem(
                    part=instance, quantity=quantity, location=location
                )

                if request := self.context.get('request', None):
                    stockitem.save(user=request.user)

        # Create initial supplier information
        if initial_supplier:
            manufacturer = initial_supplier.get('manufacturer', None)
            mpn = initial_supplier.get('mpn', '')

            if manufacturer and mpn:
                manufacturer_part = company.models.ManufacturerPart.objects.create(
                    part=instance, manufacturer=manufacturer, MPN=mpn
                )
            else:
                manufacturer_part = None

            supplier = initial_supplier.get('supplier', None)
            sku = initial_supplier.get('sku', '')

            if supplier and sku:
                company.models.SupplierPart.objects.create(
                    part=instance,
                    supplier=supplier,
                    SKU=sku,
                    manufacturer_part=manufacturer_part,
                )

        return instance

    def save(self):
        """Save the Part instance."""
        super().save()

        part = self.instance
        data = self.validated_data

        # TODO: Remove the existing_image field entirely!
        existing_image = data.pop('existing_image', None)

        if existing_image:
            img_path = os.path.join(part_helpers.PART_IMAGE_DIR, existing_image)

            part.image = img_path
            part.save()

        return self.instance


class PartBomValidateSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for Part BOM information."""

    class Meta:
        """Metaclass options."""

        model = Part
        fields = [
            'pk',
            'bom_validated',
            'bom_checksum',
            'bom_checked_by',
            'bom_checked_by_detail',
            'bom_checked_date',
            'valid',
            'note',
        ]

        read_only_fields = [
            'bom_validated',
            'bom_checksum',
            'bom_checked_by',
            'bom_checked_by_detail',
            'bom_checked_date',
        ]

    valid = serializers.BooleanField(
        write_only=True,
        default=False,
        required=False,
        label=_('Valid'),
        help_text=_('Validate entire Bill of Materials'),
    )

    note = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        max_length=250,
        label=_('Note'),
        help_text=_('Optional note for this BOM validation'),
    )

    bom_checked_by_detail = UserSerializer(
        source='bom_checked_by', many=False, read_only=True, allow_null=True
    )


class PartRequirementsSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for Part requirements."""

    class Meta:
        """Metaclass options."""

        model = Part
        fields = [
            'total_stock',
            'unallocated_stock',
            'can_build',
            'ordering',
            'building',
            'scheduled_to_build',
            'required_for_build_orders',
            'allocated_to_build_orders',
            'required_for_sales_orders',
            'allocated_to_sales_orders',
        ]

    total_stock = serializers.FloatField(read_only=True, label=_('Total Stock'))

    unallocated_stock = serializers.FloatField(
        source='available_stock', read_only=True, label=_('Available Stock')
    )

    can_build = serializers.FloatField(read_only=True, label=_('Can Build'))

    ordering = serializers.FloatField(
        source='on_order', read_only=True, label=_('On Order')
    )

    building = serializers.FloatField(
        read_only=True, label=_('In Production'), source='quantity_in_production'
    )

    scheduled_to_build = serializers.IntegerField(
        read_only=True, label=_('Scheduled to Build'), source='quantity_being_built'
    )

    required_for_build_orders = serializers.FloatField(
        source='required_build_order_quantity',
        read_only=True,
        label=_('Required for Build Orders'),
    )

    allocated_to_build_orders = serializers.FloatField(
        read_only=True,
        label=_('Allocated to Build Orders'),
        source='build_order_allocation_count',
    )

    required_for_sales_orders = serializers.FloatField(
        source='required_sales_order_quantity',
        read_only=True,
        label=_('Required for Sales Orders'),
    )

    allocated_to_sales_orders = serializers.SerializerMethodField(
        read_only=True, label=_('Allocated to Sales Orders')
    )

    def get_allocated_to_sales_orders(self, part) -> float:
        """Return the allocated sales order quantity."""
        return part.sales_order_allocation_count(include_variants=True, pending=True)


class PartStocktakeSerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    DataExportSerializerMixin,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for the PartStocktake model."""

    class Meta:
        """Metaclass options."""

        model = PartStocktake
        fields = [
            'pk',
            'part',
            'part_name',
            'part_ipn',
            'part_description',
            'date',
            'item_count',
            'quantity',
            'cost_min',
            'cost_min_currency',
            'cost_max',
            'cost_max_currency',
            # Optional detail fields
            'part_detail',
        ]

        read_only_fields = ['date']

    # Cost fields, which are only available to users with the 'pricing' role
    PRICING_FIELDS = ('cost_min', 'cost_min_currency', 'cost_max', 'cost_max_currency')

    def __init__(self, *args, **kwargs):
        """Custom initialization for PartStocktakeSerializer."""
        exclude_pk = kwargs.pop('exclude_pk', False)

        super().__init__(*args, **kwargs)

        if exclude_pk:
            self.fields.pop('pk', None)

        if not self.can_view_pricing():
            for field_name in self.PRICING_FIELDS:
                self.fields.pop(field_name, None)

    def can_view_pricing(self) -> bool:
        """Determine whether stocktake cost data can be shown to the requesting user.

        Stocktake costs are pricing data, and so are subject to the 'pricing' role
        (rather than the 'part' role which governs access to stocktake entries).

        If no user can be determined (internal use without a request), the cost
        fields are retained - any user-facing caller must provide a user.
        """
        if isGeneratingSchema():
            return True

        user = self.get_permission_user()

        if user is None:
            return True

        from pricing.models import PartPricing
        from users.permissions import check_user_permission

        return check_user_permission(user, PartPricing, 'view')

    quantity = InvenTree.serializers.InvenTreeDecimalField()

    cost_min = InvenTree.serializers.InvenTreeMoneySerializer(allow_null=True)
    cost_min_currency = InvenTree.serializers.InvenTreeCurrencySerializer()

    cost_max = InvenTree.serializers.InvenTreeMoneySerializer(allow_null=True)
    cost_max_currency = InvenTree.serializers.InvenTreeCurrencySerializer()

    part_name = serializers.CharField(
        source='part.name', read_only=True, label=_('Part Name')
    )

    part_ipn = serializers.CharField(
        source='part.IPN', read_only=True, allow_null=True, label=_('Part IPN')
    )

    part_description = serializers.CharField(
        source='part.description',
        read_only=True,
        allow_null=True,
        label=_('Part Description'),
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'part',
            'read_only': True,
            'allow_null': True,
            'many': False,
            'pricing': False,
        },
        default_include=False,
    )


class PartStocktakeGenerateSerializer(serializers.Serializer):
    """Serializer for generating PartStocktake entries."""

    class Meta:
        """Metaclass options."""

        fields = [
            'part',
            'category',
            'location',
            'generate_entry',
            'generate_report',
            'output',
        ]

    part = serializers.PrimaryKeyRelatedField(
        queryset=Part.objects.all(),
        label=_('Part'),
        help_text=_(
            'Select a part to generate stocktake information for that part (and any variant parts)'
        ),
        required=False,
        allow_null=True,
    )

    category = serializers.PrimaryKeyRelatedField(
        queryset=PartCategory.objects.all(),
        label=_('Category'),
        help_text=_(
            'Select a category to include all parts within that category (and subcategories)'
        ),
        required=False,
        allow_null=True,
    )

    location = serializers.PrimaryKeyRelatedField(
        queryset=stock.models.StockLocation.objects.all(),
        label=_('Location'),
        help_text=_(
            'Select a location to include all parts with stock in that location (including sub-locations)'
        ),
        required=False,
        allow_null=True,
    )

    generate_entry = serializers.BooleanField(
        label=_('Generate Stocktake Entries'),
        help_text=_('Save stocktake entries for the selected parts'),
        write_only=True,
        required=False,
        default=False,
    )

    generate_report = serializers.BooleanField(
        label=_('Generate Report'),
        help_text=_('Generate a stocktake report for the selected parts'),
        write_only=True,
        required=False,
        default=False,
    )

    output = common.serializers.DataOutputSerializer(
        read_only=True, many=False, label=_('Output')
    )


class PartSerialNumberSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for Part serial number information."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = Part
        fields = ['latest', 'next']

    latest = serializers.CharField(
        source='get_latest_serial_number', read_only=True, allow_null=True
    )
    next = serializers.CharField(source='get_next_serial_number', read_only=True)


class PartRelationSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for a PartRelated model."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = PartRelated
        fields = ['pk', 'part_1', 'part_1_detail', 'part_2', 'part_2_detail', 'note']

    part_1_detail = PartSerializer(source='part_1', read_only=True, many=False)
    part_2_detail = PartSerializer(source='part_2', read_only=True, many=False)


class PartStarSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for a PartStar object."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = PartStar
        fields = ['pk', 'part', 'partname', 'user', 'username']

    partname = serializers.CharField(source='part.full_name', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True)


class BomItemSubstituteSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for the BomItemSubstitute class."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = BomItemSubstitute
        fields = ['pk', 'bom_item', 'part', 'part_detail']
        # list_serializer_class = FilterableListSerializer

    part_detail = PartBriefSerializer(
        source='part', read_only=True, many=False, pricing=False
    )


class BomSnapshotSerializer(InvenTree.serializers.InvenTreeModelSerializer):
    """Serializer for the BomSnapshot model.

    Note: The (potentially large) 'data' field is only provided by BomSnapshotDetailSerializer.
    """

    class Meta:
        """Metaclass defining serializer fields."""

        model = BomSnapshot
        fields = [
            'pk',
            'part',
            'checksum',
            'created',
            'created_by',
            'created_by_detail',
            'schema_version',
            'line_count',
            'note',
        ]
        read_only_fields = fields

    created_by_detail = UserSerializer(
        source='created_by', many=False, read_only=True, allow_null=True
    )


class BomSnapshotDetailSerializer(BomSnapshotSerializer):
    """Detail serializer for the BomSnapshot model, including the serialized BOM data."""

    class Meta(BomSnapshotSerializer.Meta):
        """Metaclass defining serializer fields."""

        fields = [*BomSnapshotSerializer.Meta.fields, 'data', 'part_details']
        read_only_fields = fields

    part_details = serializers.SerializerMethodField(
        label=_('Part Details'),
        help_text=_(
            'Current details for the parts referenced by this snapshot (parts which no longer exist are omitted)'
        ),
    )

    def get_part_details(self, snapshot) -> dict:
        """Return current information for each part referenced in the snapshot, keyed by part ID.

        The snapshot stores part information by value, which does not include images.
        """
        part_ids = set()

        for item in (snapshot.data or {}).get('items', []):
            part_ids.add(item.get('sub_part', {}).get('pk'))

            for substitute in item.get('substitutes', []):
                part_ids.add(substitute.get('pk'))

        parts = Part.objects.filter(pk__in=[pk for pk in part_ids if pk])

        return {
            str(part.pk): {
                'pk': part.pk,
                'name': part.name,
                'full_name': part.full_name,
                'IPN': part.IPN,
                'revision': part.revision,
                'description': part.description,
                'units': part.units,
                'active': part.active,
                'locked': part.locked,
                'image': part.get_image_url() if part.image else None,
                'thumbnail': part.get_thumbnail_url(),
            }
            for part in parts
        }


@register_importer()
class BomItemSerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for BomItem object."""

    import_exclude_fields = ['quantity', 'validated', 'substitutes']

    export_exclude_fields = ['substitutes']

    export_child_fields = [
        'sub_part_detail.name',
        'sub_part_detail.IPN',
        'sub_part_detail.description',
    ]

    class Meta:
        """Metaclass defining serializer fields."""

        model = BomItem
        fields = [
            'part',
            'sub_part',
            'reference',
            'raw_amount',
            'quantity',
            'piece_count',
            'allow_variants',
            'inherited',
            'optional',
            'consumable',
            'setup_quantity',
            'attrition',
            'rounding_multiple',
            'note',
            'pk',
            'pricing_min',
            'pricing_max',
            'pricing_min_total',
            'pricing_max_total',
            'pricing_updated',
            'substitutes',
            'validated',
            # Annotated fields describing available quantity
            'available_stock',
            'available_substitute_stock',
            'available_variant_stock',
            'external_stock',
            # Annotated field describing quantity on order
            'on_order',
            # Annotated field describing quantity being built
            'building',
            # Annotate the total potential quantity we can build
            'can_build',
            # Optional detail fields
            'part_detail',
            'sub_part_detail',
            'category_detail',
        ]

    raw_amount = serializers.CharField(
        label=_('Amount'),
        help_text=_('Amount required for this item (can include units)'),
        required=False,
    )

    quantity = InvenTree.serializers.InvenTreeDecimalField(required=False)

    setup_quantity = InvenTree.serializers.InvenTreeDecimalField(required=False)

    attrition = InvenTree.serializers.InvenTreeDecimalField(required=False)

    rounding_multiple = InvenTree.serializers.InvenTreeDecimalField(
        required=False, allow_null=True
    )

    piece_count = serializers.IntegerField(
        required=False,
        default=1,
        label=_('Piece Count'),
        help_text=_(
            'Number of pieces required (for cut-to-length items). '
            'Total material = quantity x piece_count.'
        ),
    )

    part = serializers.PrimaryKeyRelatedField(
        queryset=Part.objects.filter(assembly=True),
        label=_('Assembly'),
        help_text=_('Select the parent assembly'),
    )

    substitutes = OptionalField(
        serializer_class=BomItemSubstituteSerializer,
        serializer_kwargs={
            'many': True,
            'read_only': True,
            'allow_null': True,
            'required': False,
        },
        default_include=False,
        filter_name='substitutes',
        prefetch_fields=[
            'substitutes',
            'substitutes__part',
            'substitutes__part__pricing_data',
        ],
    )

    part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'part',
            'label': _('Assembly'),
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
    )

    sub_part = serializers.PrimaryKeyRelatedField(
        queryset=Part.objects.filter(component=True),
        label=_('Component'),
        help_text=_('Select the component part'),
    )

    sub_part_detail = OptionalField(
        serializer_class=PartBriefSerializer,
        serializer_kwargs={
            'source': 'sub_part',
            'label': _('Component'),
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
    )

    category_detail = OptionalField(
        serializer_class=CategorySerializer,
        serializer_kwargs={
            'source': 'sub_part.category',
            'label': _('Category'),
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=False,
    )

    on_order = serializers.FloatField(
        label=_('On Order'), read_only=True, allow_null=True
    )

    building = serializers.FloatField(
        label=_('In Production'), read_only=True, allow_null=True
    )

    can_build = OptionalField(
        serializer_class=serializers.FloatField,
        serializer_kwargs={
            'label': _('Can Build'),
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
    )

    # Cached pricing fields
    pricing_min = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={
            'source': 'sub_part.pricing_data.overall_min',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    pricing_max = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={
            'source': 'sub_part.pricing_data.overall_max',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    pricing_min_total = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={'allow_null': True, 'read_only': True},
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    pricing_max_total = OptionalField(
        serializer_class=InvenTree.serializers.InvenTreeMoneySerializer,
        serializer_kwargs={'allow_null': True, 'read_only': True},
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    pricing_updated = OptionalField(
        serializer_class=serializers.DateTimeField,
        serializer_kwargs={
            'source': 'sub_part.pricing_data.updated',
            'allow_null': True,
            'read_only': True,
        },
        default_include=True,
        filter_name='pricing',
        model=PartPricing,
    )

    # Annotated fields for available stock
    available_stock = serializers.FloatField(
        label=_('Available Stock'), read_only=True, allow_null=True
    )

    available_substitute_stock = serializers.FloatField(read_only=True, allow_null=True)
    available_variant_stock = serializers.FloatField(read_only=True, allow_null=True)

    external_stock = serializers.FloatField(read_only=True, allow_null=True)

    def validate(self, data):
        """Validate the supplied data.

        Here, for legacy support, we intercept the 'quantity' field
        (if the 'raw_amount' field is not provided)
        """
        qty = data.pop('quantity', None)

        if 'raw_amount' not in data and qty is not None:
            data['raw_amount'] = qty

        # Check the raw_amount field is valid (this will raise a ValidationError if not)
        if raw_amount := data.get('raw_amount', None):
            try:
                # Check that the value is acceptable to the unit registry
                InvenTree.conversion.convert_value(raw_amount)
            except Exception:
                raise ValidationError({'raw_amount': _('Invalid quantity format')})

        return super().validate(data)

    @staticmethod
    def annotate_queryset(queryset):
        """Annotate the BomItem queryset with extra information.

        Annotations:
            available_stock: The amount of stock available for the sub_part Part object
        """
        """
        Construct an "available stock" quantity:
        available_stock = total_stock - build_order_allocations - sales_order_allocations
        """

        # Prefetch related fields
        # Note: Stock and allocation quantities are provided by annotations below,
        # so there is no need to prefetch (potentially very large) related stock data
        queryset = queryset.prefetch_related(
            'part',
            'part__category',
            'sub_part',
            'sub_part__category',
            'sub_part__pricing_data',
        )

        # Annotate with the 'total pricing' information based on unit pricing and quantity
        queryset = queryset.annotate(
            pricing_min_total=ExpressionWrapper(
                F('quantity')
                * F('piece_count')
                * F('sub_part__pricing_data__overall_min'),
                output_field=models.DecimalField(),
            ),
            pricing_max_total=ExpressionWrapper(
                F('quantity')
                * F('piece_count')
                * F('sub_part__pricing_data__overall_max'),
                output_field=models.DecimalField(),
            ),
        )

        ref = 'sub_part__'

        # Annotate with the total "on order" amount for the sub-part
        queryset = queryset.annotate(
            on_order=part_filters.annotate_on_order_quantity(ref)
        )

        # Annotate with the total "building" amount for the sub-part
        queryset = queryset.annotate(
            building=part_filters.annotate_in_production_quantity(ref)
        )

        # Calculate 'external_stock'
        queryset = queryset.annotate(
            external_stock=part_filters.annotate_total_stock(
                reference=ref, filter=Q(location__external=True)
            )
        )

        # Annotate available stock and "can_build" quantities
        queryset = part_filters.annotate_bom_item_can_build(queryset)

        return queryset


@register_importer()
class CategoryParameterTemplateSerializer(
    InvenTree.serializers.FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTree.serializers.InvenTreeModelSerializer,
):
    """Serializer for the PartCategoryParameterTemplate model."""

    class Meta:
        """Metaclass defining serializer fields."""

        model = PartCategoryParameterTemplate
        fields = [
            'pk',
            'category',
            'category_detail',
            'template',
            'template_detail',
            'default_value',
        ]

    template_detail = OptionalField(
        serializer_class=common.serializers.ParameterTemplateSerializer,
        serializer_kwargs={'source': 'template', 'many': False, 'read_only': True},
        default_include=True,
        prefetch_fields=['template'],
    )

    category_detail = OptionalField(
        serializer_class=CategorySerializer,
        serializer_kwargs={
            'source': 'category',
            'many': False,
            'read_only': True,
            'allow_null': True,
        },
        default_include=True,
        prefetch_fields=['category'],
    )


class PartCopyBOMSerializer(serializers.Serializer):
    """Serializer for copying a BOM from another part."""

    class Meta:
        """Metaclass defining serializer fields."""

        fields = [
            'part',
            'remove_existing',
            'copy_substitutes',
            'include_inherited',
            'skip_invalid',
        ]

    part = serializers.PrimaryKeyRelatedField(
        queryset=Part.objects.all(),
        many=False,
        required=True,
        allow_null=False,
        label=_('Part'),
        help_text=_('Select part to copy BOM from'),
    )

    def validate_part(self, part):
        """Check that a 'valid' part was selected."""
        return part

    remove_existing = serializers.BooleanField(
        label=_('Remove Existing Data'),
        help_text=_('Remove existing BOM items before copying'),
        default=True,
    )

    include_inherited = serializers.BooleanField(
        label=_('Include Inherited'),
        help_text=_('Include BOM items which are inherited from templated parts'),
        default=False,
    )

    skip_invalid = serializers.BooleanField(
        label=_('Skip Invalid Rows'),
        help_text=_('Enable this option to skip invalid rows'),
        default=False,
    )

    copy_substitutes = serializers.BooleanField(
        label=_('Copy Substitute Parts'),
        help_text=_('Copy substitute parts when duplicate BOM items'),
        default=True,
    )

    def validate(self, data):
        """Ensure the user has permission to remove existing BOM items, if requested."""
        data = super().validate(data)

        if data.get('remove_existing', True):
            request = self.context.get('request')
            user = getattr(request, 'user', None)

            if not users.permissions.check_user_role(user, 'bom', 'delete'):
                raise PermissionDenied(
                    _('You do not have permission to remove existing BOM items')
                )

        return data

    def save(self):
        """Actually duplicate the BOM."""
        base_part = self.context['part']

        data = self.validated_data

        base_part.copy_bom_from(
            data['part'],
            clear=data.get('remove_existing', True),
            skip_invalid=data.get('skip_invalid', False),
            include_inherited=data.get('include_inherited', False),
            copy_substitutes=data.get('copy_substitutes', True),
        )
