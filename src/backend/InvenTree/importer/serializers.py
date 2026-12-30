"""API serializers for the importer app."""

import json

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

import importer.models
import importer.registry
import importer.validators
from InvenTree.serializers import (
    InvenTreeAttachmentSerializerField,
    InvenTreeModelSerializer,
)
from InvenTree.validators import validate_json_null_characters
from users.serializers import UserSerializer


class DataImportColumnMapSerializer(InvenTreeModelSerializer):
    """Serializer for the DataImportColumnMap model."""

    class Meta:
        """Meta class options for the serializer."""

        model = importer.models.DataImportColumnMap
        fields = [
            'pk',
            'session',
            'column',
            'field',
            'label',
            'description',
            'lookup_field',
        ]
        read_only_fields = ['field', 'session']

    label = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)


class DataImportSessionSerializer(InvenTreeModelSerializer):
    """Serializer for the DataImportSession model."""

    class Meta:
        """Meta class options for the serializer."""

        model = importer.models.DataImportSession
        fields = [
            'pk',
            'timestamp',
            'data_file',
            'update_records',
            'model_type',
            'available_fields',
            'status',
            'user',
            'user_detail',
            'columns',
            'column_mappings',
            'field_defaults',
            'field_overrides',
            'field_filters',
            'row_count',
            'completed_row_count',
            'completed_row_count_history',
            'row_count_history',
        ]
        read_only_fields = ['pk', 'user', 'status', 'columns']

    def __init__(self, *args, **kwargs):
        """Override the constructor for the DataImportSession serializer."""
        super().__init__(*args, **kwargs)

        self.fields['model_type'].choices = importer.registry.supported_model_options()

    data_file = InvenTreeAttachmentSerializerField()

    model_type = serializers.ChoiceField(
        required=True,
        allow_blank=False,
        choices=importer.registry.supported_model_options(),
    )

    available_fields = serializers.JSONField(read_only=True)

    row_count = serializers.IntegerField(read_only=True)
    completed_row_count = serializers.IntegerField(read_only=True)

    column_mappings = DataImportColumnMapSerializer(many=True, read_only=True)

    user_detail = UserSerializer(source='user', read_only=True, many=False)

    def validate_model_type(self, value):
        """Prevent the target model type from being changed after creation."""
        if self.instance is not None and self.instance.model_type != value:
            raise ValidationError(
                _(
                    'Model type cannot be changed after the import session has been created'
                )
            )

        # Prevent creation of an import session for a staff-only model by a non-staff user
        if self.instance is None and (request := self.context.get('request', None)):
            model_class = importer.models.DataImportSession(
                model_type=value
            ).model_class

            if getattr(model_class, 'IMPORT_REQUIRES_STAFF', False) and not getattr(
                request.user, 'is_staff', False
            ):
                raise ValidationError(
                    _('Only staff users can import data for this model')
                )

        return value

    def validate_field_defaults(self, defaults):
        """De-stringify the field defaults."""
        if defaults is None:
            return None

        if type(defaults) is not dict:
            try:
                defaults = json.loads(str(defaults))
            except json.JSONDecodeError:
                raise ValidationError(_('Invalid field defaults'))

            if type(defaults) is not dict:
                raise ValidationError(_('Invalid field defaults'))

        validate_json_null_characters(defaults)

        return defaults

    def validate_field_overrides(self, overrides):
        """De-stringify the field overrides."""
        if overrides is None:
            return None

        if type(overrides) is not dict:
            try:
                overrides = json.loads(str(overrides))
            except json.JSONDecodeError:
                raise ValidationError(_('Invalid field overrides'))

            if type(overrides) is not dict:
                raise ValidationError(_('Invalid field overrides'))

        validate_json_null_characters(overrides)

        return overrides

    def validate_field_filters(self, filters):
        """De-stringify the field filters."""
        if filters is None:
            return None

        if type(filters) is not dict:
            try:
                filters = json.loads(str(filters))
            except json.JSONDecodeError:
                raise ValidationError(_('Invalid field filters'))

            if type(filters) is not dict:
                raise ValidationError(_('Invalid field filters'))

        validate_json_null_characters(filters)
        importer.validators.validate_field_filters(filters)

        return filters

    def validate(self, data):
        """Check that the user has permission to import data for this session.

        The required permission depends on the target model, and on whether
        new records are being created ('add') or existing records updated ('change').
        This is checked against the values the session will have once saved,
        so that it cannot be bypassed by changing 'update_records' later.
        """
        data = super().validate(data)

        request = self.context.get('request', None)
        user = getattr(request, 'user', None)

        if user is None:
            return data

        session = importer.models.DataImportSession(
            model_type=data.get(
                'model_type', getattr(self.instance, 'model_type', None)
            ),
            update_records=data.get(
                'update_records', getattr(self.instance, 'update_records', False)
            ),
        )

        if session.model_class and not session.check_import_permission(user):
            raise PermissionDenied(
                _('User does not have permission to import data for this model')
            )

        return data

    def create(self, validated_data):
        """Override create method for this serializer.

        Attach user information based on provided session data.
        """
        session = super().create(validated_data)

        if request := self.context.get('request', None):
            session.user = request.user
            session.save()

        return session


