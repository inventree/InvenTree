"""Serializers used in various InvenTree apps."""

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from django.db.models import QuerySet
from django.utils.translation import gettext_lazy as _

from djmoney.contrib.django_rest_framework.fields import MoneyField
from djmoney.money import Money
from djmoney.utils import MONEY_CLASSES, get_currency_field_name
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.fields import empty
from rest_framework.permissions import SAFE_METHODS
from rest_framework.serializers import DecimalField, Serializer
from rest_framework.utils import model_meta
from taggit.serializers import TaggitSerializer

import InvenTree.ready
from common.currency import currency_code_default, currency_code_mappings
from InvenTree.fields import (
    InvenTreeRestJSONField,
    InvenTreeRestURLField,
    InvenTreeURLField,
)
from InvenTree.helpers import get_media_url, str2bool
from InvenTree.helpers_model import getModelsWithMixin


@dataclass
class OptionalField:
    """DataClass used to optionally enable a serializer field.

    This is used in conjunction with the `FilterableSerializerMixin` to allow
    dynamic inclusion or exclusion of serializer fields at runtime.

    Adding OptionalField instances to a serializer class is more "efficient"
    than directly adding the field (and later removing it),
    as the field is never instantiated unless it is required.

    Additionally, you can specify prefetch fields which will be applied
    to the queryset, *only* if the field is included in the final serializer.

    This allows for optimization of database queries based only on the requested data.

    If the field embeds another model's data (e.g. a nested "detail" serializer), the
    requesting user's view permission against that model is checked before the field is
    included - this is inferred from `serializer_class.Meta.model` unless `model` is
    explicitly provided. This prevents a user from seeing embedded data (e.g. a Part,
    via a BuildOrder's `part_detail`) that they do not have direct permission to view.

    A nested, read-only, single-object serializer (one which supports
    `MemoizedRepresentationMixin`, as every `InvenTreeModelSerializer` does) is memoized
    by default: within a list response, each related object is serialized only once.
    Set `memoize=False` for a field whose nested output depends on the parent row.

    Example:
    class MySerializer(FilterableSerializerMixin, serializers.ModelSerializer):
        my_optional_field = OptionalField(
            serializer_class=serializers.CharField,
            default_include=False,
            filter_name='include_my_field',
            serializer_kwargs={
                'help_text': 'This is an optional field',
                'read_only': True,
            },
            prefetch_fields=['related_field'],
        )

    """

    serializer_class: Serializer
    serializer_kwargs: Optional[dict] = None
    default_include: bool = False
    filter_name: Optional[str] = None
    filter_by_query: bool = True
    prefetch_fields: Optional[list[str]] = None
    model: Optional[type] = None
    memoize: bool = True


