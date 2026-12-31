"""API serializers for common components."""

from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, OuterRef, Subquery
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

import django_q.models
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from error_report.models import Error
from flags.state import flag_state
from oauth2_provider.generators import generate_client_secret
from oauth2_provider.models import Application
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from taggit.models import Tag

import common.admin_messages
import common.filters
import common.models as common_models
import common.validators
import generic.states.custom
from generic.modelfeatures import get_model_feature_toggle, get_model_features
from generic.models.modelmixins import (
    InvenTreeAttachmentMixin,
    InvenTreeLockableMixin,
    InvenTreeNoteMixin,
    InvenTreeParameterMixin,
)
from importer.registry import register_importer
from InvenTree.apps import DEFAULT_OIDC_APP_ID
from InvenTree.helpers import get_objectreference
from InvenTree.helpers_model import construct_absolute_url
from InvenTree.mixins import DataImportExportSerializerMixin
from InvenTree.serializers import (
    ContentTypeField,
    FilterableSerializerMixin,
    InvenTreeAttachmentSerializerField,
    InvenTreeImageSerializerField,
    InvenTreeModelSerializer,
    InvenTreeTaggitSerializer,
    OptionalField,
)
from plugin import registry as plugin_registry
from users.serializers import OwnerSerializer, UserSerializer


@extend_schema_field(OpenApiTypes.STR)
class SettingsValueField(serializers.Field):
    """Custom serializer field for a settings value."""

    def get_attribute(self, instance):
        """Return the object instance, not the attribute value."""
        return instance

    def to_representation(self, instance: common_models.InvenTreeSetting):
        """Return the value of the setting.

        Protected settings are returned as '***'
        """
        if instance.protected:
            return '***'
        else:
            value = instance.value

            if value is None:
                value = ''

            # Attempt to coerce the value to a native type
            if instance.is_int():
                value = instance.as_int()

            elif instance.is_float():
                value = instance.as_float()

            elif instance.is_bool():
                value = instance.as_bool()

            return value

    def to_internal_value(self, data) -> str:
        """Return the internal value of the setting."""
        if data is None:
            return ''
        else:
            return str(data)


class SettingsSerializer(InvenTreeModelSerializer):
    """Base serializer for a settings object."""

    key = serializers.CharField(read_only=True)

    name = serializers.CharField(read_only=True)

    description = serializers.CharField(read_only=True)

    type = serializers.CharField(source='setting_type', read_only=True)

    choices = serializers.SerializerMethodField()

    def get_choices(self, obj) -> list:
        """Returns the choices available for a given item."""
        results = []

        choices = obj.choices()

        if choices:
            for choice in choices:
                results.append({'value': choice[0], 'display_name': choice[1]})

        return results

    model_name = serializers.CharField(read_only=True, allow_null=True)

    model_filters = serializers.DictField(read_only=True)

    api_url = serializers.CharField(read_only=True, allow_null=True)

    value = SettingsValueField(allow_null=True)

    def validate_value(self, value):
        """Validate the value of the setting."""
        if value is None:
            return ''
        return str(value)

    units = serializers.CharField(read_only=True)

    required = serializers.BooleanField(read_only=True)

    typ = serializers.CharField(read_only=True)

    protected = serializers.BooleanField(
        read_only=True, help_text=_('Indicates if the value of this setting is hidden')
    )

    confirm = serializers.BooleanField(
        read_only=True,
        help_text=_('Indicates if changing this setting requires confirmation'),
    )

    confirm_text = serializers.CharField(read_only=True)

    flags = serializers.ListField(
        child=serializers.CharField(),
        read_only=True,
        help_text=_('Indicating behavior or purpose of setting.'),
    )

    def is_valid(self, *, raise_exception=False):
        """Validate the setting, including confirmation if required."""
        ret = super().is_valid(raise_exception=raise_exception)
        # Check if confirmation was provided if required
        if self.instance.confirm():
            req_data = self.context['request'].data
            if not 'manual_confirm' in req_data or not req_data['manual_confirm']:
                raise serializers.ValidationError({
                    'manual_confirm': _(
                        'This setting requires confirmation before changing. Please confirm the change.'
                    )
                })
        return ret

    def save(self, **kwargs):
        """Save the setting, adding the updated_by field."""
        request = self.context.get('request', None)
        if request is not None and hasattr(request, 'user'):
            kwargs['updated_by'] = request.user
        elif 'updated_by' in kwargs:
            kwargs.pop('updated_by')
        return super().save(**kwargs)


class GlobalSettingsSerializer(SettingsSerializer):
    """Serializer for the InvenTreeSetting model."""

    class Meta:
        """Meta options for GlobalSettingsSerializer."""

        model = common_models.InvenTreeSetting
        fields = [
            'pk',
            'key',
            'value',
            'name',
            'description',
            'type',
            'units',
            'choices',
            'model_name',
            'model_filters',
            'api_url',
            'typ',
            'read_only',
            'protected',
            'confirm',
            'confirm_text',
            'flags',
        ]

    read_only = serializers.SerializerMethodField(
        read_only=True,
        help_text=_(
            'Indicates if the setting is overridden by an environment variable'
        ),
        label=_('Override'),
    )

    def get_read_only(self, obj) -> bool:
        """Return True if the setting 'read_only' (cannot be edited).

        A setting may be "read-only" if:

        - It is overridden by an environment variable.
        """
        from common.settings import global_setting_overrides

        overrides = global_setting_overrides()
        return obj.key in overrides


class UserSettingsSerializer(SettingsSerializer):
    """Serializer for the InvenTreeUserSetting model."""

    class Meta:
        """Meta options for UserSettingsSerializer."""

        model = common_models.InvenTreeUserSetting
        fields = [
            'pk',
            'key',
            'value',
            'name',
            'description',
            'user',
            'type',
            'units',
            'choices',
            'model_name',
            'model_filters',
            'api_url',
            'typ',
            'protected',
            'confirm',
            'confirm_text',
            'flags',
        ]

    user = serializers.PrimaryKeyRelatedField(read_only=True)


