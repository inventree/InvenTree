"""Main JSON interface views."""

import collections
import json
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.http import HttpRequest, HttpResponsePermanentRedirect, JsonResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_exempt
from django.views.generic.base import RedirectView

import structlog
from django_q.models import OrmQ
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import permissions, serializers, viewsets
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.generics import GenericAPIView
from rest_framework.request import clone_request
from rest_framework.response import Response
from rest_framework.serializers import ValidationError
from rest_framework.views import APIView

import InvenTree.config
import InvenTree.filters
import InvenTree.permissions
import InvenTree.version
from audit.helpers import write_batched
from common.locales import RegionalLocaleInfo, get_regional_locale_info
from common.settings import get_global_setting
from generic.models.modelmixins import InvenTreeMetadataMixin
from generic.search import get_search_filters, get_search_providers
from InvenTree import helpers, ready
from InvenTree.auth_overrides import registration_enabled
from InvenTree.mixins import ListCreateAPI
from InvenTree.proof import calculate_proof
from InvenTree.tasks import batch_offload_tasks
from plugin.base.event.events import batch_events
from plugin.serializers import MetadataSerializer
from users.permissions import check_user_permission, prefetch_rule_sets

from .helpers import plugins_info, str2bool
from .helpers_email import is_email_configured
from .mixins import ListAPI, RetrieveUpdateAPI, ensure_dict
from .status import check_system_health, is_worker_running
from .version import inventreeApiText

logger = structlog.get_logger('inventree')


def read_license_file(path: Path) -> list:
    """Extract license information from the provided file.

    Arguments:
        path: Path to the license file

    Returns: A list of items containing the license information
    """
    # Check if the file exists
    if not path.exists():
        logger.error("License file not found at '%s'", path)
        return []

    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception as e:
        logger.exception("Failed to parse license file '%s': %s", path, e)
        return []

    output = []
    names = set()

    # Ensure we do not have any duplicate 'name' values in the list
    for entry in data:
        name = None
        for key in entry:
            if key.lower() == 'name':
                name = entry[key]
                break

        if name is None or name in names:
            continue

        names.add(name)
        output.append({key.lower(): value for key, value in entry.items()})

    return sorted(output, key=lambda x: x.get('name', '').lower())


class LicenseViewSerializer(serializers.Serializer):
    """Serializer for license information."""

    backend = serializers.ListField(help_text='Backend licenses texts', read_only=True)
    frontend = serializers.ListField(
        help_text='Frontend licenses texts', read_only=True
    )