class FilterableSerializerMixin:
    """Mixin that enables filtering of marked fields on a serializer.

    Use the `OptionalField` helper class to mark serializer fields as filterable.
    This introduces overhead during initialization, so only use this mixin when necessary.
    """

    optional_filters: Optional[dict[str, bool]] = None
    fields_to_remove: Optional[set[str]] = None
    optional_fields: Optional[set[str]] = None
    filter_on_query: bool = True

    # Keyword argument used to pass the requesting user to nested serializers
    PERMISSION_USER_KWARG = 'permission_user'

    def __init__(self, *args, **kwargs):
        """Initialization routine for the serializer. This gathers and applies filters through kwargs."""
        # The requesting user, as provided by a parent serializer (if this serializer is nested)
        # Note: This is used *only* for permission checks against optional fields.
        # A nested serializer does not receive the request itself,
        # so that query parameters are only applied to the top-level serializer.
        self.permission_user = kwargs.pop(self.PERMISSION_USER_KWARG, None)

        # Extract some useful context information for later use
        context = kwargs.get('context', {})
        self.request = context.get('request', None) or getattr(self, 'request', None)
        self.request_query_params = (
            dict(getattr(self.request, 'query_params', {})) if self.request else {}
        )

        # Record whether optional field permissions can be checked at construction time.
        # If not (e.g. a nested serializer declared directly as a field),
        # they are checked again once the serializer is bound (see `enforce_field_permissions`)
        self._permission_user_known_at_init = self.get_permission_user() is not None

        self.gather_optional_fields(kwargs)

        super().__init__(*args, **kwargs)

        # Ensure any fields we are *not* using are removed
        if _fields := self.fields_to_remove:
            for field_name in _fields:
                self.fields.pop(field_name, None)

    def is_exporting(self) -> bool:
        """Determine if we are exporting data."""
        return getattr(self, '_exporting_data', False)

    def is_importing(self, kwargs: dict) -> bool:
        """Determine if the serializer is being constructed for data import.

        This is the case if the 'importing' flag is provided either as a keyword argument
        (when determining the importable fields) or via the serializer context
        (when validating imported data).
        """
        if getattr(self, '_is_importing', False):
            return True

        context = kwargs.get('context') or {}

        return bool(kwargs.get('importing') or context.get('importing'))

    def is_field_included(
        self, field_name: str, field: OptionalField, kwargs: dict
    ) -> bool:
        """Determine at runtime whether an OptionalField should be included.

        Arguments:
            field_name: Name of the field
            field: The OptionalField instance
            kwargs: The kwargs provided to the serializer instance

        Returns:
            True if the field should be included, False otherwise.

        Order of operations:

        - If we are generating the schema, always include the field (unless the user does not have permission to view)
        - If this is a write request (POST, PUT, PATCH) and we are not exporting, always include the field
        - If this is a top-level serializer, check the request query parameters for the filter name
        - Check the kwargs provided to the serializer instance
        - Finally, fall back to the default_include value for the field itself

        Whatever the outcome of the above, if the field embeds another model's data, the
        result is then narrowed by the requesting user's view permission against that
        model (see `check_field_permission`) - the field is never included for a user who
        cannot view the embedded model, regardless of query parameters or defaults.
        """
        field_ref = field.filter_name or field_name

        # If we have already found a value for this filter, use it
        # This allows multiple optional fields to share the same filter value
        # Note: fields sharing a filter_ref may still embed different models, so the
        # permission gate is re-applied per-field even when the raw value is cached
        cached_value = (
            self.optional_filters.get(field_ref, None)
            if self.optional_filters is not None
            else None
        )
        if cached_value is not None:
            return self.check_field_permission(field, cached_value)

        # First, check kwargs provided to the serializer instance
        # We also pop the value to avoid issues with nested serializers
        value = kwargs.pop(field_ref, None)

        # We do not want to pop fields while generating the schema
        if InvenTree.ready.isGeneratingSchema():
            return True

        if value is not None and self.optional_filters is not None:
            # Cache the value for future reference
            self.optional_filters[field_ref] = value

        field_kwargs = field.serializer_kwargs or {}

        # When importing data, any writable optional fields (e.g. 'tags') are available
        if self.is_importing(kwargs) and not field_kwargs.get('read_only', False):
            return self.check_field_permission(field, True)

        # Skip filtering for a write request
        # All fields should be present for data creation,
        # excepting those for which the user does not have the required permissions
        if method := getattr(self.request, 'method', None):
            if method not in SAFE_METHODS and not self.is_exporting():
                return self.check_field_permission(field, True)
            else:
                # Ignore write_only fields for read requests
                if field_kwargs.get('write_only', False):
                    return False

        # For a top-level serializer, check request query parameters
        if self.request and self.filter_on_query and field.filter_by_query:
            param_value = self.request.query_params.get(field_ref, None)

            if param_value is not None:
                # Convert from list to single value if needed
                if type(param_value) == list and len(param_value) == 1:
                    param_value = param_value[0]

                value = str2bool(param_value)

                # Cache the value for future reference
                self.optional_filters[field_ref] = value

        if value is None:
            value = field.default_include

        return self.check_field_permission(field, value)

    def check_field_permission(self, field: OptionalField, included: bool) -> bool:
        """Narrow an inclusion decision by the requesting user's view permission.

        An OptionalField which embeds another model's data (e.g. `part_detail` embedding
        a Part) should not be included unless the requesting user actually has view
        permission on that model - otherwise a user could see e.g. Part data via a
        BuildOrder's `part_detail` field without having Part view permission themselves.

        Arguments:
            field: The OptionalField instance being resolved
            included: The inclusion decision made so far

        Returns:
            False if the field embeds a model the requesting user cannot view, otherwise
            the original `included` value unchanged.
        """
        if not included:
            return included

        model = field.model or getattr(
            getattr(field.serializer_class, 'Meta', None), 'model', None
        )

        if model is None:
            return included

        # A handful of models describe *permission metadata itself* (who a user is,
        # what a role can do) rather than embedded business data - gating these behind
        # a role would hide a user's own account/role information from themselves and
        # from almost every non-admin user, which is a different (and much broader)
        # concern than embedding e.g. Part/Company records. Deliberately exempted here:
        # - auth_user: username attribution fields (issued_by_detail, checked_by_detail, ...)
        # - auth_group: group membership/attribution (ExtendedUserSerializer.groups, ...)
        # - users_ruleset: role/permission listings (GroupSerializer.roles, ...)
        # - users_owner: user/group "owner" wrapper (responsible_detail, ...) - already in
        #   get_ruleset_ignore() so check_user_permission would return True anyway, but
        #   exempted explicitly here to document intent and skip the call
        from django.contrib.auth.models import Group

        from users.models import Owner, RuleSet

        if model in (get_user_model(), Group, Owner, RuleSet):
            return included

        user = self.get_permission_user()

        if user is None:
            return included

        cache = self.__dict__.setdefault('_field_permission_cache', {})
        cache_key = (user.pk, model)

        if cache_key in cache:
            return cache[cache_key]

        from users.permissions import check_user_permission

        result = check_user_permission(user, model, 'view')
        cache[cache_key] = result
        return result

    def find_optional_fields(self):
        """Find all optional fields defined on this serializer."""
        optional_fields = {}

        # Walk upwards through the class hierarchy
        seen_vars = set()

        for base in self.__class__.__mro__:
            for field_name, field in vars(base).items():
                if field_name in seen_vars:
                    continue

                seen_vars.add(field_name)

                if field and isinstance(field, OptionalField):
                    optional_fields[field_name] = field

        return optional_fields

    def gather_optional_fields(self, kwargs):
        """Determine which optional fields will be included on this serializer.

        Note that there may be instances of OptionalField in the field set,
        which need to either be instantiated or removed.
        """
        self.optional_filters = {}
        self.prefetch_list = set()
        self.fields_to_remove = set()
        self.optional_fields = set()

        for field_name, field in self.find_optional_fields().items():
            if self.is_field_included(field_name, field, kwargs):
                self.optional_fields.add(field_name)
                # Add prefetch information
                if field.prefetch_fields:
                    for pf in field.prefetch_fields:
                        self.prefetch_list.add(pf)
            else:
                self.fields_to_remove.add(field_name)

    def get_field_names(self, declared_fields, info):
        """Remove unused fields before returning field names."""
        # Note: when `Meta.fields` is a list/tuple, DRF's base `get_field_names`
        # returns that *exact* list object rather than a copy - a single list
        # shared by every instance of this serializer class, across every thread.
        # Copy it before mutating below - otherwise concurrent requests that
        # disagree on whether an OptionalField (e.g. `tags`) should be included
        # append/remove it on each other's shared list. A request whose own
        # append lands can still have the field silently removed again by a
        # concurrent request's `.remove()` before its own field-building loop
        # (in DRF's `get_fields()`, which iterates this same list) reaches it.
        field_names = list(super().get_field_names(declared_fields, info))

        # Add any optional fields which are included
        if _fields := self.optional_fields:
            for field_name in _fields:
                if field_name not in field_names:
                    field_names.append(field_name)

        # Remove any fields which are marked for removal
        if _fields := self.fields_to_remove:
            for field_name in _fields:
                if field_name in field_names:
                    field_names.remove(field_name)

        return field_names

    def get_permission_user(self):
        """Return the user against which optional field permissions are checked.

        This is, in order of preference:

        - The user associated with the request (for a top-level serializer)
        - The user provided by the parent serializer (for a nested OptionalField serializer)
        - The user associated with the request of the *root* serializer, once this
          serializer has been bound to a parent. This covers nested serializers which are
          declared directly as fields (e.g. `next = StockItemSerializer(read_only=True)`):
          DRF deep-copies these by re-running __init__ with the original arguments, so
          they never receive the request or the permission user at construction time.
        """
        if user := getattr(self.request, 'user', None):
            return user

        if self.permission_user is not None:
            return self.permission_user

        # Note: 'parent' is only set once the serializer is bound to a parent field
        if getattr(self, 'parent', None) is not None:
            context = getattr(self.root, '_context', None) or {}
            return getattr(context.get('request', None), 'user', None)

        return None

    def enforce_field_permissions(self):
        """Re-apply the permission gate to included optional fields, prior to rendering.

        If the requesting user was not known when this serializer was constructed
        (see `get_permission_user`), any OptionalField which embeds another model was
        included without a permission check. By the time the serializer is rendered it
        is bound into the serializer tree, so the user can be resolved from the root
        context: remove any such field which the user is not permitted to view.

        This runs once per serializer instance.
        """
        if self.__dict__.get('_field_permissions_enforced', False):
            return

        # Permissions were already applied at construction time
        if self.__dict__.get('_permission_user_known_at_init', False):
            return

        if not self.optional_fields:
            return

        if self.get_permission_user() is None:
            # No user can be determined (yet), e.g. internal use of a serializer without a request.
            # Note: Not marked as enforced, so that the check is retried if rendered again
            return

        self._field_permissions_enforced = True

        definitions = self.find_optional_fields()

        for field_name in list(self.optional_fields):
            definition = definitions.get(field_name)

            if definition is None or self.check_field_permission(definition, True):
                continue

            self.optional_fields.discard(field_name)
            self.fields_to_remove.add(field_name)
            self.fields.pop(field_name, None)

    def to_representation(self, instance):
        """Ensure that field permissions are enforced before rendering data."""
        self.enforce_field_permissions()
        return super().to_representation(instance)

    def build_optional_field(self, field_name: str):
        """Build an optional field, based on the provided field name."""
        field = getattr(self, field_name, None)

        if field and isinstance(field, OptionalField):
            serializer_kwargs = {**(field.serializer_kwargs or {})}

            # Pass the requesting user through to any nested filterable serializer,
            # so that it can check permissions for its own optional fields
            if isinstance(field.serializer_class, type) and issubclass(
                field.serializer_class, FilterableSerializerMixin
            ):
                serializer_kwargs[self.PERMISSION_USER_KWARG] = (
                    self.get_permission_user()
                )

            # Pass an explicit memoization decision to any serializer which supports it,
            # so that an OptionalField opt-out (memoize=False) overrides the default
            if isinstance(field.serializer_class, type) and issubclass(
                field.serializer_class, MemoizedRepresentationMixin
            ):
                serializer_kwargs.setdefault(
                    MemoizedRepresentationMixin.MEMOIZE_KWARG,
                    self.should_memoize(field, serializer_kwargs),
                )

            return field.serializer_class, serializer_kwargs

    @staticmethod
    def should_memoize(field: OptionalField, serializer_kwargs: dict) -> bool:
        """Determine whether a nested OptionalField serializer should be memoized.

        Only read-only, single-object nested serializers which support memoization
        qualify, and the OptionalField itself can opt out with `memoize=False`.
        """
        return bool(
            field.memoize
            and isinstance(field.serializer_class, type)
            and issubclass(field.serializer_class, MemoizedRepresentationMixin)
            and serializer_kwargs.get('read_only')
            and not serializer_kwargs.get('many')
        )

    def build_relational_field(self, field_name, relation_info):
        """Handle a special case where an OptionalField shadows a model relation."""
        if _fields := self.optional_fields:
            if field_name in _fields:
                if field := self.build_optional_field(field_name):
                    return field

        return super().build_relational_field(field_name, relation_info)

    def build_property_field(self, field_name, model_class):
        """Handle a special case where an OptionalField shadows a model property."""
        if _fields := self.optional_fields:
            if field_name in _fields:
                if field := self.build_optional_field(field_name):
                    return field

        return super().build_property_field(field_name, model_class)

    def build_unknown_field(self, field_name, model_class):
        """Perform lazy initialization of OptionalFields.

        The DRF framework calls this method when it encounters a field which is not yet initialized.
        """
        if field := self.build_optional_field(field_name):
            return field

        return super().build_unknown_field(field_name, model_class)

    def prefetch_queryset(self, queryset: QuerySet) -> QuerySet:
        """Apply any prefetching to the queryset based on the optionally included fields.

        Args:
            queryset: The original queryset.

        Returns:
            The modified queryset with prefetching applied.
        """
        # If we are inside an OPTIONS request, DO NOT PREFETCH
        if request := getattr(self, 'request', None):
            if method := getattr(request, 'method', None):
                if str(method).lower() == 'options':
                    return queryset

            if getattr(request, '_metadata_requested', False):
                return queryset

        if self.prefetch_list and len(self.prefetch_list) > 0:
            queryset = queryset.prefetch_related(*list(self.prefetch_list))

        return queryset