class CurrencyExchangeSerializer(serializers.Serializer):
    """Serializer for a Currency Exchange request.

    It's only purpose is describing the results correctly in the API schema right now.
    """

    base_currency = serializers.CharField(read_only=True)
    exchange_rates = serializers.DictField(child=serializers.FloatField())
    updated = serializers.DateTimeField(read_only=True)


class GenericReferencedSettingSerializer(SettingsSerializer):
    """Serializer for a GenericReferencedSetting model.

    Args:
        MODEL: model class for the serializer
        EXTRA_FIELDS: fields that need to be appended to the serializer
            field must also be defined in the custom class
    """

    MODEL = None
    EXTRA_FIELDS = None

    def __init__(self, *args, **kwargs):
        """Init overrides the Meta class to make it dynamic."""

        class CustomMeta:
            """Scaffold for custom Meta class."""

            fields = [
                'pk',
                'key',
                'value',
                'name',
                'description',
                'type',
                'choices',
                'model_name',
                'model_filters',
                'api_url',
                'typ',
                'units',
                'required',
                'protected',
                'confirm',
                'confirm_text',
                'flags',
            ]

        # set Meta class
        self.Meta = CustomMeta
        self.Meta.model = self.MODEL
        # extend the fields
        self.Meta.fields.extend(self.EXTRA_FIELDS)

        # resume operations
        super().__init__(*args, **kwargs)

    def validate_value(self, value):
        """Validate the value of the setting."""
        if value is None:
            return ''
        return str(value)


class NotificationMessageSerializer(InvenTreeModelSerializer):
    """Serializer for the InvenTreeUserSetting model."""

    class Meta:
        """Meta options for NotificationMessageSerializer."""

        model = common_models.NotificationMessage
        fields = [
            'pk',
            'target',
            'source',
            'user',
            'category',
            'name',
            'message',
            'creation',
            'age',
            'age_human',
            'read',
        ]

        read_only_fields = [
            'category',
            'name',
            'message',
            'creation',
            'age',
            'age_human',
        ]

    target = serializers.SerializerMethodField(read_only=True)
    source = serializers.SerializerMethodField(read_only=True)
    user = serializers.PrimaryKeyRelatedField(read_only=True)
    read = serializers.BooleanField()

    def get_target(self, obj) -> dict:
        """Function to resolve generic object reference to target."""
        target = get_objectreference(obj, 'target_content_type', 'target_object_id')

        if target and obj.link:
            target['link'] = obj.link
        elif target and 'link' not in target:
            # Check if object has an absolute_url function
            if hasattr(obj.target_object, 'get_absolute_url'):
                target['link'] = obj.target_object.get_absolute_url()
            else:
                # check if user is staff - link to admin
                request = self.context.get('request')
                if request and request.user and request.user.is_staff:
                    meta = obj.target_object._meta

                    try:
                        target['link'] = construct_absolute_url(
                            reverse(
                                f'admin:{meta.db_table}_change',
                                kwargs={'object_id': obj.target_object_id},
                            )
                        )
                    except Exception:
                        # Do not crash if the reverse lookup fails
                        pass

        return target

    def get_source(self, obj) -> dict:
        """Function to resolve generic object reference to source."""
        return get_objectreference(obj, 'source_content_type', 'source_object_id')


class NewsFeedEntrySerializer(InvenTreeModelSerializer):
    """Serializer for the NewsFeedEntry model."""

    class Meta:
        """Meta options for NewsFeedEntrySerializer."""

        model = common_models.NewsFeedEntry
        fields = [
            'pk',
            'feed_id',
            'title',
            'link',
            'published',
            'author',
            'summary',
            'read',
        ]

    read = serializers.BooleanField()


class ConfigSerializer(serializers.Serializer):
    """Serializer for the InvenTree configuration.

    This is a read-only serializer.
    """

    key = serializers.CharField(read_only=True)
    env_var = serializers.CharField(read_only=True, allow_null=True)
    config_key = serializers.CharField(read_only=True, allow_null=True)
    source = serializers.CharField(read_only=True)
    accessed = serializers.DateTimeField(read_only=True)

    def to_representation(self, instance):
        """Return the configuration data as a dictionary."""
        if not isinstance(instance, str):
            instance = list(instance.keys())[0]

        data = {'key': instance}

        for k, v in self.instance.get(instance, {}).items():
            if k == 'default_value':
                # Skip sensitive default values
                continue
            data[k] = v

        return data


class NotesImageSerializer(InvenTreeModelSerializer):
    """Serializer for the NotesImage model."""

    class Meta:
        """Meta options for NotesImageSerializer."""

        model = common_models.NotesImage
        fields = ['pk', 'image', 'user', 'date', 'note']

        read_only_fields = ['date', 'user']

    image = InvenTreeImageSerializerField(required=True)


@register_importer()
class ProjectCodeSerializer(DataImportExportSerializerMixin, InvenTreeModelSerializer):
    """Serializer for the ProjectCode model."""

    class Meta:
        """Meta options for ProjectCodeSerializer."""

        model = common_models.ProjectCode
        fields = [
            'pk',
            'code',
            'description',
            'active',
            'responsible',
            'responsible_detail',
        ]

    responsible_detail = OwnerSerializer(
        source='responsible', read_only=True, allow_null=True
    )