class LicenseView(APIView):
    """Simple JSON endpoint for InvenTree license information."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]

    @extend_schema(responses={200: OpenApiResponse(response=LicenseViewSerializer)})
    def get(self, request, *args, **kwargs):
        """Return information about the InvenTree server."""
        backend = InvenTree.config.get_base_dir().joinpath('InvenTree', 'licenses.txt')
        frontend = InvenTree.config.get_base_dir().joinpath(
            'web/static/web/.vite/dependencies.json'
        )
        return JsonResponse({
            'backend': read_license_file(backend),
            'frontend': read_license_file(frontend),
        })


class VersionViewSerializer(serializers.Serializer):
    """Serializer for a single version."""

    class VersionSerializer(serializers.Serializer):
        """Serializer for server version."""

        server = serializers.CharField()
        api = serializers.IntegerField()
        commit_hash = serializers.CharField()
        commit_date = serializers.CharField()
        commit_branch = serializers.CharField(allow_null=True)
        python = serializers.CharField()
        django = serializers.CharField()

    class LinkSerializer(serializers.Serializer):
        """Serializer for all possible links."""

        doc = serializers.URLField()
        code = serializers.URLField()
        app = serializers.URLField()
        bug = serializers.URLField()

    dev = serializers.BooleanField()
    up_to_date = serializers.BooleanField()
    version = VersionSerializer()
    links = LinkSerializer()


class VersionView(APIView):
    """Simple JSON endpoint for InvenTree version information."""

    permission_classes = [InvenTree.permissions.IsAdminOrAdminScope]

    @extend_schema(responses={200: OpenApiResponse(response=VersionViewSerializer)})
    def get(self, request, *args, **kwargs):
        """Return information about the InvenTree server."""
        return JsonResponse({
            'dev': InvenTree.version.isInvenTreeDevelopmentVersion(),
            'up_to_date': InvenTree.version.isInvenTreeUpToDate(),
            'version': {
                'server': InvenTree.version.inventreeVersion(),
                'api': InvenTree.version.inventreeApiVersion(),
                'commit_hash': InvenTree.version.inventreeCommitHash(),
                'commit_date': InvenTree.version.inventreeCommitDate(),
                'commit_branch': InvenTree.version.inventreeBranch(),
                'python': InvenTree.version.inventreePythonVersion(),
                'django': InvenTree.version.inventreeDjangoVersion(),
            },
            'links': {
                'doc': InvenTree.version.inventreeDocUrl(),
                'code': InvenTree.version.inventreeGithubUrl(),
                'app': InvenTree.version.inventreeAppUrl(),
                'bug': f'{InvenTree.version.inventreeGithubUrl()}issues',
            },
        })


class VersionInformationSerializer(serializers.Serializer):
    """Serializer for a single version."""

    version = serializers.CharField()
    date = serializers.DateField()
    gh = serializers.CharField(allow_null=True)
    text = serializers.ListField(child=serializers.CharField())
    latest = serializers.BooleanField()

    class Meta:
        """Meta class for VersionInformationSerializer."""

        fields = '__all__'


@extend_schema(
    parameters=[
        OpenApiParameter(
            name='versions',
            type=int,
            description='Number of versions to return.',
            default=10,
        ),
        OpenApiParameter(
            name='start_version',
            type=int,
            description='First version to report. Defaults to return the latest {versions} versions.',
        ),
    ]
)
class VersionTextView(ListAPI):
    """Simple JSON endpoint for InvenTree version text."""

    serializer_class = VersionInformationSerializer

    permission_classes = [InvenTree.permissions.IsAdminOrAdminScope]

    # Specifically disable pagination for this view
    pagination_class = None

    def list(self, request, *args, **kwargs):
        """Return information about the InvenTree server."""
        versions = request.query_params.get('versions')
        start_version = request.query_params.get('start_version')

        api_kwargs = {}
        if versions is not None:
            api_kwargs['versions'] = int(versions)
        if start_version is not None:
            api_kwargs['start_version'] = int(start_version)

        version_data = inventreeApiText(**api_kwargs)
        return JsonResponse(list(version_data.values()), safe=False)


class InfoApiSerializer(serializers.Serializer):
    """InvenTree server information - some information might be blanked if called without elevated credentials."""

    class SettingsSerializer(serializers.Serializer):
        """Serializer for InfoApiSerializer."""

        sso_enabled = serializers.BooleanField()
        sso_registration = serializers.BooleanField()
        registration_enabled = serializers.BooleanField()
        password_forgotten_enabled = serializers.BooleanField()

    class CustomizeSerializer(serializers.Serializer):
        """Serializer for customize field."""

        logo = serializers.CharField()
        splash = serializers.CharField()
        login_message = serializers.CharField(allow_null=True)
        navbar_message = serializers.CharField(allow_null=True)
        disable_theme_storage = serializers.BooleanField(default=False)

    server = serializers.CharField(read_only=True)
    id = serializers.CharField(read_only=True, allow_null=True)
    link = serializers.CharField(
        read_only=True, allow_null=True, help_text='Temporary identity proof'
    )
    version = serializers.CharField(read_only=True)
    instance = serializers.CharField(read_only=True)
    apiVersion = serializers.IntegerField(read_only=True)  # noqa: N815
    worker_running = serializers.BooleanField(read_only=True)
    worker_count = serializers.IntegerField(read_only=True)
    worker_pending_tasks = serializers.IntegerField(read_only=True)
    plugins_enabled = serializers.BooleanField(read_only=True)
    plugins_install_disabled = serializers.BooleanField(read_only=True)
    active_plugins = serializers.JSONField(read_only=True)
    email_configured = serializers.BooleanField(read_only=True)
    debug_mode = serializers.BooleanField(read_only=True)
    docker_mode = serializers.BooleanField(read_only=True)
    default_locale = serializers.CharField(read_only=True)
    default_regional_locale = serializers.CharField(read_only=True)
    regional_locale_info = serializers.SerializerMethodField()

    customize = CustomizeSerializer(read_only=True)
    system_health = serializers.BooleanField(read_only=True)
    database = serializers.CharField(read_only=True)
    platform = serializers.CharField(read_only=True)
    installer = serializers.CharField(read_only=True)
    target = serializers.CharField(read_only=True, allow_null=True)
    django_admin = serializers.CharField(read_only=True)
    settings = SettingsSerializer(read_only=True, many=False)
    """System state details that are mainly for warning purposes and do not require a hard API contract."""
    system_state = serializers.JSONField(read_only=True)

    def get_regional_locale_info(self, obj) -> RegionalLocaleInfo:
        """Return calendar conventions for the default regional locale."""
        return obj['regional_locale_info']


class InfoView(APIView):
    """JSON endpoint for InvenTree server information.

    Use to confirm that the server is running, etc.
    """

    permission_classes = [InvenTree.permissions.AllowAnyOrReadScope]

    def worker_pending_tasks(self):
        """Return the current number of outstanding background tasks."""
        return OrmQ.objects.count()

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='link_nonce',
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description='Nonce for short-term identity proof',
            )
        ],
        responses={
            200: OpenApiResponse(
                response=InfoApiSerializer, description='InvenTree server information'
            )
        },
    )
    def get(self, request, *args, **kwargs):
        """Serve current server information."""
        is_staff = request.user.is_staff
        if not is_staff and request.user.is_anonymous:
            # Might be Token auth - check if so
            is_staff = self.check_auth_header(request)

        locale_info = get_regional_locale_info()
        data = {
            'server': 'InvenTree',
            'id': InvenTree.version.inventree_identifier(),
            'version': InvenTree.version.inventreeVersion(),
            'instance': InvenTree.version.inventreeInstanceName(),
            'apiVersion': InvenTree.version.inventreeApiVersion(),
            'worker_running': is_worker_running(),
            'worker_count': settings.Q_CLUSTER['workers'],
            'worker_pending_tasks': self.worker_pending_tasks(),
            'plugins_enabled': settings.PLUGINS_ENABLED,
            'plugins_install_disabled': settings.PLUGINS_INSTALL_DISABLED,
            'email_configured': is_email_configured(),
            'debug_mode': settings.DEBUG,
            'docker_mode': settings.DOCKER,
            'default_locale': settings.LANGUAGE_CODE,
            'default_regional_locale': locale_info['code'],
            'regional_locale_info': locale_info,
            'customize': {
                'logo': helpers.getLogoImage(),
                'splash': helpers.getSplashScreen(),
                'login_message': helpers.getCustomOption('login_message'),
                'navbar_message': helpers.getCustomOption('navbar_message'),
                'disable_theme_storage': str2bool(
                    helpers.getCustomOption('disable_theme_storage')
                ),
            },
            'active_plugins': plugins_info(),
            # Following fields are only available to staff users
            'system_health': check_system_health() if is_staff else None,
            'database': InvenTree.version.inventreeDatabase() if is_staff else None,
            'platform': InvenTree.version.inventreePlatform() if is_staff else None,
            'installer': InvenTree.config.inventreeInstaller() if is_staff else None,
            'target': InvenTree.version.inventreeTarget() if is_staff else None,
            'django_admin': settings.INVENTREE_ADMIN_URL
            if (is_staff and settings.INVENTREE_ADMIN_ENABLED)
            else None,
            'settings': {
                'sso_enabled': get_global_setting('LOGIN_ENABLE_SSO'),
                'sso_registration': registration_enabled('LOGIN_ENABLE_SSO_REG'),
                'registration_enabled': registration_enabled('LOGIN_ENABLE_REG'),
                'password_forgotten_enabled': get_global_setting(
                    'LOGIN_ENABLE_PWD_FORGOT'
                ),
            },
            'system_state': {
                'cors_allow_all': settings.CORS_ALLOW_ALL_ORIGINS,
                'basic_auth_enabled': settings.BASIC_AUTH_ENABLED if is_staff else None,
            },
        }
        if nonce := request.query_params.get('link_nonce'):
            data['link'] = calculate_proof(nonce)

        return JsonResponse(data)

    def check_auth_header(self, request):
        """Check if user is authenticated via a token in the header."""
        from InvenTree.middleware import get_token_from_request
        from users.authentication import validate_api_token

        if token := get_token_from_request(request):
            # Check if the token is valid and the user is a staff member
            try:
                return validate_api_token(token).user.is_staff
            except AuthenticationFailed:
                pass

        return False


class NotFoundView(APIView):
    """Simple JSON view when accessing an invalid API view."""

    permission_classes = [
        permissions.IsAuthenticated,
        InvenTree.permissions.AllowAnyOrReadScope,
    ]

    def not_found(self, request):
        """Return a 404 error."""
        return JsonResponse(
            {
                'detail': _('API endpoint not found'),
                'url': request.build_absolute_uri(),
            },
            status=404,
        )

    def options(self, request, *args, **kwargs):
        """Return 404."""
        return self.not_found(request)

    @extend_schema(exclude=True)
    def get(self, request, *args, **kwargs):
        """Return 404."""
        return self.not_found(request)

    @extend_schema(exclude=True)
    def post(self, request, *args, **kwargs):
        """Return 404."""
        return self.not_found(request)

    @extend_schema(exclude=True)
    def patch(self, request, *args, **kwargs):
        """Return 404."""
        return self.not_found(request)

    @extend_schema(exclude=True)
    def put(self, request, *args, **kwargs):
        """Return 404."""
        return self.not_found(request)

    @extend_schema(exclude=True)
    def delete(self, request, *args, **kwargs):
        """Return 404."""
        return self.not_found(request)


class BulkRequestSerializer(serializers.Serializer):
    """Parameters for selecting items for bulk operations."""

    items = serializers.ListField(
        label='A list of primary key values',
        child=serializers.IntegerField(),
        required=False,
    )

    filters = serializers.DictField(
        label='A dictionary of filter values', required=False
    )


class BulkOperationMixin:
    """Mixin class for handling bulk data operations.

    Bulk operations are implemented for two major reasons:
    - Speed (single API call vs multiple API calls)
    - Atomicity (guaranteed that either *all* items are updated, or *none*)
    """

    def get_bulk_queryset(self, request):
        """Return a queryset based on the selection made in the request.

        Selection can be made by providing a list of primary key values,
        which will be used to filter the queryset.
        """
        ensure_dict(request.data)

        items = request.data.pop('items', None)
        all_filter = request.GET.get('all', None)

        # Return the base queryset for this model
        queryset = self.get_queryset()

        if not items and all_filter is None:
            raise ValidationError({
                'non_field_errors': _(
                    'List of items must be provided for bulk operation'
                )
            })

        if items:
            if type(items) is not list:
                raise ValidationError({
                    'non_field_errors': _('Items must be provided as a list')
                })

            # Filter by primary key
            try:
                queryset = queryset.filter(pk__in=items)
            except Exception:
                raise ValidationError({
                    'non_field_errors': _('Invalid items list provided')
                })

        if all_filter and not helpers.str2bool(all_filter):
            raise ValidationError({
                'non_field_errors': _('All filter must only be used with true')
            })

        if queryset.count() == 0:
            raise ValidationError({
                'non_field_errors': _('No items match the provided criteria')
            })

        return queryset


class BulkCreateMixin:
    """Mixin class for enabling 'bulk create' operations for various models.

    Bulk create allows for multiple items to be created in a single API query,
    rather than using multiple API calls to same endpoint.
    """

    def create(self, request, *args, **kwargs):
        """Perform a POST operation against this list endpoint."""
        data = request.data

        if isinstance(data, list):
            created_items = []
            errors = []
            has_errors = False

            # If data is a list, we assume it is a bulk create request
            if len(data) == 0:
                raise ValidationError({'non_field_errors': _('No data provided')})

            for item in data:
                ensure_dict(item)

            # validate unique together fields
            if unique_create_fields := getattr(self, 'unique_create_fields', None):
                existing = collections.defaultdict(list)
                for idx, item in enumerate(data):
                    # Items with missing fields are rejected by the serializer below
                    if not isinstance(item, dict) or any(
                        field not in item for field in unique_create_fields
                    ):
                        continue

                    key = tuple(item[v] for v in list(unique_create_fields))
                    existing[key].append(idx)

                unique_errors = [[] for _ in range(len(data))]
                has_unique_errors = False
                for item in existing.values():
                    if len(item) > 1:
                        has_unique_errors = True
                        error = {}
                        for field_name in unique_create_fields:
                            error[field_name] = [_('This field must be unique.')]
                        for idx in item:
                            unique_errors[idx] = error
                if has_unique_errors:
                    raise ValidationError(unique_errors)

            with (
                transaction.atomic(),
                batch_events(),
                batch_offload_tasks(),
                write_batched(),
            ):
                for item in data:
                    serializer = self.get_serializer(data=item)
                    if serializer.is_valid():
                        self.perform_create(serializer)
                        created_items.append(serializer.data)
                        errors.append([])
                    else:
                        errors.append(serializer.errors)
                        has_errors = True

                if has_errors:
                    raise ValidationError(errors)

            return Response(created_items, status=201)

        return super().create(request, *args, **kwargs)


class BulkUpdateMixin(BulkOperationMixin):
    """Mixin class for enabling 'bulk update' operations for various models.

    Bulk update allows for multiple items to be updated in a single API query,
    rather than using multiple API calls to the various detail endpoints.

    Each instance is validated and saved individually, so that any custom save methods are triggered.
    """

    BULK_ID_FIELD: str = 'pk'

    def validate_update(self, queryset, request) -> None:
        """Perform validation right before updating.

        Arguments:
            queryset: The queryset to be updated
            request: The request object

        Returns:
            None

        Raises:
            ValidationError: If the update should not proceed
        """
        # Default implementation does nothing

    def filter_update_queryset(self, queryset, request):
        """Provide custom filtering for the queryset *before* it is updated.

        The default implementation does nothing, just returns the queryset.
        """
        return queryset

    def put(self, request, *args, **kwargs):
        """Perform a PUT operation against this list endpoint.

        Simply redirects to the PATCH method.
        """
        return self.patch(request, *args, **kwargs)

    def patch(self, request, *args, **kwargs):
        """Perform a PATCH operation against this list endpoint.

        Note that the typical DRF list endpoint does not support PATCH,
        so this method is provided as a custom implementation.
        """
        queryset = self.get_bulk_queryset(request)
        queryset = self.filter_update_queryset(queryset, request)

        self.validate_update(queryset, request)

        # Perform the update operation
        data = request.data

        # Extract the primary key values up-front:
        # Each instance is re-fetched from the database immediately before it is
        # updated, as saving one instance may alter database state which other
        # instances in the queryset depend on (e.g. MPTT tree structure fields).
        # Saving a stale instance can result in database corruption (and it must
        # be the *instance* that is fresh - refresh_from_db is not sufficient here,
        # as MPTT caches original field values when the instance is loaded).
        pk_values = sorted(queryset.values_list(self.BULK_ID_FIELD, flat=True))

        instance_data = []

        with transaction.atomic(), batch_events(), batch_offload_tasks():
            # Perform object update
            # Note that we do not perform a bulk-update operation here,
            # as we want to trigger any custom post_save methods on the model

            # Run validation first
            for pk in pk_values:
                try:
                    instance = queryset.select_for_update(of=('self',)).get(**{
                        self.BULK_ID_FIELD: pk
                    })
                except ObjectDoesNotExist:
                    raise ValidationError({
                        'non_field_errors': _(
                            'Item no longer matches the provided criteria'
                        )
                    })

                serializer = self.get_serializer(instance, data=data, partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save()

                instance_data.append(serializer.data)

        return Response(
            {'success': 'Updated multiple items', 'items': instance_data}, status=200
        )


class ParameterListMixin:
    """Mixin class which supports filtering against parametric fields."""

    def filter_queryset(self, queryset):
        """Perform filtering against parametric fields."""
        import common.filters

        queryset = super().filter_queryset(queryset)

        # Filter by parametric data
        queryset = common.filters.filter_parametric_data(
            queryset, self.request.query_params
        )

        serializer_class = (
            getattr(self, 'serializer_class', None) or self.get_serializer_class()
        )
        model_class = getattr(getattr(serializer_class, 'Meta', None), 'model', None)

        # Apply ordering based on query parameter
        if model_class is not None:
            ordering = (
                self.request.query_params.get('ordering', None)
                if hasattr(self, 'request')
                else {}
            )
            queryset = common.filters.order_by_parameter(
                queryset, model_class, ordering
            )

        return queryset


class CommonBulkDeleteMixin(BulkOperationMixin):
    """Helper for creating bulk delete operation on classic cbv and viewsets."""

    def validate_delete(self, queryset, request) -> None:
        """Perform validation right before deletion.

        Arguments:
            queryset: The queryset to be deleted
            request: The request object

        Returns:
            None

        Raises:
            ValidationError: If the deletion should not proceed
        """
        # Default implementation does nothing

    def filter_delete_queryset(self, queryset, request):
        """Provide custom filtering for the queryset *before* it is deleted.

        The default implementation does nothing, just returns the queryset.
        """
        return queryset

    @extend_schema(request=BulkRequestSerializer)
    def _delete(self, request, *args, **kwargs):
        """Perform a DELETE operation against this list endpoint.

        Note that the typical DRF list endpoint does not support DELETE,
        so this method is provided as a custom implementation.
        """
        queryset = self.get_bulk_queryset(request)
        queryset = self.filter_delete_queryset(queryset, request)

        self.validate_delete(queryset, request)

        # Keep track of how many items we deleted
        n_deleted = queryset.count()

        with transaction.atomic(), batch_events(), batch_offload_tasks():
            # Perform object deletion
            # Note that we do not perform a bulk-delete operation here,
            # as we want to trigger any custom post_delete methods on the model
            for item in queryset:
                item.delete()

        return Response({'success': f'Deleted {n_deleted} items'}, status=200)


class BulkDeleteMixin(CommonBulkDeleteMixin):
    """Mixin class for enabling 'bulk delete' operations for various models.

    Bulk delete allows for multiple items to be deleted in a single API query,
    rather than using multiple API calls to the various detail endpoints.
    """

    @extend_schema(request=BulkRequestSerializer)
    def delete(self, request, *args, **kwargs):
        """Perform a DELETE operation against this list endpoint.

        Note that the typical DRF list endpoint does not support DELETE,
        so this method is provided as a custom implementation.
        """
        return self._delete(request, *args, **kwargs)


class BulkDeleteViewsetMixin(CommonBulkDeleteMixin, viewsets.GenericViewSet):
    """Mixin class for enabling 'bulk delete' operations for viewsets."""

    @extend_schema(request=BulkRequestSerializer)
    def bulk_delete(self, request, *args, **kwargs):
        """Perform a bulk delete operation.

        Provide either a list of ids (via `items`) or a filter (via `filters`) to select the items to be deleted.

        This action is performed attomically, so either all items will be deleted, or none will be deleted.
        """
        return self._delete(request, *args, **kwargs)


class ListCreateDestroyAPIView(BulkDeleteMixin, ListCreateAPI):
    """Custom API endpoint which provides BulkDelete functionality in addition to List and Create."""


class APISearchViewSerializer(serializers.Serializer):
    """Serializer for the APISearchView."""

    search = serializers.CharField()
    search_regex = serializers.BooleanField(default=False, required=False)
    search_whole = serializers.BooleanField(default=False, required=False)
    search_notes = serializers.BooleanField(default=False, required=False)
    limit = serializers.IntegerField(default=1, required=False)
    offset = serializers.IntegerField(default=0, required=False)


class APISearchView(GenericAPIView):
    """A general-purpose 'search' API endpoint.

    Returns hits against a number of different models simultaneously,
    to consolidate multiple API requests into a single query.

    Is much more efficient and simplifies code!
    """

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    serializer_class = APISearchViewSerializer

    def get_result_types(self):
        """Construct a list of search types we can return."""
        return get_search_providers()

    def get_result_filters(self):
        """Provide extra filtering options for particular search groups."""
        return get_search_filters()

    def post(self, request, *args, **kwargs):
        """Perform search query against available models."""
        data = request.data

        results = {}

        # These parameters are passed through to the individual queries, with optional default values
        pass_through_params = {
            'search': '',
            'search_regex': False,
            'search_whole': False,
            'search_notes': False,
            'limit': 1,
            'offset': 0,
        }

        if 'search' not in data:
            raise ValidationError({'search': 'Search term must be provided'})

        search_filters = self.get_result_filters()

        # Create a clone of the request object to modify
        # Use GET method for the individual list views
        cloned_request = clone_request(request, 'GET')

        # Fetch and cache all groups associated with the current user
        groups = prefetch_rule_sets(request.user)

        for key, cls in self.get_result_types().items():
            # Only return results which are specifically requested
            if key in data:
                params = data[key]

                for k, v in pass_through_params.items():
                    params[k] = request.data.get(k, v)

                # Add in any extra filters for this particular search type
                if key in search_filters:
                    for k, v in search_filters[key].items():
                        params[k] = v

                # Enforce json encoding
                params['format'] = 'json'

                # Ignore if the params are wrong
                if type(params) is not dict:
                    continue

                is_viewset = issubclass(cls, viewsets.GenericViewSet) or issubclass(
                    cls, viewsets.ViewSetMixin
                )
                view = cls if is_viewset else cls()

                # Override regular query params with specific ones for this search request
                cloned_request._request.GET = params
                view.request = cloned_request
                view.format_kwarg = 'format'

                # Check permissions and update results dict with particular query
                model = view.serializer_class.Meta.model

                if not check_user_permission(
                    request.user, model, 'view', groups=groups
                ):
                    results[key] = {
                        'error': _('User does not have permission to view this model')
                    }
                    continue

                try:
                    if is_viewset:
                        # use dummy request to call the list method of the viewset
                        req = HttpRequest()
                        req.method = 'GET'
                        req.user = request.user
                        req.GET = params

                        # Copy META from the original request, so that host/scheme
                        # information is available (e.g. for pagination links).
                        # Strip content-length/type, as this is a synthetic GET
                        # request with no body of its own to parse.
                        req.META = request.META.copy()
                        req.META.pop('CONTENT_LENGTH', None)
                        req.META.pop('CONTENT_TYPE', None)

                        list_method = cls.as_view({'get': 'list'})(req, *args, **kwargs)
                    else:
                        list_method = view.list(request, *args, **kwargs)
                    results[key] = list_method.data
                except Exception as exc:
                    results[key] = {'error': str(exc)}

        return Response(results)


class GenericMetadataView(RetrieveUpdateAPI):
    """Metadata for specific instance; see https://docs.inventree.org/en/stable/plugins/metadata/ for more detail on how metadata works. Most core models support metadata."""

    model = None  # Placeholder for the model class
    serializer_class = MetadataSerializer
    permission_classes = [InvenTree.permissions.ContentTypePermission]

    # Enforce limited range of lookup fields to prevent arbitrary queryset filtering
    ALLOWED_LOOKUP_FIELDS = {'pk', 'key'}

    def get_permission_model(self):
        """Return the 'permission' model associated with this view.

        Raises:
            ValidationError: If the model does not exist, or does not support metadata
        """
        model_name = self.kwargs.get('model', None)

        if model_name is None:
            raise ValidationError(
                "GenericMetadataView called without 'model' URL parameter"
            )  # pragma: no cover

        content_type = ContentType.objects.filter(model=model_name).first()

        # Note: model_class() returns None for a 'stale' content type
        model = content_type.model_class() if content_type else None

        if model is None:
            raise ValidationError(
                f"GenericMetadataView called with invalid model '{model_name}'"
            )

        if not issubclass(model, InvenTreeMetadataMixin):
            raise ValidationError(f"Model '{model_name}' does not support metadata")

        return model

    def get_queryset(self):
        """Return the queryset for this endpoint."""
        model = self.get_permission_model()

        # An allowed lookup field may still not exist on this particular model
        if self.lookup_field != 'pk' and not any(
            field.name == self.lookup_field for field in model._meta.fields
        ):
            raise ValidationError(f"Invalid lookup field '{self.lookup_field}'")

        return model.objects.all()

    def get_serializer(self, *args, **kwargs):
        """Return MetadataSerializer instance."""
        is_gen = ready.isGeneratingSchema()
        # Detect if we are currently generating the OpenAPI schema
        if self.model is None and not is_gen:
            self.model = self.get_permission_model()
        if self.model is None and is_gen:
            # Provide a default model for schema generation
            import users.models

            self.model = users.models.User
        return MetadataSerializer(self.model, *args, **kwargs)

    def dispatch(self, request, *args, **kwargs):
        """Override dispatch to set lookup field dynamically."""
        self.lookup_field = self.kwargs.get('lookup_field', 'pk')
        self.lookup_url_kwarg = (
            'lookup_value' if 'lookup_field' in self.kwargs else 'pk'
        )
        return super().dispatch(request, *args, **kwargs)

    def initial(self, request, *args, **kwargs):
        """Validate the lookup field before any queryset is touched.

        This runs inside APIView's own exception handling (unlike dispatch(),
        which runs before it), and *before* permission checks - so an invalid
        lookup field is rejected without ever executing a query.
        """
        if self.lookup_field not in self.ALLOWED_LOOKUP_FIELDS:
            raise ValidationError(f"Invalid lookup field '{self.lookup_field}'")
        return super().initial(request, *args, **kwargs)


