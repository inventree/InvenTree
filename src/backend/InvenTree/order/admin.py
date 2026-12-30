"""Admin functionality for the 'order' app."""

from django.contrib import admin

from order import models


class GeneralExtraLineAdmin:
    """Admin class template for the 'ExtraLineItem' models."""

    list_display = ('order', 'quantity', 'reference')

    search_fields = ['order__reference', 'order__customer__name', 'reference']

    autocomplete_fields = ('order',)


class GeneralExtraLineMeta:
    """Metaclass template for the 'ExtraLineItem' models."""

    skip_unchanged = True
    report_skipped = False
    clean_model_instances = True


class PurchaseOrderLineItemInlineAdmin(admin.StackedInline):
    """Inline admin class for the PurchaseOrderLineItem model."""

    autocomplete_fields = ['part', 'destination', 'build_order']

    model = models.PurchaseOrderLineItem
    extra = 0


@admin.register(models.PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    """Admin class for the PurchaseOrder model."""

    exclude = ['reference_int']

    list_display = ('reference', 'supplier', 'status', 'description', 'creation_date')

    search_fields = ['reference', 'supplier__name', 'description']

    inlines = [PurchaseOrderLineItemInlineAdmin]

    autocomplete_fields = [
        'address',
        'receiving_company',
        'delivery_address',
        'contact',
        'created_by',
        'destination',
        'supplier',
        'project_code',
        'received_by',
        'responsible',
    ]


class SalesOrderLineItemInlineAdmin(admin.StackedInline):
    """Inline admin class for the SalesOrderLineItem model."""

    model = models.SalesOrderLineItem
    extra = 0

    autocomplete_fields = ['part']


@admin.register(models.SalesOrder)
class SalesOrderAdmin(admin.ModelAdmin):
    """Admin class for the SalesOrder model."""

    exclude = ['reference_int']

    list_display = ('reference', 'customer', 'status', 'description', 'creation_date')

    search_fields = ['reference', 'customer__name', 'description']

    def get_deleted_objects(self, objs, request):
        """Mark any order which has shipped stock as protected (for single or bulk deletion)."""
        to_delete, model_count, perms_needed, protected = super().get_deleted_objects(
            objs, request
        )

        protected = [
            *protected,
            *[str(order) for order in objs if order.has_shipped_stock()],
        ]

        return to_delete, model_count, perms_needed, protected

    inlines = [SalesOrderLineItemInlineAdmin]

    autocomplete_fields = [
        'address',
        'contact',
        'created_by',
        'customer',
        'project_code',
        'responsible',
        'shipped_by',
    ]


@admin.register(models.PurchaseOrderLineItem)
class PurchaseOrderLineItemAdmin(admin.ModelAdmin):
    """Admin class for the PurchaseOrderLine model."""

    list_display = ('order', 'part', 'quantity', 'reference')

    search_fields = [
        'part__part__name',
        'part__part__description',
        'part__SKU',
        'order__reference',
        'order__supplier__name',
        'reference',
    ]

    autocomplete_fields = ('order', 'part', 'destination')


@admin.register(models.PurchaseOrderExtraLine)
class PurchaseOrderExtraLineAdmin(GeneralExtraLineAdmin, admin.ModelAdmin):
    """Admin class for the PurchaseOrderExtraLine model."""

    search_fields = ['order__reference', 'order__supplier__name', 'reference']


@admin.register(models.SalesOrderLineItem)
class SalesOrderLineItemAdmin(admin.ModelAdmin):
    """Admin class for the SalesOrderLine model."""

    list_display = ('order', 'part', 'quantity', 'reference')

    search_fields = [
        'part__name',
        'order__reference',
        'order__customer__name',
        'reference',
    ]

    autocomplete_fields = ('order', 'part')


@admin.register(models.SalesOrderExtraLine)
class SalesOrderExtraLineAdmin(GeneralExtraLineAdmin, admin.ModelAdmin):
    """Admin class for the SalesOrderExtraLine model."""


@admin.register(models.SalesOrderShipment)
class SalesOrderShipmentAdmin(admin.ModelAdmin):
    """Admin class for the SalesOrderShipment model."""

    list_display = ['order', 'shipment_date', 'reference']

    search_fields = ['reference', 'order__reference', 'order__customer__name']

    autocomplete_fields = ('order', 'checked_by')


@admin.register(models.SalesOrderAllocation)
class SalesOrderAllocationAdmin(admin.ModelAdmin):
    """Admin class for the SalesOrderAllocation model."""

    list_display = ('line', 'item', 'quantity')

    search_fields = [
        'line__order__reference',
        'line__order__customer__name',
        'line__part__name',
        'item__part__name',
        'item__part__IPN',
        'item__serial',
    ]

    autocomplete_fields = ('line', 'shipment', 'item')


@admin.register(models.ReturnOrder)
class ReturnOrderAdmin(admin.ModelAdmin):
    """Admin class for the ReturnOrder model."""

    exclude = ['reference_int']

    list_display = ['reference', 'customer', 'status']

    search_fields = ['reference', 'customer__name', 'description']

    autocomplete_fields = ['customer', 'project_code', 'contact', 'address']


@admin.register(models.ReturnOrderLineItem)
class ReturnOrderLineItemAdmin(admin.ModelAdmin):
    """Admin class for ReturnOrderLine model."""

    list_display = ['order', 'item', 'reference']

    search_fields = [
        'order__reference',
        'order__customer__name',
        'item__part__name',
        'item__serial',
        'reference',
    ]

    autocomplete_fields = ['item', 'order']


@admin.register(models.ReturnOrderExtraLine)
class ReturnOrderExtraLineAdmin(GeneralExtraLineAdmin, admin.ModelAdmin):
    """Admin class for the ReturnOrderExtraLine model."""


class TransferOrderLineItemInlineAdmin(admin.StackedInline):
    """Inline admin class for the TransferOrderLineItem model."""

    autocomplete_fields = ['part']

    model = models.TransferOrderLineItem
    extra = 0


@admin.register(models.TransferOrder)
class TransferOrderAdmin(admin.ModelAdmin):
    """Admin class for the TransferOrder model."""

    exclude = ['reference_int', 'address', 'contact']

    list_display = (
        'reference',
        'status',
        'description',
        'take_from',
        'destination',
        'consume',
        'creation_date',
    )

    search_fields = ['reference', 'description']

    inlines = [TransferOrderLineItemInlineAdmin]

    autocomplete_fields = [
        'created_by',
        'take_from',
        'destination',
        'project_code',
        'responsible',
    ]