@register_importer()
class TagSerializer(DataImportExportSerializerMixin, InvenTreeModelSerializer):
    """Serializer for the Tag model."""

    class Meta:
        """Meta options for TagSerializer."""

        model = Tag
        fields = ['pk', 'name', 'slug']
        read_only_fields = ['pk', 'slug']

    def validate(self, data):
        """Slugify the received name to generate the slug."""
        from django.utils.text import slugify

        name = data.get('name', None)

        if name is not None:
            data['slug'] = slugify(name)

        return data


@register_importer()
class CustomStateSerializer(DataImportExportSerializerMixin, InvenTreeModelSerializer):
    """Serializer for the custom state model."""

    class Meta:
        """Meta options for CustomStateSerializer."""

        model = common_models.InvenTreeCustomUserStateModel
        fields = [
            'pk',
            'key',
            'name',
            'label',
            'color',
            'logical_key',
            'model',
            'model_name',
            'reference_status',
        ]

    model_name = serializers.CharField(read_only=True, source='model.name')

    reference_status = serializers.ChoiceField(
        choices=generic.states.custom.state_reference_mappings()
    )


class AdminMessageSerializer(serializers.Serializer):
    """Serializer for a (read-only) staff-facing system message.

    Instances are common.admin_messages.AdminMessage dataclass objects.
    """

    key = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    message = serializers.CharField(read_only=True)
    classifier = serializers.ChoiceField(
        read_only=True,
        choices=[
            (c.value, c.value) for c in common.admin_messages.AdminMessageClassifier
        ],
    )
    code = serializers.CharField(read_only=True, allow_null=True)
    plugin = serializers.CharField(read_only=True, allow_null=True)


class AdminMessageListSerializer(serializers.Serializer):
    """Serializer for the staff-only system messages endpoint."""

    messages = AdminMessageSerializer(many=True, read_only=True)


class FlagSerializer(serializers.Serializer):
    """Serializer for feature flags."""

    key = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    conditions = serializers.ListField(
        child=serializers.DictField(), read_only=True, allow_null=True
    )

    def to_representation(self, instance):
        """Return the configuration data as a dictionary."""
        request = self.context.get('request')
        if not isinstance(instance, str):
            instance = list(instance.keys())[0]
        data = {'key': instance, 'state': flag_state(instance, request=request)}

        if request and request.user.is_superuser:
            data['conditions'] = self.instance.get(instance)

        return data


class ContentTypeSerializer(FilterableSerializerMixin, serializers.ModelSerializer):
    """Serializer for ContentType models."""

    pk = serializers.IntegerField(read_only=True)
    app_label = serializers.CharField(read_only=True)
    model = serializers.CharField(read_only=True)
    app_labeled_name = serializers.CharField(read_only=True)
    is_plugin = serializers.SerializerMethodField('get_is_plugin', read_only=True)

    features = OptionalField(
        serializer_class=serializers.SerializerMethodField,
        serializer_kwargs={'read_only': True},
        default_include=False,
        filter_name='features',
    )

    role = OptionalField(
        serializer_class=serializers.SerializerMethodField,
        serializer_kwargs={'read_only': True},
        default_include=False,
        filter_name='features',
    )

    feature_setting = OptionalField(
        serializer_class=serializers.SerializerMethodField,
        serializer_kwargs={'read_only': True},
        default_include=False,
        filter_name='features',
    )

    class Meta:
        """Meta options for ContentTypeSerializer."""

        model = ContentType
        fields = [
            'pk',
            'app_label',
            'model',
            'app_labeled_name',
            'is_plugin',
            'features',
            'role',
            'feature_setting',
        ]

    def get_is_plugin(self, obj) -> bool:
        """Return True if the model is a plugin model."""
        return obj.app_label in plugin_registry.installed_apps

    def get_features(self, obj) -> list[str]:
        """Return the list of generic features supported by this model type."""
        return get_model_features(obj.model_class())

    def get_role(self, obj) -> str | None:
        """Return the feature-toggled role which owns this model, if any."""
        return get_model_feature_toggle(obj.model_class())[0]

    def get_feature_setting(self, obj) -> str | None:
        """Return the global setting which switches this model's module on/off."""
        return get_model_feature_toggle(obj.model_class())[1]


@register_importer()
class CustomUnitSerializer(DataImportExportSerializerMixin, InvenTreeModelSerializer):
    """DRF serializer for CustomUnit model."""

    class Meta:
        """Meta options for CustomUnitSerializer."""

        model = common_models.CustomUnit
        fields = ['pk', 'name', 'symbol', 'definition']


class AllUnitListResponseSerializer(serializers.Serializer):
    """Serializer for the AllUnitList."""

    class Unit(serializers.Serializer):
        """Serializer for the AllUnitListResponseSerializer."""

        name = serializers.CharField()
        is_alias = serializers.BooleanField()
        compatible_units = serializers.ListField(child=serializers.CharField())
        isdimensionless = serializers.BooleanField()

    default_system = serializers.CharField()
    available_systems = serializers.ListField(child=serializers.CharField())
    available_units = serializers.DictField(child=Unit())


class ErrorMessageSerializer(InvenTreeModelSerializer):
    """DRF serializer for server error messages."""

    class Meta:
        """Metaclass options for ErrorMessageSerializer."""

        model = Error

        fields = ['when', 'info', 'data', 'path', 'pk']

        read_only_fields = ['when', 'info', 'data', 'path', 'pk']