class SimpleGenericMetadataView(GenericMetadataView):
    """Simplified version of GenericMetadataView which always uses 'pk' as the lookup field."""

    def dispatch(self, request, *args, **kwargs):
        """Override dispatch to set lookup field to 'pk'."""
        self.lookup_field = 'pk'
        self.lookup_url_kwarg = None
        return super().dispatch(request, *args, **kwargs)

    @extend_schema(operation_id='metadata_pk_retrieve')
    def get(self, request, *args, **kwargs):
        """Perform a GET request to retrieve metadata for the given object."""
        return super().get(request, *args, **kwargs)

    @extend_schema(operation_id='metadata_pk_update')
    def put(self, request, *args, **kwargs):
        """Perform a PUT request to update metadata for the given object."""
        return super().put(request, *args, **kwargs)

    @extend_schema(operation_id='metadata_pk_partial_update')
    def patch(self, request, *args, **kwargs):
        """Perform a PATCH request to partially update metadata for the given object."""
        return super().patch(request, *args, **kwargs)


class MetadataRedirectView(RedirectView):
    """Redirect to the generic metadata view for a given model."""

    model_name = None  # Placeholder for the model class
    lookup_field = 'pk'
    lookup_field_ref = 'pk'
    permanent = True

    def get_redirect_url(self, *args, **kwargs) -> str | None:
        """Return the redirect URL for this view."""
        _kwargs = {
            'model': self.model_name,
            'lookup_value': self.kwargs.get(self.lookup_field_ref, None),
            'lookup_field': self.lookup_field,
        }
        return reverse('api-generic-metadata', args=args, kwargs=_kwargs)