class MemoizedRepresentationMixin:
    """Serialize each related object once per list response, rather than once per row.

    A nested "detail" serializer (e.g. `part_detail` on a StockItem list) is evaluated
    once for every row of the parent list, even though many rows typically reference
    the same related object. With memoization enabled, the representation of each
    related object is computed once and reused for every other row which references it.

    By default, memoization is enabled for any read-only serializer which is nested
    directly as a field of another serializer (i.e. not `many=True`). This covers both
    declared fields (e.g. `created_by = UserSerializer(read_only=True)`) and
    `OptionalField` serializers. Pass `memoize=True` or `memoize=False` to override this
    (for an `OptionalField`, set `OptionalField.memoize`).

    Memoization is only correct where the nested output depends on nothing but the
    related instance (and request-level state such as the requesting user) - never on
    the parent row. Opt out with `memoize=False` where that does not hold.

    The cache lives in the root serializer's context, so it is discarded at the end of
    the request. It is keyed by the nested field instance and the related object's
    model and pk, so the same serializer class nested twice with different options
    never shares entries. Memoization applies only below a list (`many=True`) root
    serializer.
    """

    MEMOIZE_KWARG = 'memoize'
    MEMOIZE_CONTEXT_KEY = '_memoized_representations'

    def __init__(self, *args, **kwargs):
        """Extract the 'memoize' flag before the serializer is initialized.

        None (the default) means that the decision is made when the serializer is bound.
        """
        self.memoize = kwargs.pop(self.MEMOIZE_KWARG, None)
        super().__init__(*args, **kwargs)

    def bind(self, field_name, parent):
        """Enable memoization by default for a read-only, single-object nested field."""
        super().bind(field_name, parent)

        if self.memoize is None:
            self.memoize = self.read_only and isinstance(parent, serializers.Serializer)

    def to_representation(self, instance):
        """Return the cached representation for this instance, if available."""
        pk = getattr(instance, 'pk', None) if self.memoize else None

        if pk is None or not isinstance(self.root, serializers.ListSerializer):
            return super().to_representation(instance)

        cache = self.context.setdefault(self.MEMOIZE_CONTEXT_KEY, {})
        key = (id(self), type(instance), pk)

        if (data := cache.get(key)) is None:
            data = cache[key] = super().to_representation(instance)

        # Shallow copy, so that one row's output can be modified without affecting others
        return dict(data)