class TaskDetailSerializer(serializers.Serializer):
    """Serializer for a background task detail."""

    task_id = serializers.CharField(read_only=True)
    exists = serializers.BooleanField(read_only=True)
    pending = serializers.BooleanField(read_only=True)
    complete = serializers.BooleanField(read_only=True)
    success = serializers.BooleanField(read_only=True)
    http_status = serializers.IntegerField(read_only=True)

    @classmethod
    def from_task(cls, task_id: str | bool | None) -> 'TaskDetailSerializer':
        """Create a TaskDetailSerializer instance from a django_q Task.

        Arguments:
            task_id: The ID of the task to retrieve details for.

        Returns:
            An instance of TaskDetailSerializer with the task details.

        Notes:
            - If the provided task_id is None, the task has not been run, or has errored out
            - If the provided task_id is a boolean, the task has been run synchronously, and the boolean value indicates success or failure
            - If the provided task_id is a string, the task has been offloaded to the background worker, and the details can be from the database

        """
        from InvenTree.tasks import get_queued_task

        if task_id is None or type(task_id) is bool:
            # If the task_id is a boolean, the task has been run synchronously
            return cls({
                'task_id': '',
                'exists': False,
                'pending': False,
                'complete': task_id is not None,
                'success': False if task_id is None else bool(task_id),
                'http_status': 404 if task_id is None else 200,
            })

        # A non-boolean result indicates that the task has been offloaded to the background worker
        success = django_q.models.Success.objects.filter(id=task_id).first()
        failure = django_q.models.Failure.objects.filter(id=task_id).first()
        task = (
            success
            or failure
            or django_q.models.Task.objects.filter(id=task_id).first()
        )
        queued = False

        exists = bool(success or failure or task)

        if not exists:
            # If the task has not been started yet, it may be present in the queue
            queued = bool(get_queued_task(task_id))

        complete = bool(success) or bool(failure)

        # Determine the http_status code for the task
        # - 200: Task exists and has been completed
        # - 404: Task does not exist
        http_status = 200 if exists or queued else 404

        return cls({
            'task_id': task_id,
            'exists': exists or queued,
            'pending': queued,
            'complete': complete,
            'success': bool(success),
            'http_status': http_status,
        })


class TaskOverviewSerializer(serializers.Serializer):
    """Serializer for background task overview."""

    is_running = serializers.BooleanField(
        label=_('Is Running'),
        help_text='Boolean value to indicate if the background worker process is running.',
        read_only=True,
    )

    pending_tasks = serializers.IntegerField(
        label=_('Pending Tasks'),
        help_text='Number of active background tasks',
        read_only=True,
    )

    scheduled_tasks = serializers.IntegerField(
        label=_('Scheduled Tasks'),
        help_text='Number of scheduled background tasks',
        read_only=True,
    )

    failed_tasks = serializers.IntegerField(
        label=_('Failed Tasks'),
        help_text='Number of failed background tasks',
        read_only=True,
    )


class PendingTaskSerializer(InvenTreeModelSerializer):
    """Serializer for an individual pending task object."""

    class Meta:
        """Metaclass options for the serializer."""

        model = django_q.models.OrmQ
        fields = ['pk', 'key', 'lock', 'task_id', 'name', 'func', 'args', 'kwargs']

    task_id = serializers.CharField(label=_('Task ID'), help_text=_('Unique task ID'))

    lock = serializers.DateTimeField(label=_('Lock'), help_text=_('Lock time'))

    name = serializers.CharField(label=_('Name'), help_text=_('Task name'))

    func = serializers.CharField(label=_('Function'), help_text=_('Function name'))

    args = serializers.CharField(label=_('Arguments'), help_text=_('Task arguments'))

    kwargs = serializers.CharField(
        label=_('Keyword Arguments'), help_text=_('Task keyword arguments')
    )


class ScheduledTaskSerializer(InvenTreeModelSerializer):
    """Serializer for an individual scheduled task object."""

    class Meta:
        """Metaclass options for the serializer."""

        model = django_q.models.Schedule
        fields = [
            'pk',
            'name',
            'func',
            'args',
            'kwargs',
            'schedule_type',
            'repeats',
            'last_run',
            'next_run',
            'success',
            'task',
        ]

    last_run = serializers.DateTimeField()
    success = serializers.BooleanField()

    @staticmethod
    def annotate_queryset(queryset):
        """Add custom annotations to the queryset.

        - last_run: The last time the task was run
        - success: The outcome status of the last run
        """
        task = django_q.models.Task.objects.filter(id=OuterRef('task'))

        queryset = queryset.annotate(
            last_run=Subquery(task.values('started')[:1]),
            success=Subquery(task.values('success')[:1]),
        )

        return queryset


class FailedTaskSerializer(InvenTreeModelSerializer):
    """Serializer for an individual failed task object."""

    class Meta:
        """Metaclass options for the serializer."""

        model = django_q.models.Failure
        fields = [
            'pk',
            'name',
            'func',
            'args',
            'kwargs',
            'started',
            'stopped',
            'attempt_count',
            'result',
        ]

    pk = serializers.CharField(source='id', read_only=True)

    result = serializers.CharField()


class ImmutableOwnerMixin:
    """Serializer mixin which makes the "owner" fields of a generic relation read-only on update.

    Attachment, Note and Parameter instances are linked to an "owner" model instance
    via (model_type, model_id). These fields may be set when the instance is created,
    but cannot be changed afterwards. Allowing them to change would allow a user to
    edit and relocate an object away from an owner which they do not have permission
    to modify (only the destination owner would be checked).

    On update, any values provided for these fields are ignored.
    """

    # Fields which are writable on create, but read-only on update
    IMMUTABLE_FIELDS: tuple[str, ...] = ('model_type', 'model_id')

    def get_fields(self):
        """Mark the immutable fields as read-only when updating an existing instance."""
        fields = super().get_fields()

        if self.instance is not None:
            for name in self.IMMUTABLE_FIELDS:
                if field := fields.get(name):
                    field.read_only = True
                    field.required = False
                    # A read-only field with a default would still be "written" on update
                    field.default = serializers.empty

        return fields