class HttpResponsePermanentRedirectPreserveMethod(HttpResponsePermanentRedirect):
    """Permanent redirect which preserves the request method and body (HTTP 308).

    Unlike a 301 redirect, clients must not change a POST / PUT / PATCH / DELETE
    request into a GET request when following a 308 redirect.
    """

    status_code = 308


@method_decorator(csrf_exempt, name='dispatch')
class MovedEndpointRedirectView(RedirectView):
    """Redirect requests for an API endpoint which has moved to a new URL.

    - The redirect target is resolved from the named URL pattern of the new endpoint
    - The request method and body are preserved (HTTP 308), so that write operations
      against the old endpoint continue to work
    - Any query parameters are passed through to the new endpoint

    CSRF protection is not applied here, as this view does not perform any action itself.
    The target endpoint applies the usual authentication, permission and CSRF checks.
    """

    query_string = True

    def get(self, request, *args, **kwargs):
        """Return a method-preserving redirect to the new endpoint."""
        url = self.get_redirect_url(*args, **kwargs)
        return HttpResponsePermanentRedirectPreserveMethod(url)

    # All request methods are redirected in the same way
    post = put = patch = delete = options = head = get


def moved_path(route: str, pattern_name: str):
    """Construct a path which redirects from a legacy API endpoint to its new location.

    Arguments:
        route: The legacy URL route (relative to the including URL pattern)
        pattern_name: The name of the URL pattern for the new endpoint

    Note: Any URL kwargs captured by the legacy route are passed to the new URL pattern.
    """
    return path(route, MovedEndpointRedirectView.as_view(pattern_name=pattern_name))