@dataclass
class PrefetchSpec:
    """Describes a single bulk-prefetch to run against incoming (un-validated) request data.

    Used by `BulkPrefetchSerializerMixin` to populate the {pk: instance} caches that
    `InvenTree.fields.PrefetchedPrimaryKeyRelatedField` looks up against.

    Attributes:
        list_field: Name of the list field in the raw request data (e.g. 'items').
        pk_field: Name of the pk-valued key within each entry of that list (e.g. 'stock_item').
        queryset: Base queryset used to resolve the collected pks (e.g. `StockItem.objects.select_related(...)`).
        cache_key: Context key to store the resulting {pk: instance} map under - must match
            the `cache_key` passed to the corresponding `PrefetchedPrimaryKeyRelatedField`.
    """

    list_field: str
    pk_field: str
    queryset: QuerySet
    cache_key: str


class BulkPrefetchSerializerMixin:
    """Mixin for a parent serializer whose nested list fields use PrefetchedPrimaryKeyRelatedField.

    Without this mixin, PrefetchedPrimaryKeyRelatedField falls back to one .get() query per
    list entry, since no cache has been populated in the context - for a request with
    hundreds of entries, that turns validation itself into an O(n) query cost.

    Subclasses declare `prefetch_fields`, a list of `PrefetchSpec` objects describing which
    lists of raw entries to bulk-resolve before per-field validation runs:

        class MySerializer(BulkPrefetchSerializerMixin, serializers.Serializer):
            prefetch_fields = [
                PrefetchSpec('items', 'stock_item', StockItem.objects.all(), '_stock_item'),
                PrefetchSpec('items', 'build_line', BuildLine.objects.all(), '_build_line'),
            ]

            items = MyItemSerializer(many=True)

        class MyItemSerializer(serializers.Serializer):
            stock_item = PrefetchedPrimaryKeyRelatedField(
                cache_key='_stock_item', queryset=StockItem.objects.all()
            )
            build_line = PrefetchedPrimaryKeyRelatedField(
                cache_key='_build_line', queryset=BuildLine.objects.all()
            )

    Multiple specs may share the same `list_field` (as above), one per pk-valued key
    that needs resolving within each entry.
    """

    prefetch_fields: list[PrefetchSpec] = []

    @staticmethod
    def _extract_pks(entries, key: str) -> set:
        """Pull the raw pk values for 'key' out of a list of raw (un-validated) dicts.

        Silently ignores entries which are not dicts, or whose value cannot be
        interpreted as an integer pk - those are left for the per-field validation
        (PrefetchedPrimaryKeyRelatedField) to reject with the usual error message.
        """
        pks = set()

        for entry in entries or []:
            if not isinstance(entry, dict):
                continue

            try:
                pks.add(int(entry.get(key)))
            except (TypeError, ValueError):
                continue

        return pks

    def to_internal_value(self, data):
        """Bulk-prefetch the objects referenced by each declared PrefetchSpec.

        Populating context[cache_key] here means PrefetchedPrimaryKeyRelatedField resolves
        each entry via an O(1) dict lookup, so the whole request is validated in a fixed,
        small number of queries instead of one query per list entry.
        """
        if isinstance(data, dict):
            for spec in self.prefetch_fields:
                pks = self._extract_pks(data.get(spec.list_field), spec.pk_field)

                self.context[spec.cache_key] = {
                    obj.pk: obj for obj in spec.queryset.filter(pk__in=pks)
                }

            self.after_prefetch(data)

        return super().to_internal_value(data)

    def after_prefetch(self, data):
        """Optional hook called once the pk caches are populated, before nested field validation runs.

        Override this to bulk-compute anything else that per-entry `validate_<field>()`
        or `validate()` methods would otherwise recompute one entry at a time - e.g. an
        aggregate that would otherwise cost one query per entry. Stash the result in
        `self.context` (the same mechanism `prefetch_fields` uses) so nested serializers
        can look it up.
        """


class EmptySerializer(serializers.Serializer):
    """Empty serializer for use in testing."""