class AttachmentSerializer(
    ImmutableOwnerMixin,
    FilterableSerializerMixin,
    InvenTreeTaggitSerializer,
    InvenTreeModelSerializer,
):
    """Serializer class for the Attachment model."""

    class Meta:
        """Serializer metaclass."""

        model = common_models.Attachment
        fields = [
            'pk',
            'attachment',
            'thumbnail',
            'filename',
            'link',
            'comment',
            'is_image',
            'upload_date',
            'upload_user',
            'user_detail',
            'file_size',
            'model_type',
            'model_id',
            'tags',
        ]

        read_only_fields = [
            'pk',
            'file_size',
            'upload_date',
            'upload_user',
            'filename',
            'is_image',
        ]

    def __init__(self, *args, **kwargs):
        """Override the model_type field to provide dynamic choices."""
        super().__init__(*args, **kwargs)

        if len(self.fields['model_type'].choices) == 0:
            self.fields[
                'model_type'
            ].choices = common.validators.attachment_model_options()

    tags = common.filters.enable_tags_filter()

    user_detail = UserSerializer(source='upload_user', read_only=True, many=False)

    attachment = InvenTreeAttachmentSerializerField(required=False, allow_null=True)

    thumbnail = InvenTreeImageSerializerField(read_only=True, allow_null=True)

    # The 'filename' field must be present in the serializer
    filename = serializers.CharField(
        label=_('Filename'), required=False, source='basename', allow_blank=False
    )

    upload_date = serializers.DateField(read_only=True)

    # Note: The choices are overridden at run-time on class initialization
    model_type = serializers.ChoiceField(
        label=_('Model Type'),
        choices=common.validators.attachment_model_options(),
        required=True,
        allow_blank=False,
        allow_null=False,
    )

    def save(self, **kwargs):
        """Override the save method to handle the model_type field."""
        model_type = self.validated_data.get('model_type', None)

        if model_type is None and self.instance:
            model_type = self.instance.model_type

        # Ensure that the user has permission to attach files to the specified model
        user = self.context.get('request').user

        target_model_class = common.validators.attachment_model_class_from_label(
            model_type
        )

        check_model_change_permission(
            user,
            target_model_class,
            InvenTreeAttachmentMixin,
            _('Invalid model type specified for attachment'),
            _(
                'User does not have permission to create or edit attachments for this model'
            ),
        )

        return super().save(**kwargs)


def check_model_change_permission(
    user, target_model_class, mixin_class, invalid_model_msg, permission_error_msg
):
    """Ensure a user has 'change' permission against a generic-relation target model.

    Shared by any serializer whose save() must verify both that the target model
    supports a given mixin (e.g. Attachment/Parameter/Note), and that the user has
    'change' permission against it - the sequence of checks is identical in each
    case; only the mixin class and the (separately translated, so callers keep
    full-sentence translator context) error messages differ.

    Raises PermissionDenied if the model class is invalid, or the user lacks
    permission.
    """
    from users.permissions import check_user_permission

    if not target_model_class or not issubclass(target_model_class, mixin_class):
        raise PermissionDenied(invalid_model_msg)

    if not check_user_permission(user, target_model_class, 'change'):
        raise PermissionDenied(permission_error_msg)

    if not target_model_class.check_related_permission('change', user):
        raise PermissionDenied(permission_error_msg)


def check_note_change_permission(user, *, template, model_type, model_id=None):
    """Check whether a user is permitted to create, edit or delete a note.

    Shared between NoteSerializer.save() (create/update) and NoteDetail's
    destroy handling (delete), so all three operations enforce the same rule:
    staff-only for templates, model 'change' permission otherwise.

    Raises PermissionDenied if the user is not permitted.
    """
    if template:
        if not user.is_staff:
            raise PermissionDenied(
                _('Only staff users can create or edit note templates')
            )
        return

    target_model_class = model_type.model_class() if model_type else None

    check_model_change_permission(
        user,
        target_model_class,
        InvenTreeNoteMixin,
        _('Invalid model type specified for note'),
        _('User does not have permission to create or edit notes for this model'),
    )

    if issubclass(target_model_class, InvenTreeLockableMixin) and (
        target_model_class.check_pk_locked(model_id)
    ):
        raise PermissionDenied(
            _('Notes cannot be changed, as the linked item is locked')
        )


class NoteSerializer(
    ImmutableOwnerMixin, FilterableSerializerMixin, InvenTreeModelSerializer
):
    """Serializer for the Note model."""

    # A note cannot be converted to (or from) a template after creation
    IMMUTABLE_FIELDS = ('model_type', 'model_id', 'template')

    class Meta:
        """Meta options for NoteSerializer."""

        model = common_models.Note
        fields = [
            'pk',
            'template',
            'model_type',
            'model_id',
            'primary',
            'title',
            'description',
            'content',
            'updated',
            'updated_by',
        ]

        read_only_fields = ['updated', 'updated_by']

    def get_unique_together_validators(self):
        """Suppress the auto-generated validator for 'unique_primary_note_per_model'."""
        return []

    def validate(self, data):
        """Validate note data — templates need no model_id; regular notes require both."""
        data = super().validate(data)

        is_template = data.get('template', getattr(self.instance, 'template', False))

        if not is_template:
            model_type = data.get('model_type') or getattr(
                self.instance, 'model_type', None
            )
            model_id = data.get('model_id') or getattr(self.instance, 'model_id', None)

            if not model_type:
                raise serializers.ValidationError({
                    'model_type': _('This field is required.')
                })
            if model_id is None:
                raise serializers.ValidationError({
                    'model_id': _('This field is required.')
                })

        return data

    def save(self, **kwargs):
        """Save the Note instance."""
        user = self.context.get('request').user
        is_template = self.validated_data.get(
            'template', getattr(self.instance, 'template', False)
        )
        model_type = self.validated_data.get('model_type') or (
            self.instance and self.instance.model_type
        )

        model_id = self.validated_data.get(
            'model_id', getattr(self.instance, 'model_id', None)
        )
        check_note_change_permission(
            user, template=is_template, model_type=model_type, model_id=model_id
        )

        return super().save(updated_by=user, **kwargs)

    # Note: The choices are overridden at run-time on class initialization
    model_type = ContentTypeField(
        mixin_class=InvenTreeNoteMixin,
        choices=common.validators.note_model_options,
        label=_('Model Type'),
        default=None,
        allow_null=True,
        required=False,
    )

    updated_by_detail = OptionalField(
        serializer_class=UserSerializer,
        serializer_kwargs={
            'source': 'updated_by',
            'read_only': True,
            'allow_null': True,
            'many': False,
        },
        default_include=True,
        prefetch_fields=['updated_by'],
    )