class DataImportRowSerializer(InvenTreeModelSerializer):
    """Serializer for the DataImportRow model."""

    class Meta:
        """Meta class options for the serializer."""

        model = importer.models.DataImportRow
        fields = [
            'pk',
            'session',
            'row_index',
            'row_data',
            'data',
            'errors',
            'valid',
            'complete',
        ]

        read_only_fields = [
            'pk',
            'session',
            'row_index',
            'row_data',
            'errors',
            'valid',
            'complete',
        ]

    def update(self, instance, validated_data):
        """Allow manual editing of extracted row data.

        This is used by the importer UI when a user manually corrects a row,
        for example by selecting a missing foreign-key target. In that case,
        the edited ``data`` payload must become the source of truth for
        subsequent validation, rather than being silently ignored in favor of
        the original ``row_data`` extracted from the import file.
        """
        if 'data' in validated_data:
            instance.data = validated_data['data']

            # Clear stale validation state so the row is re-evaluated against
            # the manually edited data on save()
            instance.errors = None

            # A manually edited row is not yet committed, even if it had
            # previously reached a completed state
            instance.complete = False

        return super().update(instance, validated_data)


class DataImportAcceptRowSerializer(serializers.Serializer):
    """Serializer for accepting rows of data."""

    class Meta:
        """Serializer meta options."""

        fields = ['rows']

    rows = serializers.PrimaryKeyRelatedField(
        queryset=importer.models.DataImportRow.objects.all(),
        many=True,
        required=True,
        label=_('Rows'),
        help_text=_('List of row IDs to accept'),
    )

    def validate_rows(self, rows):
        """Ensure that the provided rows are valid.

        - Row must point to the same import session
        - Row must contain valid data
        - Row must not have already been completed
        - Repeated row IDs are processed only once
        """
        session = self.context.get('session', None)

        # Keep unique, non-empty IDs in their original order.
        rows = list({row.pk: row for row in rows if row.pk}.values())

        if not rows or len(rows) == 0:
            raise ValidationError(_('No rows provided'))

        for row in rows:
            if row.session != session:
                raise ValidationError(_('Row does not belong to this session'))

            if not row.valid:
                raise ValidationError(_('Row contains invalid data'))

            if row.complete:
                raise ValidationError(_('Row has already been completed'))

        return rows

    def save(self):
        """Offload the import of the provided rows to the background worker.

        Returns:
            DataOutput: An object which tracks the progress of the import task
        """
        from common.models import DataOutput
        from importer.tasks import import_rows
        from InvenTree.tasks import offload_task

        rows = self.validated_data['rows']
        session = self.context.get('session', None)
        request = self.context.get('request', None)
        user = getattr(request, 'user', None)

        output = DataOutput.objects.create(
            user=user if user and user.is_authenticated else None,
            total=len(rows),
            progress=0,
            complete=False,
            output_type=DataOutput.DataOutputTypes.IMPORT,
            output=None,
        )

        offload_task(
            import_rows,
            session.pk,
            [row.pk for row in rows],
            output.pk,
            user.pk if user else None,
            group='importer',
        )

        # The task may have been run synchronously (e.g. no background worker)
        output.refresh_from_db()

        return output