class TreePathSerializer(serializers.Serializer):
    """Serializer field for representing a tree path."""

    class Meta:
        """Metaclass options."""

        fields = [
            'pk',
            'name',
            # Any fields after this point are optional, and can be included via extra_fields
            'icon',
        ]

    def __init__(self, *args, extra_fields: Optional[list[str]] = None, **kwargs):
        """Initialize the TreePathSerializer."""
        super().__init__(*args, **kwargs)

        allowed_fields = ['pk', 'name', *(extra_fields or [])]

        if InvenTree.ready.isGeneratingSchema():
            return

        for field in list(self.fields.keys()):
            if field not in allowed_fields:
                self.fields.pop(field, None)

    pk = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    icon = serializers.CharField(required=False, read_only=True, allow_null=True)


class InvenTreeMoneySerializer(MoneyField):
    """Custom serializer for 'MoneyField', which ensures that passed values are numerically valid.

    Ref: https://github.com/django-money/django-money/blob/master/djmoney/contrib/django_rest_framework/fields.py
    """

    def __init__(self, *args, **kwargs):
        """Override default values."""
        kwargs['max_digits'] = kwargs.get('max_digits', 19)
        self.decimal_places = kwargs['decimal_places'] = kwargs.get('decimal_places', 6)
        kwargs['required'] = kwargs.get('required', False)

        super().__init__(*args, **kwargs)

    def to_representation(self, obj):
        """Convert the Money object to a decimal value for representation."""
        val = super().to_representation(obj)

        return float(val)

    def get_value(self, data):
        """Test that the returned amount is a valid Decimal."""
        amount = super(DecimalField, self).get_value(data)

        # Convert an empty string to None
        if len(str(amount).strip()) == 0:
            amount = None

        try:
            if amount is not None and amount is not empty:
                # Convert to a Decimal instance, and round to maximum allowed decimal places
                amount = Decimal(amount)
                amount = round(amount, self.decimal_places)
        except Exception:
            raise ValidationError({self.field_name: [_('Must be a valid number')]})

        currency = data.get(
            get_currency_field_name(self.field_name), self.default_currency
        )

        if (
            currency
            and amount is not None
            and not isinstance(amount, MONEY_CLASSES)
            and amount is not empty
        ):
            return Money(amount, currency)

        try:
            fp_amount = float(amount)
            return fp_amount
        except Exception:
            return amount


@extend_schema_field(serializers.CharField())
class InvenTreeCurrencySerializer(serializers.ChoiceField):
    """Custom serializers for selecting currency option."""

    def __init__(self, *args, **kwargs):
        """Initialize the currency serializer."""
        choices = currency_code_mappings()

        allow_blank = kwargs.get('allow_blank', False) or kwargs.get(
            'allow_null', False
        )

        if allow_blank:
            choices = [('', '---------'), *choices]

        kwargs['choices'] = choices

        if 'default' not in kwargs and 'required' not in kwargs:
            kwargs['default'] = '' if allow_blank else currency_code_default

        if 'label' not in kwargs:
            kwargs['label'] = _('Currency')

        if 'help_text' not in kwargs:
            kwargs['help_text'] = _('Select currency from available options')

        if InvenTree.ready.isGeneratingSchema():
            kwargs['help_text'] = (
                kwargs['help_text']
                + '\n\n'
                + '\n'.join(f'* `{value}` - {label}' for value, label in choices)
                + "\n\nOther valid currencies may be found in the 'CURRENCY_CODES' global setting."
            )

        super().__init__(*args, **kwargs)


class DependentField(serializers.Field):
    """A dependent field can be used to dynamically return child fields based on the value of other fields."""

    child = None

    def __init__(self, *args, depends_on, field_serializer, **kwargs):
        """A dependent field can be used to dynamically return child fields based on the value of other fields.

        Example:
        This example adds two fields. If the client selects integer, an integer field will be shown, but if he
        selects char, an char field will be shown. For any other value, nothing will be shown.

        class TestSerializer(serializers.Serializer):
            select_type = serializers.ChoiceField(choices=[
                ("integer", "Integer"),
                ("char", "Char"),
            ])
            my_field = DependentField(depends_on=["select_type"], field_serializer="get_my_field")

            def get_my_field(self, fields):
                if fields["select_type"] == "integer":
                    return serializers.IntegerField()
                if fields["select_type"] == "char":
                    return serializers.CharField()
        """
        super().__init__(*args, **kwargs)

        self.depends_on = depends_on
        self.field_serializer = field_serializer

    def get_child(self, raise_exception=False):
        """This method tries to extract the child based on the provided data in the request by the client."""
        data = deepcopy(self.context['request'].data)

        def visit_parent(node):
            """Recursively extract the data for the parent field/serializer in reverse."""
            nonlocal data

            if node.parent:
                visit_parent(node.parent)

            # only do for composite fields and stop right before the current field
            if hasattr(node, 'child') and node is not self and isinstance(data, dict):
                data = data.get(node.field_name, None)

        visit_parent(self)

        # ensure that data is a dictionary and that a parent exists
        if not isinstance(data, dict) or self.parent is None:
            return

        # check if the request data contains the dependent fields, otherwise skip getting the child
        for f in self.depends_on:
            if data.get(f, None) is None:
                if (
                    self.parent
                    and (v := getattr(self.parent.fields[f], 'default', None))
                    is not None
                ):
                    data[f] = v
                else:
                    return

        # partially validate the data for options requests that set raise_exception while calling .get_child(...)
        if raise_exception:
            validation_data = {k: v for k, v in data.items() if k in self.depends_on}
            serializer = self.parent.__class__(
                context=self.context, data=validation_data, partial=True
            )
            serializer.is_valid(raise_exception=raise_exception)

        # try to get the field serializer
        field_serializer = getattr(self.parent, self.field_serializer)
        child = field_serializer(data)

        if not child:
            return

        self.child = child
        self.child.bind(field_name='', parent=self)

    def to_internal_value(self, data):
        """This method tries to convert the data to an internal representation based on the defined to_internal_value method on the child."""
        self.get_child()
        if self.child:
            return self.child.run_validation(data)

        return None

    def to_representation(self, value):
        """This method tries to convert the data to representation based on the defined to_representation method on the child."""
        self.get_child()
        if self.child:
            return self.child.to_representation(value)

        return None