@register_importer()
class ParameterTemplateSerializer(
    DataImportExportSerializerMixin, InvenTreeModelSerializer
):
    """Serializer for the ParameterTemplate model."""

    class Meta:
        """Meta options for ParameterTemplateSerializer."""

        model = common_models.ParameterTemplate
        fields = [
            'pk',
            'name',
            'units',
            'description',
            'model_type',
            'checkbox',
            'choices',
            'selectionlist',
            'enabled',
            'unique',
        ]

    # Note: The choices are overridden at run-time on class initialization
    model_type = ContentTypeField(
        mixin_class=InvenTreeParameterMixin,
        choices=common.validators.parameter_template_model_options,
        label=_('Model Type'),
        default='',
        required=False,
        allow_null=True,
    )

    def validate_model_type(self, model_type):
        """Convert an empty string to None for the model_type field."""
        return model_type or None


@register_importer()
class ParameterSerializer(
    ImmutableOwnerMixin,
    FilterableSerializerMixin,
    DataImportExportSerializerMixin,
    InvenTreeModelSerializer,
):
    """Serializer for the Parameter model."""

    class Meta:
        """Meta options for ParameterSerializer."""

        model = common_models.Parameter
        fields = [
            'pk',
            'template',
            'model_type',
            'model_id',
            'data',
            'data_numeric',
            'note',
            'updated',
            'updated_by',
            # Optional fields
            'template_detail',
            'updated_by_detail',
        ]

        read_only_fields = ['updated', 'updated_by']

    def save(self, **kwargs):
        """Save the Parameter instance."""
        model_type = self.validated_data.get('model_type', None)

        if model_type is None and self.instance:
            model_type = self.instance.model_type

        # Ensure that the user has permission to modify parameters for the specified model
        user = self.context.get('request').user

        target_model_class = model_type.model_class()

        check_model_change_permission(
            user,
            target_model_class,
            InvenTreeParameterMixin,
            _('Invalid model type specified for parameter'),
            _(
                'User does not have permission to create or edit parameters for this model'
            ),
        )

        instance = super().save(updated_by=user, **kwargs)

        return instance

    # Note: The choices are overridden at run-time on class initialization
    model_type = ContentTypeField(
        mixin_class=InvenTreeParameterMixin,
        choices=common.validators.parameter_model_options,
        label=_('Model Type'),
        required=True,
        allow_null=False,
    )

    updated_by_detail = OptionalField(
        serializer_class=UserSerializer,
        serializer_kwargs={
            'source': 'updated_by',
            'read_only': True,
            'allow_null': True,
            'many': False,
        },
        default_include=True,
        prefetch_fields=['updated_by'],
    )

    template_detail = OptionalField(
        serializer_class=ParameterTemplateSerializer,
        serializer_kwargs={'source': 'template', 'read_only': True, 'many': False},
        default_include=True,
        prefetch_fields=['template', 'template__model_type'],
    )


class IconSerializer(serializers.Serializer):
    """Serializer for an icon."""

    name = serializers.CharField()
    category = serializers.CharField()
    tags = serializers.ListField(child=serializers.CharField())
    variants = serializers.DictField(child=serializers.CharField())


class IconPackageSerializer(serializers.Serializer):
    """Serializer for a list of icons."""

    name = serializers.CharField()
    prefix = serializers.CharField()
    fonts = serializers.DictField(child=serializers.CharField())
    icons = serializers.DictField(child=IconSerializer())


class SelectionEntrySerializer(InvenTreeModelSerializer):
    """Serializer for a selection entry."""

    class Meta:
        """Meta options for SelectionEntrySerializer."""

        model = common_models.SelectionListEntry
        fields = '__all__'

    def validate(self, attrs):
        """Ensure that the selection list is not locked."""
        ret = super().validate(attrs)
        list_obj = attrs.get('list') or (self.instance and self.instance.list)
        if list_obj and list_obj.locked:
            raise serializers.ValidationError({'list': _('Selection list is locked')})
        return ret


class SelectionListSerializer(FilterableSerializerMixin, InvenTreeModelSerializer):
    """Serializer for a selection list."""

    _choices_validated: dict = {}
    _choices_provided: bool = False

    class Meta:
        """Meta options for SelectionListSerializer."""

        model = common_models.SelectionList
        fields = [
            'pk',
            'name',
            'description',
            'active',
            'locked',
            'source_plugin',
            'source_string',
            'default',
            'created',
            'last_updated',
            'entry_count',
            'choices',
        ]

    default = SelectionEntrySerializer(read_only=True, allow_null=True, many=False)
    entry_count = serializers.IntegerField(read_only=True)

    choices = OptionalField(
        serializer_class=SelectionEntrySerializer,
        serializer_kwargs={'source': 'entries', 'many': True, 'read_only': True},
        prefetch_fields=['entries'],
        default_include=True,
    )

    @staticmethod
    def annotate_queryset(queryset):
        """Add count of entries for each selection list."""
        return queryset.annotate(entry_count=Count('entries'))

    def validate(self, attrs):
        """Ensure that the selection list is not locked."""
        ret = super().validate(attrs)
        if self.instance and self.instance.locked:
            raise serializers.ValidationError({'locked': _('Selection list is locked')})
        return ret


