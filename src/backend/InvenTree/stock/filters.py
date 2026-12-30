"""Custom query filters for the Stock models."""

from typing import Optional

from django.db.models import F, Func, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce

import stock.models


def annotate_location_items(filter: Optional[Q] = None):
    """Construct a queryset annotation which returns the number of stock items in a particular location.

    - Includes items in subcategories also
    - Requires subquery to perform annotation
    """
    # Construct a subquery to provide all items in this location and any sublocations
    subquery = stock.models.StockItem.objects.exclude(location=None).filter(
        location__tree_id=OuterRef('tree_id'),
        location__lft__gte=OuterRef('lft'),
        location__rght__lte=OuterRef('rght'),
        location__level__gte=OuterRef('level'),
    )

    # Optionally apply extra filter to returned results
    if filter is not None:
        subquery = subquery.filter(filter)

    return Coalesce(
        Subquery(
            subquery
            .annotate(
                total=Func(F('pk'), function='COUNT', output_field=IntegerField())
            )
            .values('total')
            .order_by()
        ),
        0,
        output_field=IntegerField(),
    )


def annotate_sub_locations():
    """Construct a queryset annotation which returns the number of sub-locations below a certain StockLocation node in a StockLocation tree."""
    subquery = stock.models.StockLocation.objects.filter(
        tree_id=OuterRef('tree_id'),
        lft__gt=OuterRef('lft'),
        rght__lt=OuterRef('rght'),
        level__gt=OuterRef('level'),
    )

    return Coalesce(
        Subquery(
            subquery
            .annotate(
                count=Func(F('pk'), function='COUNT', output_field=IntegerField())
            )
            .values('count')
            .order_by()
        ),
        0,
        output_field=IntegerField(),
    )


def annotate_location_owner(prefix: str = ''):
    """Construct a queryset annotation which returns the "effective" owner of a StockLocation.

    The effective owner is the owner of the closest location in the tree
    (starting at the location itself, and moving up through its parents)
    which has an owner set. Returns None if no such location exists.

    Arguments:
        prefix: Prefix for the location fields, relative to the annotated model
            (e.g. 'location__' when annotating a StockItem queryset)

    Note: This must match the logic in StockLocation.get_location_owner()
    """
    subquery = (
        stock.models.StockLocation.objects
        .filter(
            tree_id=OuterRef(f'{prefix}tree_id'),
            lft__lte=OuterRef(f'{prefix}lft'),
            rght__gte=OuterRef(f'{prefix}rght'),
            owner__isnull=False,
        )
        .order_by('-level')
        .values('owner')[:1]
    )

    return Subquery(subquery, output_field=IntegerField())


def annotate_item_owner():
    """Construct a queryset annotation which returns the "effective" owner of a StockItem.

    - If the item has an owner set, that owner is used
    - Otherwise, the effective owner of the item's location is used

    Note: This must match the logic in StockItem.get_item_owner()
    """
    return Coalesce(
        F('owner'), annotate_location_owner('location__'), output_field=IntegerField()
    )