class InvenTreeModelSerializer(
    MemoizedRepresentationMixin, serializers.ModelSerializer
):
    """Inherits the standard Django ModelSerializer class, but also ensures that the underlying model class data are checked on validation."""

    # Switch out URLField mapping
    serializer_field_mapping = {
        **serializers.ModelSerializer.serializer_field_mapping,
        models.JSONField: InvenTreeRestJSONField,
        models.URLField: InvenTreeRestURLField,
        InvenTreeURLField: InvenTreeRestURLField,
    }

    def __init__(self, instance=None, data=empty, **kwargs):
        """Custom __init__ routine to ensure that *default* values (as specified in the ORM) are used by the DRF serializers, *if* the values are not provided by the user."""
        # If instance is None, we are creating a new instance
        if instance is None and data is not empty:
            if data is None:
                data = OrderedDict()
            else:
                new_data = OrderedDict()
                new_data.update(data)

                data = new_data

            # Add missing fields which have default values
            ModelClass = self.Meta.model

            fields = model_meta.get_field_info(ModelClass)

            for field_name, field in fields.fields.items():
                """
                Update the field IF (and ONLY IF):

                - The field has a specified default value
                - The field does not already have a value set
                """
                if field.has_default() and field_name not in data:
                    value = field.default

                    # Account for callable functions
                    if callable(value):
                        try:
                            value = value()
                        except Exception:
                            continue

                    data[field_name] = value

        super().__init__(instance, data, **kwargs)

    def get_initial(self):
        """Construct initial data for the serializer.

        Use the 'default' values specified by the django model definition
        """
        initials = super().get_initial().copy()

        # Are we creating a new instance?
        if self.instance is None:
            ModelClass = self.Meta.model

            fields = model_meta.get_field_info(ModelClass)

            for field_name, field in fields.fields.items():
                if field.has_default() and field_name not in initials:
                    value = field.default

                    # Account for callable functions
                    if callable(value):
                        try:
                            value = value()
                        except Exception:
                            continue

                    initials[field_name] = value

        return initials

    def skip_create_fields(self):
        """Return a list of 'fields' which should be skipped for model creation.

        This is used to 'bypass' a shortcoming of the DRF framework,
        which does not allow us to have writeable serializer fields which do not exist on the model.

        Default implementation returns an empty list
        """
        return getattr(self, 'SKIP_CREATE_FIELDS', [])

    def save(self, **kwargs):
        """Catch any django ValidationError thrown at the moment `save` is called, and re-throw as a DRF ValidationError."""
        try:
            super().save(**kwargs)
        except (ValidationError, DjangoValidationError) as exc:
            raise ValidationError(detail=serializers.as_serializer_error(exc))

        return self.instance

    def create(self, validated_data):
        """Custom create method which supports field adjustment."""
        initial_data = validated_data.copy()

        # Remove any fields which do not exist on the model
        for field in self.skip_create_fields():
            initial_data.pop(field, None)

        return super().create(initial_data)

    def update(self, instance, validated_data):
        """Catch any django ValidationError, and re-throw as a DRF ValidationError."""
        try:
            instance = super().update(instance, validated_data)
        except (ValidationError, DjangoValidationError) as exc:
            raise ValidationError(detail=serializers.as_serializer_error(exc))

        return instance

    def run_validation(self, data=empty):
        """Perform serializer validation.

        In addition to running validators on the serializer fields,
        this class ensures that the underlying model is also validated.
        """
        # Run any native validation checks first (may raise a ValidationError)
        data = super().run_validation(data)

        if not hasattr(self, 'instance') or self.instance is None:
            # No instance exists (we are creating a new one)

            initial_data = data.copy()

            for field in self.skip_create_fields():
                # Remove any fields we do not wish to provide to the model
                initial_data.pop(field, None)

            # Create a (RAM only) instance for extra testing
            instance = self.Meta.model(**initial_data)
        else:
            # Instance already exists (we are updating!)
            instance = self.instance

            # Update instance fields
            for attr, value in data.items():
                try:
                    setattr(instance, attr, value)
                except (ValidationError, DjangoValidationError) as exc:
                    raise ValidationError(detail=serializers.as_serializer_error(exc))

        # Run a 'full_clean' on the model.
        # Note that by default, DRF does *not* perform full model validation!
        try:
            instance.full_clean()
        except (ValidationError, DjangoValidationError) as exc:
            if hasattr(exc, 'message_dict'):
                data = {**exc.message_dict}
            elif hasattr(exc, 'message'):
                data = {'non_field_errors': [str(exc.message)]}
            else:
                data = {'non_field_errors': [str(exc)]}

            # Change '__all__' key (django style) to 'non_field_errors' (DRF style)
            if hasattr(data, '__all__'):
                data['non_field_errors'] = data.pop('__all__')

            raise ValidationError(data)

        return data


class InvenTreeTaggitSerializer(TaggitSerializer):
    """Updated from https://github.com/glemmaPaul/django-taggit-serializer."""

    def update(self, instance, validated_data):
        """Overridden update method to re-add the tagmanager."""
        to_be_tagged, validated_data = self._pop_tags(validated_data)

        tag_object = super().update(instance, validated_data)

        for key in to_be_tagged:
            # re-add the tagmanager
            new_tagobject = tag_object.__class__.objects.get(id=tag_object.id)
            setattr(tag_object, key, getattr(new_tagobject, key))

        return self._save_tags(tag_object, to_be_tagged)