class DataOutputSerializer(InvenTreeModelSerializer):
    """Serializer for the DataOutput model."""

    class Meta:
        """Meta options for DataOutputSerializer."""

        model = common_models.DataOutput
        fields = [
            'pk',
            'created',
            'user',
            'user_detail',
            'total',
            'progress',
            'complete',
            'output_type',
            'template_name',
            'plugin',
            'output',
            'errors',
        ]

    user_detail = UserSerializer(source='user', read_only=True, many=False)

    output = InvenTreeAttachmentSerializerField(allow_null=True, read_only=True)


class EmailMessageSerializer(InvenTreeModelSerializer):
    """Serializer for the EmailMessage model."""

    class Meta:
        """Meta options for EmailMessageSerializer."""

        model = common_models.EmailMessage
        fields = [
            'pk',
            'global_id',
            'message_id_key',
            'thread_id_key',
            'thread',
            'subject',
            'body',
            'to',
            'sender',
            'status',
            'timestamp',
            'headers',
            'full_message',
            'direction',
            'priority',
            'error_code',
            'error_message',
            'error_timestamp',
            'delivery_options',
        ]


class TestEmailSerializer(serializers.Serializer):
    """Serializer to send a test email."""

    class Meta:
        """Meta options for TestEmailSerializer."""

        fields = ['email']

    email = serializers.EmailField(required=True)


class InstanceInfoSerializer(serializers.Serializer):
    """Serializer for aggregated per-instance counts (attachments, notes, parameters).

    Backs a single generic lookup (see common.api.InstanceInfoView) that any
    model instance's detail page can use to drive its Attachments/Notes/
    Parameters tab notification dots from one request, instead of each tab
    independently querying its own list endpoint just to read a count.
    """

    attachment_count = serializers.IntegerField(
        label=_('Attachment Count'),
        help_text=_('Number of attachments associated with this instance'),
        read_only=True,
    )

    note_count = serializers.IntegerField(
        label=_('Note Count'),
        help_text=_('Number of notes associated with this instance'),
        read_only=True,
    )

    parameter_count = serializers.IntegerField(
        label=_('Parameter Count'),
        help_text=_('Number of parameters associated with this instance'),
        read_only=True,
    )

    locked = serializers.BooleanField(
        label=_('Locked'), read_only=True, allow_null=True
    )


class OAuth2ApplicationSerializer(serializers.ModelSerializer):
    """Serializer for OAuth2 application records."""

    class Meta:
        """Meta options for OAuth2ApplicationSerializer."""

        model = Application
        fields = [
            'id',
            'client_id',
            'client_secret',
            'name',
            'client_type',
            'authorization_grant_type',
            'redirect_uris',
            'post_logout_redirect_uris',
            'skip_authorization',
            'algorithm',
            'is_builtin',
        ]
        read_only_fields = ['id', 'client_id', 'client_secret', 'is_builtin']
        extra_kwargs = {'client_secret': {'allow_null': True}}

    is_builtin = serializers.SerializerMethodField()

    @extend_schema_field(serializers.BooleanField())
    def get_is_builtin(self, obj: Application) -> bool:
        """Indicate whether this OAuth2 application is the built-in InvenTree client."""
        return obj.client_id == DEFAULT_OIDC_APP_ID

    def create(self, validated_data):
        """Preserve the plaintext client secret for the create response before hashing."""
        raw_secret = validated_data.get('client_secret', None)
        if raw_secret is None:
            raw_secret = generate_client_secret()
            validated_data['client_secret'] = raw_secret

        instance = Application(**validated_data)
        instance._raw_client_secret = raw_secret
        instance.save()
        return instance

    def to_representation(self, instance):
        """Expose the plaintext secret only for a newly-created OAuth app instance."""
        data = super().to_representation(instance)
        raw_secret = getattr(instance, '_raw_client_secret', None)
        if raw_secret is not None:
            data['client_secret'] = raw_secret
        else:
            data.pop('client_secret', None)
        return data