def meta_path(model, lookup_field: str = 'pk', lookup_field_ref: str = 'pk'):
    """Helper function for constructing metadata path for a given model.

    Arguments:
        model: The model class to use
        lookup_field: The lookup field to use (if not 'pk')
        lookup_field_ref: The reference name for the lookup field in the request(if not 'pk')

    Returns:
        A path to the generic metadata view for the given model
    """
    if model is None:
        raise ValidationError(
            "redirect_metadata_view called without 'model' arg"
        )  # pragma: no cover

    return path(
        'metadata/',
        MetadataRedirectView.as_view(
            model_name=model._meta.model_name,
            lookup_field=lookup_field,
            lookup_field_ref=lookup_field_ref,
        ),
    )


class TreeMixin:
    """A mixin class for supporting tree-structured data in the API."""

    # Any API view which inherits from this mixin must define a 'model_class' attribute
    model_class = None

    filter_backends = InvenTree.filters.SEARCH_ORDER_FILTER
    search_fields = ['name', 'description']
    ordering_fields = ['level', 'name', 'subcategories']
    ordering_field_aliases = {'level': ['level', 'name'], 'name': ['name', 'level']}
    ordering = ['level']

    def filter_queryset(self, queryset):
        """Filter the queryset, and provide extra support for tree-structured data."""
        queryset = super().filter_queryset(queryset)

        # If a search term is provided, include all ancestors of matched items in the results
        if self.request.query_params.get('search', '').strip():
            ancestors = self.model_class.objects.get_queryset_ancestors(
                queryset, include_self=True
            )
            queryset = queryset | ancestors

        # If a specific ID is provided to "expand_to", include all ancestors and siblings
        if expand_to := self.request.query_params.get('expand_to'):
            try:
                target = self.model_class.objects.get(pk=int(expand_to))
                target_ancestors = target.get_ancestors(include_self=True)
                queryset = queryset | target_ancestors

                # We also want to include the "sibling" nodes of the expanded item
                siblings = target.get_siblings(include_self=True)
                queryset = queryset | siblings

            except (self.model_class.DoesNotExist, ValueError):
                pass

        return queryset.distinct()