class InvenTreeAttachmentSerializerField(serializers.FileField):
    """Override the DRF native FileField serializer, to remove the leading server path.

    For example, the FileField might supply something like:

    http://127.0.0.1:8000/media/foo/bar.jpg

    Whereas we wish to return:

    /media/foo/bar.jpg

    If the server process is serving the data at 127.0.0.1,
    but a proxy service (e.g. nginx) is then providing DNS lookup to the outside world,
    then an attachment which prefixes the "address" of the internal server
    will not be accessible from the outside world.
    """

    def to_representation(self, value):
        """To json-serializable type."""
        if not value:
            return None

        return get_media_url(str(value))


class InvenTreeThumbnailField(serializers.CharField):
    """Read-only field which renders the thumbnail URL for a model instance.

    The instance must implement get_thumbnail_url() (e.g. InvenTreeImageMixin).

    Note: This is more efficient than CharField(source='get_thumbnail_url'),
    as DRF inspects the signature of a callable source for every serialized row.
    """

    def __init__(self, **kwargs):
        """Initialize the field as read-only, sourced from the instance itself."""
        kwargs['source'] = '*'
        kwargs['read_only'] = True
        super().__init__(**kwargs)

    def to_representation(self, value):
        """Return the thumbnail URL for the provided instance."""
        return value.get_thumbnail_url()


class InvenTreeImageSerializerField(serializers.ImageField):
    """Custom image serializer.

    On upload, validate that the file is a valid image file
    """

    def to_representation(self, value):
        """To json-serializable type."""
        if not value:
            return None

        return get_media_url(str(value))


class InvenTreeDecimalField(serializers.FloatField):
    """Custom serializer for decimal fields.

    Solves the following issues:
    - The normal DRF DecimalField renders values with trailing zeros
    - Using a FloatField can result in rounding issues: https://code.djangoproject.com/ticket/30290
    """

    def to_internal_value(self, data):
        """Convert to python type."""
        if data in [None, '']:
            if self.allow_null:
                return None
            raise serializers.ValidationError(_('This field may not be null.'))

        # Convert the value to a string, and then a decimal
        try:
            return Decimal(str(data))
        except Exception:
            raise serializers.ValidationError(_('Invalid value'))


class CustomStatusSerializerMixin(serializers.Serializer):
    """Serializer mixin for models that support custom status values.

    Provides a `status_text` SerializerMethodField that resolves custom
    status labels with a single database query per model per serializer
    context (i.e. one query for a whole list page) rather than one query per
    object (N+1).
    """

    status_text = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_status_text(self, instance) -> Optional[str]:
        """Return the human-readable status text for the instance.

        Uses a per-context cache keyed by model name so that all objects in a
        single serialization pass share one DB hit for custom label lookup.

        During write operations DRF may call to_representation on the raw
        validated_data dict rather than a model instance (e.g. when building
        response headers).  Return None in that case — the response body is
        always produced from a real instance via a separate serializer call.
        """
        if not hasattr(instance, 'get_custom_status'):
            return None

        custom_key = instance.get_custom_status()

        if custom_key is None:
            return instance.status_class.label(instance.get_status())

        model_name = instance._meta.model_name
        cache_key = f'_custom_status_labels_{model_name}'

        # Cache a dict of custom status labels for this model, if not already cached
        if cache_key not in self.context:
            from common.models import InvenTreeCustomUserStateModel

            self.context[cache_key] = {
                obj.key: obj.label
                for obj in InvenTreeCustomUserStateModel.objects.filter(
                    model__model=model_name
                )
            }

        return self.context[cache_key].get(
            custom_key, instance.status_class.label(instance.get_status())
        )


class ContentTypeField(serializers.ChoiceField):
    """Serializer field which represents a ContentType as 'app_label.model_name'.

    This field converts a ContentType instance to a string representation in the format 'app_label.model_name' during serialization, and vice versa during deserialization.

    Additionally, a "mixin_class" can be supplied to the field, which will restrict the valid content types to only those models which inherit from the specified mixin.
    """

    mixin_class = None

    def __init__(self, *args, mixin_class=None, **kwargs):
        """Initialize the ContentTypeField.

        Args:
            mixin_class: Optional mixin class to restrict valid content types.
        """
        from InvenTree.cache import get_cached_content_types

        self.mixin_class = mixin_class

        # Override the 'choices' field, to limit to the appropriate models
        if self.mixin_class is not None:
            models = getModelsWithMixin(self.mixin_class)

            kwargs['choices'] = [
                (
                    f'{model._meta.app_label}.{model._meta.model_name}',
                    model._meta.verbose_name,
                )
                for model in models
            ]
        else:
            content_types = get_cached_content_types()

            kwargs['choices'] = [
                (f'{ct.app_label}.{ct.model}', str(ct)) for ct in content_types
            ]

        if kwargs.get('allow_null') or kwargs.get('allow_blank'):
            kwargs['choices'] = [('', '---------'), *kwargs['choices']]

        super().__init__(*args, **kwargs)

    def to_representation(self, value):
        """Convert ContentType instance to string representation."""
        return f'{value.app_label}.{value.model}'

    def to_internal_value(self, data):
        """Convert string representation back to ContentType instance."""
        content_type = None

        if data in ['', None]:
            return None

        # First, try to resolve the content type via direct pk value
        try:
            content_type_id = int(data)
            content_type = ContentType.objects.get_for_id(content_type_id)
        except (ValueError, ContentType.DoesNotExist):
            content_type = None

        try:
            if len(data.split('.')) == 2:
                app_label, model = data.split('.')
                content_types = ContentType.objects.filter(
                    app_label=app_label, model=model
                )

                if content_types.count() == 1:
                    # Try exact match first
                    content_type = content_types.first()
            else:
                # Try lookup just on model name
                content_types = ContentType.objects.filter(model=data)
                if content_types.exists() and content_types.count() == 1:
                    content_type = content_types.first()

        except Exception:
            raise ValidationError(_('Invalid content type format'))

        if content_type is None:
            raise ValidationError(_('Content type not found'))

        if self.mixin_class is not None:
            model_class = content_type.model_class()
            if not issubclass(model_class, self.mixin_class):
                raise ValidationError(
                    _('Content type does not match required mixin class')
                )

        return content_type