class WebhookEndpointSerializer(InvenTreeModelSerializer):
    """Serializer for a webhook endpoint.

    Secrets are never included: they are only returned by the staff-only secret actions.
    """

    class Meta:
        """Metaclass options for WebhookEndpointSerializer."""

        model = common_models.WebhookEndpoint

        fields = [
            'pk',
            'endpoint_id',
            'url',
            'name',
            'active',
            'plugin',
            'key',
            'declared',
            'verifier',
            'verified',
            'secret_mode',
            'secret_count',
            'run_as_user',
            'user',
            'user_detail',
            'created',
            'last_received',
            'messages_total',
            'messages_failed',
        ]

        read_only_fields = [
            'pk',
            'endpoint_id',
            'url',
            'plugin',
            'key',
            'created',
            'last_received',
        ]

    url = serializers.CharField(read_only=True)

    user_detail = UserSerializer(source='user', read_only=True, many=False)

    declared = serializers.SerializerMethodField(
        help_text=_('Is this webhook declared by an active plugin?')
    )

    verifier = serializers.SerializerMethodField(
        help_text=_('Signature verifier used by this webhook')
    )

    verified = serializers.SerializerMethodField(
        help_text=_('Are incoming messages verified?')
    )

    secret_mode = serializers.SerializerMethodField(
        help_text=_('How the secret is issued (generate or external)')
    )

    run_as_user = serializers.SerializerMethodField(
        help_text=_('Run-as user requirement (optional, required or none)')
    )

    secret_count = serializers.SerializerMethodField(
        help_text=_('Number of secrets configured')
    )

    messages_total = serializers.IntegerField(read_only=True, default=0)
    messages_failed = serializers.IntegerField(read_only=True, default=0)

    def _webhook(self, endpoint):
        """Return the (cached) Webhook declaration for the endpoint."""
        cache = self.context.setdefault('_webhooks', {})

        if endpoint.pk not in cache:
            cache[endpoint.pk] = endpoint.get_webhook()

        return cache[endpoint.pk]

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_declared(self, endpoint) -> bool:
        """Is the webhook declared by an active plugin?"""
        return self._webhook(endpoint) is not None

    @extend_schema_field(OpenApiTypes.STR)
    def get_verifier(self, endpoint) -> str:
        """Return a description of the signature verifier."""
        webhook = self._webhook(endpoint)
        return repr(webhook.verify) if webhook else ''

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_verified(self, endpoint) -> bool:
        """Return False if the webhook accepts unsigned messages."""
        webhook = self._webhook(endpoint)
        return bool(webhook and webhook.verify.requires_secret)

    @extend_schema_field(OpenApiTypes.STR)
    def get_secret_mode(self, endpoint) -> str:
        """Return the secret mode of the webhook."""
        webhook = self._webhook(endpoint)
        return webhook.secret if webhook else ''

    @extend_schema_field(OpenApiTypes.STR)
    def get_run_as_user(self, endpoint) -> str:
        """Return the run-as user requirement of the webhook."""
        webhook = self._webhook(endpoint)
        return webhook.run_as_user if webhook else 'optional'

    @extend_schema_field(OpenApiTypes.INT)
    def get_secret_count(self, endpoint) -> int:
        """Return the number of secrets configured."""
        return len([s for s in (endpoint.secrets or []) if s])

    def validate_user(self, user):
        """Only staff may set the run-as user, and only a superuser may choose a superuser."""
        request = self.context.get('request')
        current = getattr(request, 'user', None)

        if self.instance is not None and user == self.instance.user:
            return user

        if not current or not current.is_staff:
            raise PermissionDenied(_('Only staff users can set the run-as user'))

        if user is not None:
            if user.is_superuser and not current.is_superuser:
                raise PermissionDenied(
                    _('Only a superuser can choose a superuser as the run-as user')
                )

            if not user.is_active:
                raise serializers.ValidationError(_('User is not active'))

            webhook = self._webhook(self.instance) if self.instance else None

            if webhook and webhook.run_as_user == 'none':
                raise serializers.ValidationError(
                    _('This webhook does not support a run-as user')
                )

        return user


class WebhookSecretSerializer(serializers.Serializer):
    """Serializer for setting or removing a webhook secret."""

    secret = serializers.CharField(
        required=True,
        max_length=1000,
        trim_whitespace=True,
        help_text=_('Secret value'),
    )


class WebhookSecretsSerializer(serializers.Serializer):
    """Serializer for returning the secrets of a webhook endpoint (staff only)."""

    secrets = serializers.ListField(child=serializers.CharField(), read_only=True)


class WebhookMessageSerializer(InvenTreeModelSerializer):
    """Serializer for a webhook message (list view)."""

    class Meta:
        """Metaclass options for WebhookMessageSerializer."""

        model = common_models.WebhookMessage

        fields = [
            'pk',
            'endpoint',
            'plugin',
            'key',
            'delivery_id',
            'method',
            'content_type',
            'status',
            'attempts',
            'error',
            'received_at',
            'processed_at',
            'next_attempt_at',
        ]

        read_only_fields = fields

    plugin = serializers.CharField(source='endpoint.plugin', read_only=True)
    key = serializers.CharField(source='endpoint.key', read_only=True)


class WebhookMessageDetailSerializer(WebhookMessageSerializer):
    """Serializer for a webhook message (detail view), including its content."""

    class Meta(WebhookMessageSerializer.Meta):
        """Metaclass options for WebhookMessageDetailSerializer."""

        fields = [
            *WebhookMessageSerializer.Meta.fields,
            'host',
            'headers',
            'body',
            'text',
        ]

        read_only_fields = fields

    text = serializers.CharField(
        read_only=True, help_text=_('Body of the message, as text')
    )


class ApiCallRecordSerializer(InvenTreeModelSerializer):
    """Serializer for a recorded API call (list view - without headers and content)."""

    class Meta:
        """Metaclass options for ApiCallRecordSerializer."""

        model = common_models.ApiCallRecord

        fields = [
            'pk',
            'plugin',
            'key',
            'method',
            'url',
            'status',
            'status_code',
            'error',
            'duration_ms',
            'attempts',
            'user',
            'username',
            'created',
        ]

        read_only_fields = fields

    username = serializers.CharField(
        source='user.username', read_only=True, allow_null=True, default=None
    )


class ApiCallRecordDetailSerializer(ApiCallRecordSerializer):
    """Serializer for a recorded API call (detail view - including headers and content)."""

    class Meta(ApiCallRecordSerializer.Meta):
        """Metaclass options for ApiCallRecordDetailSerializer."""

        fields = [
            *ApiCallRecordSerializer.Meta.fields,
            'request_headers',
            'request_body',
            'response_headers',
            'response_body',
            'content_type',
        ]

        read_only_fields = fields


class ApiCallSummarySerializer(serializers.Serializer):
    """Summary of recorded API calls (e.g. for a single plugin)."""

    total = serializers.IntegerField(read_only=True)
    failed = serializers.IntegerField(read_only=True)
    recent_total = serializers.IntegerField(
        read_only=True, help_text=_('Calls in the last 24 hours')
    )
    recent_failed = serializers.IntegerField(
        read_only=True, help_text=_('Failed calls in the last 24 hours')
    )
    last_call = serializers.DateTimeField(read_only=True, allow_null=True)
    last_success = serializers.DateTimeField(read_only=True, allow_null=True)
    last_failure = serializers.DateTimeField(read_only=True, allow_null=True)