class SkipUniqueParametersField(serializers.BooleanField):
    """Option to skip 'unique' parameters, for any operation which copies parameters.

    If not set, the operation is blocked if there are any 'unique' parameters to copy.
    """

    def __init__(self, **kwargs):
        """Provide default options for this field."""
        kwargs.setdefault('default', False)
        kwargs.setdefault('required', False)
        kwargs.setdefault('label', _('Skip Unique Parameters'))
        kwargs.setdefault(
            'help_text',
            _('Continue without copying any parameters which must be unique'),
        )

        super().__init__(**kwargs)


class DuplicateOptionsSerializer(serializers.Serializer):
    """Generic serializer for specifying copy options when duplicating a model instance.

    Builds its fields dynamically at instantiation time so the same class can be
    reused for any model without subclassing.
    """

    # Special 'shortcut' fields which are used for multiple models
    DEFAULT_FIELDS = [
        (
            'copy_parameters',
            _('Copy Parameters'),
            _('Copy parameters from the original item'),
        ),
        ('copy_notes', _('Copy Notes'), _('Copy notes from the original item')),
        ('copy_lines', _('Copy Lines'), _('Copy line items from the original order')),
        (
            'copy_extra_lines',
            _('Copy Extra Lines'),
            _('Copy extra line items from the original order'),
        ),
    ]

    def __init__(
        self,
        queryset: QuerySet,
        *args,
        copy_fields: Optional[list[dict]] = None,
        **kwargs,
    ):
        """Initialise the serializer and dynamically attach fields.

        Arguments:
            queryset: Queryset used for the `original` PrimaryKeyRelatedField.
            copy_fields: Optional list of dicts, each describing one boolean copy toggle.
                Keys:
                    name: (str, required)
                    label: (str, optional)
                    help_text: (str, optional)
                    default: (bool, optional, default True)
        """
        # Enforce certain properties onto this serializer
        kwargs['label'] = kwargs.get('label', _('Duplication Options'))
        kwargs['help_text'] = kwargs.get(
            'help_text', _('Specify options for duplicating this item')
        )
        kwargs['required'] = False
        kwargs['write_only'] = True

        copy_fields = copy_fields or []
        copy_field_names = [spec['name'] for spec in copy_fields]

        # Apply "default" fields
        for name, label, help_text in self.DEFAULT_FIELDS:
            popped_value = kwargs.pop(name, False)

            if name in copy_field_names:
                # Manually supplied field, continue
                continue

            if popped_value:
                copy_fields.append({
                    'name': name,
                    'label': label,
                    'help_text': help_text,
                    'default': True,
                })

        super().__init__(*args, **kwargs)

        # Re-class the instance with a model-specific subclass,
        # so that each model generates a unique schema component name
        if self.__class__ is DuplicateOptionsSerializer:
            self.__class__ = type(
                f'{queryset.model.__name__}DuplicateOptionsSerializer',
                (DuplicateOptionsSerializer,),
                {},
            )

        self.fields['original'] = serializers.PrimaryKeyRelatedField(
            queryset=queryset,
            required=True,
            label=_('Original'),
            help_text=_('Select instance to duplicate'),
        )

        for spec in copy_fields or []:
            self.fields[spec['name']] = serializers.BooleanField(
                required=False,
                default=spec.get('default', True),
                label=spec.get('label', spec['name']),
                help_text=spec.get('help_text', ''),
            )

        if 'copy_parameters' in self.fields:
            self.fields['skip_unique_parameters'] = SkipUniqueParametersField()

    def validate(self, attrs):
        """Check that the selected options are valid for the original instance."""
        attrs = super().validate(attrs)

        # Parameters with a uniqueness requirement cannot be duplicated
        if attrs.get('copy_parameters') and not attrs.get('skip_unique_parameters'):
            original = attrs['original']
            original.check_parameters_copyable([original])

        return attrs


def apply_duplicate_copy_options(
    instance, duplicate: dict, original, **copy_defaults: bool
) -> None:
    """Apply the standard 'copy_<x>' duplicate-options onto a newly duplicated instance.

    Many serializers which support duplication (Part/Company/ManufacturerPart/SupplierPart/
    Build/PurchaseOrder/SalesOrder/ReturnOrder/TransferOrder/SalesOrderShipment) expose a set
    of 'copy_<x>' boolean flags (e.g. copy_notes, copy_parameters) which each map onto an
    identically-named `instance.copy_<x>_from(original)` method. This is the shared dispatch
    for that convention, so adding a new flag - e.g. a future copy_attachments, once
    InvenTreeAttachmentMixin grows a copy_attachments_from() method - is a one-line addition
    at each call site rather than a new copy-pasted `if duplicate.get(...): instance.copy_..._
    from(...)` block. Any duplicate flag whose target method doesn't follow the
    copy_<x>_from() naming convention (e.g. Part's copy_bom/copy_image/copy_tests, or
    StockItem's copy_tests) must still be handled separately by the caller.

    Arguments:
        instance: The newly created instance to copy data onto
        duplicate: The validated 'duplicate' options dict - callers are expected to have
            already checked `if duplicate:` before calling this (and extracted `original`
            from it), since they still need both to handle their own additional flags
        original: The source instance to copy data from
        **copy_defaults: One kwarg per 'copy_<x>' flag to apply, e.g.
            `copy_notes=True, copy_parameters=True` - the kwarg's value is the default used
            if that flag isn't present in `duplicate`
    """
    for flag, default in copy_defaults.items():
        if duplicate.get(flag, default):
            kwargs = {}

            if flag == 'copy_parameters':
                kwargs['skip_unique_parameters'] = duplicate.get(
                    'skip_unique_parameters', False
                )

            getattr(instance, f'{flag}_from')(original, **kwargs)
