"""Model definitions for the 'importer' app."""

import json
from collections import OrderedDict
from datetime import date, datetime
from typing import Optional

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import FieldDoesNotExist, FieldError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

import structlog
from auditlog.context import disable_auditlog
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.serializers import as_serializer_error

import common.validators
import importer.operations
import importer.registry
import importer.tasks
import importer.validators
import InvenTree.exceptions
import InvenTree.helpers
from common.models import RenderChoices
from importer.status_codes import DataImportStatusCode

logger = structlog.get_logger('inventree')


class DataImportSession(models.Model):
    """Database model representing a data import session.

    An initial file is uploaded, and used to populate the database.

    Fields:
        timestamp: Timestamp for the import session
        data_file: FileField for the data file to import
        status: IntegerField for the status of the import session
        user: ForeignKey to the User who initiated the import
        field_defaults: JSONField for field default values - provides a backup value for a field
        field_overrides: JSONField for field override values - used to force a value for a field
        field_filters: JSONField for field filter values - optional field API filters
    """

    ID_FIELD_LABEL = 'id'

    class ModelChoices(RenderChoices):
        """Model choices for data import sessions."""

        choice_fnc = importer.registry.supported_models

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the DataImportSession model."""
        return reverse('api-importer-session-list')

    def clean(self):
        """Validate the DataImportSession object."""
        super().clean()

        try:
            importer.validators.validate_field_filters(self.field_filters)
        except DjangoValidationError as exc:
            raise DjangoValidationError({'field_filters': exc.messages})

    def save(self, *args, **kwargs):
        """Save the DataImportSession object."""
        initial = self.pk is None

        # Retrieve any dataset already parsed from the provided file (e.g. during validation)
        # This must happen *before* saving, as self.data_file is then replaced
        # with a new reference to the stored file (which would need to be parsed again)
        dataset = (
            importer.operations.get_cached_dataset(self.data_file) if initial else None
        )

        self.clean()

        super().save(*args, **kwargs)

        if initial:
            # New object - run initial setup
            self.status = DataImportStatusCode.INITIAL.value
            self.progress = 0
            self.extract_columns(dataset=dataset)

    timestamp = models.DateTimeField(auto_now_add=True, verbose_name=_('Timestamp'))

    data_file = models.FileField(
        upload_to='import',
        verbose_name=_('Data File'),
        help_text=_('Data file to import'),
        validators=[
            FileExtensionValidator(
                allowed_extensions=InvenTree.helpers.GetExportFormats()
            ),
            importer.validators.validate_data_file,
            common.validators.validate_uploaded_file,
        ],
    )

    columns = models.JSONField(
        blank=True, null=True, verbose_name=_('Columns'), encoder=DjangoJSONEncoder
    )

    model_type = models.CharField(
        blank=False,
        max_length=100,
        validators=[importer.validators.validate_importer_model_type],
        verbose_name=_('Model Type'),
        help_text=_('Target model type for this import session'),
    )

    status = models.PositiveIntegerField(
        default=DataImportStatusCode.INITIAL.value,
        choices=DataImportStatusCode.items(),
        help_text=_('Import status'),
    )

    user = models.ForeignKey(
        User, on_delete=models.SET_NULL, blank=True, null=True, verbose_name=_('User')
    )

    field_defaults = models.JSONField(
        blank=True,
        null=True,
        verbose_name=_('Field Defaults'),
        validators=[importer.validators.validate_field_defaults],
        encoder=DjangoJSONEncoder,
    )

    field_overrides = models.JSONField(
        blank=True,
        null=True,
        verbose_name=_('Field Overrides'),
        validators=[importer.validators.validate_field_defaults],
        encoder=DjangoJSONEncoder,
    )

    field_filters = models.JSONField(
        blank=True,
        null=True,
        verbose_name=_('Field Filters'),
        validators=[importer.validators.validate_field_defaults],
        encoder=DjangoJSONEncoder,
    )

    update_records = models.BooleanField(
        default=False,
        verbose_name=_('Update Existing Records'),
        help_text=_('If enabled, existing records will be updated with new data'),
    )

    @property
    def field_mapping(self) -> dict:
        """Construct a dict of field mappings for this import session.

        Returns:
            A dict of field -> column mappings
        """
        return {mapping.field: mapping.column for mapping in self.column_mappings.all()}

    @property
    def model_class(self):
        """Return the model class for this importer."""
        serializer = self.serializer_class

        if serializer:
            return serializer.Meta.model

    @property
    def serializer_class(self):
        """Return the serializer class for this importer."""
        from importer.registry import supported_models

        return supported_models().get(self.model_type, None)

    @property
    def required_import_permission(self) -> str:
        """Return the permission required to import data for this session.

        - Importing new records requires 'add' permission for the target model
        - Updating existing records requires 'change' permission for the target model

        This matches the permissions required for the same operations via the API.
        """
        return 'change' if self.update_records else 'add'

    def check_import_permission(self, user) -> bool:
        """Check if the provided user is allowed to import data into the target model.

        - Models marked with IMPORT_REQUIRES_STAFF require the user to be staff,
          matching the API write permissions for that model.
        - The user must also have the required permission for the target model,
          which depends on whether records are being created or updated.
        - Models may specify additional (role, permission) pairs via IMPORT_REQUIRED_ROLES,
          for models whose API requires permissions beyond the model's own role
          (e.g. stock item cost entries also require the 'stock' change permission).
        """
        from users.permissions import check_user_permission, check_user_role

        model_class = self.model_class

        if not model_class:
            return True

        if getattr(model_class, 'IMPORT_REQUIRES_STAFF', False) and not getattr(
            user, 'is_staff', False
        ):
            return False

        for role, permission in getattr(model_class, 'IMPORT_REQUIRED_ROLES', []):
            if not check_user_role(user, role, permission):
                return False

        return check_user_permission(user, model_class, self.required_import_permission)

    def get_lookup_fields_for_field(self, field_name: str) -> list:
        """Return the valid lookup fields for a given related (FK) field.

        Returns a list of field names that can be used as a lookup key,
        consisting of 'pk' plus any fields defined in IMPORT_ID_FIELDS on the related model.
        """
        model = self.get_related_model(field_name)

        if not model:
            return ['pk']

        id_fields = ['pk']

        if custom_fields := getattr(model, 'IMPORT_ID_FIELDS', None):
            id_fields += custom_fields

        return id_fields

    @property
    def field_lookup_mapping(self) -> dict:
        """Return a dict of field -> lookup_field mappings for this import session.

        Only entries where lookup_field is explicitly set are included.
        """
        return {
            mapping.field: mapping.lookup_field
            for mapping in self.column_mappings.all()
            if mapping.lookup_field
        }

    def get_related_model(self, field_name: str) -> Optional[models.Model]:
        """Return the related model for a given field name.

        Arguments:
            field_name: The name of the field to check

        Returns:
            The related model class, if one exists, or None otherwise
        """
        model_class = self.model_class

        if not model_class:
            return None

        try:
            related_field = model_class._meta.get_field(field_name)
            model = related_field.remote_field.model
            return model
        except (AttributeError, FieldDoesNotExist):
            return None

    def extract_columns(self, dataset=None) -> None:
        """Run initial column extraction and mapping.

        This method is called when the import session is first created.

        - Extract column names from the data file
        - Create a default mapping for each field in the serializer
        - Find a default "backup" value for each field (if one exists)

        Arguments:
            dataset: Optional dataset already parsed from the data file (otherwise the file is loaded)
        """
        # Extract list of column names from the file
        if dataset is not None:
            self.columns = importer.operations.normalize_headers(dataset.headers)
        else:
            self.columns = importer.operations.extract_column_names(self.data_file)

        serializer_fields = self.available_fields()

        # Remove any existing mappings
        self.column_mappings.all().delete()

        column_mappings = []

        matched_columns = set()

        field_defaults = self.field_defaults or {}
        self.field_defaults = field_defaults
        field_overrides = self.field_overrides or {}

        # Create a default mapping for each available field in the database
        for field, field_def in serializer_fields.items():
            # If an override value is provided for the field,
            # skip creating a mapping for this field
            if field in field_overrides:
                continue

            # Extract a "default" value for the field, if one exists
            # Skip if one has already been provided by the user
            # Skip entirely when updating existing records - a model-level "creation"
            # default (e.g. quantity=1) must not silently overwrite existing data
            # for fields the user hasn't chosen to map or default
            if (
                not self.update_records
                and field not in field_defaults
                and 'default' in field_def
            ):
                self.field_defaults[field] = field_def['default']

            # Generate a list of possible column names for this field
            field_options = [
                field,
                field_def.get('label', field),
                field_def.get('help_text', field),
            ]
            column_name = ''

            for column in self.columns or []:
                # No title provided for the column
                if not column:
                    continue

                # Ignore if we have already matched this column to a field
                if column in matched_columns:
                    continue

                # Try direct match
                if column in field_options:
                    column_name = column
                    break

                # Try lower case match
                if column.lower() in [f.lower() for f in field_options]:
                    column_name = column
                    break

            # Each column can only be mapped to a single field
            if column_name:
                matched_columns.add(column_name)

            column_mappings.append(
                DataImportColumnMap(session=self, column=column_name, field=field)
            )

        # Create the column mappings
        DataImportColumnMap.objects.bulk_create(column_mappings, batch_size=250)

        self.status = DataImportStatusCode.MAPPING.value
        self.save()

    def accept_mapping(self) -> None:
        """Accept current mapping configuration.

        - Validate that the current column mapping is correct
        - Trigger the data import process
        """
        if self.status != DataImportStatusCode.MAPPING.value:
            raise DjangoValidationError({
                'error': _('Data import has already been started for this session')
            })

        # First, we need to ensure that all the *required* columns have been mapped
        required_fields = self.required_fields()

        field_defaults = self.field_defaults or {}
        field_overrides = self.field_overrides or {}

        missing_fields = []

        for field in required_fields:
            # An override value exists
            if field in field_overrides:
                continue

            # A default value exists
            if field_defaults.get(field):
                continue

            # The field has been mapped to a data column
            if mapping := self.column_mappings.filter(field=field).first():
                if mapping.column:
                    continue

            missing_fields.append(field)

        if len(missing_fields) > 0:
            raise DjangoValidationError({
                'error': _('Some required fields have not been mapped'),
                'fields': missing_fields,
            })

        # No errors, so trigger the data import process
        self.trigger_data_import()

    def trigger_data_import(self) -> None:
        """Trigger the data import process for this session.

        Offloads the task to the background worker process.
        """
        from InvenTree.tasks import offload_task

        # Atomically transition the session status from "MAPPING" to "IMPORTING".
        # The conditional UPDATE ensures that only one request can trigger the
        # data import - concurrent (or repeated) requests would otherwise each
        # start an import, resulting in duplicated data rows.
        updated = DataImportSession.objects.filter(
            pk=self.pk, status=DataImportStatusCode.MAPPING.value
        ).update(status=DataImportStatusCode.IMPORTING.value)

        if not updated:
            raise DjangoValidationError({
                'error': _('Data import has already been started for this session')
            })

        self.status = DataImportStatusCode.IMPORTING.value

        offload_task(importer.tasks.import_data, self.pk, group='importer')

        # If the import ran synchronously (no background worker) and failed,
        # the session will have been returned to the "MAPPING" state.
        # Report the failure back to the user, rather than silently returning.
        self.refresh_from_db(fields=['status'])

        if self.status == DataImportStatusCode.MAPPING.value:
            raise DjangoValidationError({
                'error': _('Failed to import data from the provided file')
            })

    def import_data(self) -> None:
        """Perform the data import process for this session.

        The (potentially slow) data extraction and validation is performed
        without holding any database locks. The resulting rows are then written
        in a single transaction, with the session row locked, and only if the
        session has not already been imported.

        This ensures that if multiple import tasks are run for the same session
        (e.g. a duplicated or retried task), the rows are only created once.

        If any error occurs while loading the data, the error is logged and the
        session is returned to the "MAPPING" state, so that it does not remain
        stuck in the "IMPORTING" state, and the user can try again.
        """
        try:
            self._import_data()
        except Exception:
            InvenTree.exceptions.log_error(
                f'importer.session.{self.pk}.import_data',
                scope='importer',
                user_id=self.user_id,
            )
            logger.exception("Failed to import data for session '%s'", self.pk)

            # Only revert a session which is still being imported
            DataImportSession.objects.filter(
                pk=self.pk, status=DataImportStatusCode.IMPORTING.value
            ).update(status=DataImportStatusCode.MAPPING.value)

            self.refresh_from_db(fields=['status'])

    def _import_data(self) -> None:
        """Load the data file and create the DataImportRow objects.

        Called by import_data(), which handles any errors raised here.
        """
        from InvenTree.cache import temporary_session_cache

        df = importer.operations.load_data_file(self.data_file)

        headers = importer.operations.normalize_headers(df.headers)

        imported_rows = []

        # These values are the same for every row, so compute them once
        field_mapping = self.field_mapping
        field_lookup_mapping = self.field_lookup_mapping
        available_fields = self.available_fields()

        # Cache related field lookups for the duration of the load:
        # the same value (e.g. a part name) is often repeated on many rows
        self._lookup_cache = {}

        try:
            # Outside of a request (i.e. in the background worker), provide a
            # session cache, so that values cached during serializer construction
            # and validation (e.g. content types) are not re-queried for every row
            with temporary_session_cache():
                # Iterate through each "row" in the data file, and create a new DataImportRow object
                for idx, row in enumerate(df):
                    row_data = dict(zip(headers, row, strict=False))

                    # Skip completely empty rows
                    if not any(row_data.values()):
                        continue

                    row = DataImportRow(session=self, row_data=row_data, row_index=idx)

                    row.extract_data(
                        field_mapping=field_mapping,
                        available_fields=available_fields,
                        field_lookup_mapping=field_lookup_mapping,
                        commit=False,
                    )

                    row.valid = row.validate(commit=False)
                    imported_rows.append(row)
        finally:
            self._lookup_cache = None

        # Statuses from which the data rows can be (re)created
        importable = [
            DataImportStatusCode.MAPPING.value,
            DataImportStatusCode.IMPORTING.value,
        ]

        with transaction.atomic():
            # Lock the session, so that concurrent imports are serialized
            status = (
                DataImportSession.objects
                .select_for_update()
                .values_list('status', flat=True)
                .get(pk=self.pk)
            )

            if status not in importable:
                # Another import task has already completed for this session
                logger.warning(
                    "Data import session '%s' has already been imported - skipping",
                    self.pk,
                )
                self.status = status
                return

            # Clear any existing data rows, and write the new rows
            self.rows.all().delete()
            DataImportRow.objects.bulk_create(imported_rows, batch_size=250)

            # Mark the import task as "PROCESSING"
            DataImportSession.objects.filter(pk=self.pk).update(
                status=DataImportStatusCode.PROCESSING.value
            )
            self.status = DataImportStatusCode.PROCESSING.value

    def check_complete(self) -> bool:
        """Check if the import session is complete.

        When all rows have been accepted, the rows and column mappings are
        deleted as they are no longer needed. The session itself is retained
        as an audit record.
        """
        if self.completed_row_count < self.row_count:
            return False

        if self.status != DataImportStatusCode.COMPLETE.value:
            self.status = DataImportStatusCode.COMPLETE.value

            # persist historic count values for reporting purposes
            self.completed_row_count_history = self.completed_row_count
            self.row_count_history = self.row_count

            self.save()

            # Clear staging data now that all rows have been imported
            self.rows.all().delete()
            self.column_mappings.all().delete()

        return True

    @property
    def row_count(self) -> int:
        """Return the number of rows in the import session."""
        return self.rows.count()

    @property
    def completed_row_count(self) -> int:
        """Return the number of completed rows for this session."""
        return self.rows.filter(complete=True).count()

    # Historic values for reporting purposes
    completed_row_count_history = models.PositiveIntegerField(
        blank=True, null=True, verbose_name=_('Completed Row Count History')
    )
    row_count_history = models.PositiveIntegerField(
        blank=True, null=True, verbose_name=_('Row Count History')
    )

    def available_fields(self):
        """Returns information on the available fields.

        - This method is designed to be introspected by the frontend, for rendering the various fields.
        - We make use of the InvenTree.metadata module to provide extra information about the fields.

        Note that we cache these fields, as they are expensive to compute.
        """
        if fields := getattr(self, '_available_fields', None):
            return fields

        from InvenTree.metadata import InvenTreeMetadata

        metadata = InvenTreeMetadata()

        fields = OrderedDict()

        if self.update_records:
            # If we are updating records, ensure the ID field is included
            fields[self.ID_FIELD_LABEL] = {
                'label': _('ID'),
                'help_text': _('Existing database identifier for the record'),
                'type': 'integer',
                'required': True,
                'read_only': False,
            }

        if serializer_class := self.serializer_class:
            serializer = serializer_class(data={}, importing=True)
            serializer_fields = metadata.get_serializer_info(serializer)

            for field_name, field in serializer_fields.items():
                # Skip read-only fields
                if field.get('read_only', False):
                    continue

                if field.get('type') == 'related field':
                    field['lookup_fields'] = self.get_lookup_fields_for_field(
                        field_name
                    )

                fields[field_name] = field

        # Cache the available fields against this instance
        self._available_fields = fields

        return fields

    def required_fields(self) -> dict:
        """Returns information on which fields are *required* for import."""
        fields = self.available_fields()

        required = {}

        for field, info in fields.items():
            if self.update_records:
                # When updating existing records, only the ID field is required -
                # all other fields fall back to the existing value on the record
                # being updated, so the serializer's usual "required" flag
                # (which applies to *creating* a new instance) does not apply here
                if field == self.ID_FIELD_LABEL:
                    required[field] = info
            elif info.get('required', False):
                required[field] = info

        return required


class DataImportColumnMap(models.Model):
    """Database model representing a mapping between a file column and serializer field.

    - Each row maps a "column" (in the import file) to a "field" (in the serializer)
    - Column must exist in the file
    - Field must exist in the serializer (and not be read-only)
    """

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the DataImportColumnMap model."""
        return reverse('api-importer-mapping-list')

    def save(self, *args, **kwargs):
        """Save the DataImportColumnMap object."""
        self.clean()
        self.validate_unique()

        super().save(*args, **kwargs)

    def validate_unique(self, exclude=None):
        """Ensure that the column mapping is unique within the session."""
        super().validate_unique(exclude)

        columns = self.session.column_mappings.exclude(pk=self.pk)

        if (
            self.column not in ['', None]
            and columns.filter(column=self.column).exists()
        ):
            raise DjangoValidationError({
                'column': _('Column is already mapped to a database field')
            })

        if columns.filter(field=self.field).exists():
            raise DjangoValidationError({
                'field': _('Field is already mapped to a data column')
            })

    def clean(self):
        """Validate the column mapping."""
        super().clean()

        if not self.session:
            raise DjangoValidationError({
                'session': _('Column mapping must be linked to a valid import session')
            })

        if self.column and self.column not in (self.session.columns or []):
            raise DjangoValidationError({
                'column': _('Column does not exist in the data file')
            })

        field_def = self.field_definition

        if not field_def:
            raise DjangoValidationError({
                'field': _('Field does not exist in the target model')
            })

        if field_def.get('read_only', False):
            raise DjangoValidationError({'field': _('Selected field is read-only')})

        if self.lookup_field:
            if field_def.get('type') != 'related field':
                raise DjangoValidationError({
                    'lookup_field': _(
                        'Lookup field can only be set for related (foreign-key) fields'
                    )
                })

            valid_lookup_fields = self.session.get_lookup_fields_for_field(self.field)
            if self.lookup_field not in valid_lookup_fields:
                raise DjangoValidationError({
                    'lookup_field': _(
                        'Invalid lookup field. Valid options are: {options}'
                    ).format(options=', '.join(valid_lookup_fields))
                })

    session = models.ForeignKey(
        DataImportSession,
        on_delete=models.CASCADE,
        verbose_name=_('Import Session'),
        related_name='column_mappings',
    )

    field = models.CharField(max_length=100, verbose_name=_('Field'))

    column = models.CharField(blank=True, max_length=100, verbose_name=_('Column'))

    lookup_field = models.CharField(
        blank=True,
        null=True,
        max_length=100,
        verbose_name=_('Lookup Field'),
        help_text=_(
            'Database field to use for foreign-key lookup. Leave blank for automatic lookup.'
        ),
    )

    @property
    def available_fields(self):
        """Return a list of available fields for this import session.

        These fields get cached, as they are expensive to compute.
        """
        if fields := getattr(self, '_available_fields', None):
            return fields

        self._available_fields = self.session.available_fields()

        return self._available_fields

    @property
    def field_definition(self):
        """Return the field definition associated with this column mapping."""
        fields = self.available_fields
        return fields.get(self.field, None)

    @property
    def label(self):
        """Extract the 'label' associated with the mapped field."""
        if field_def := self.field_definition:
            return field_def.get('label', None)

    @property
    def description(self):
        """Extract the 'description' associated with the mapped field."""
        description = None

        if field_def := self.field_definition:
            description = field_def.get('help_text', None)

        if not description:
            description = self.label

        return description


class DataImportRow(models.Model):
    """Database model representing a single row in a data import session.

    Each row corresponds to a single row in the import file, and is used to populate the database.

    Fields:
        session: ForeignKey to the parent DataImportSession object
        data: JSONField for the data in this row
        status: IntegerField for the status of the row import
    """

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the DataImportRow model."""
        return reverse('api-importer-row-list')

    def save(self, *args, **kwargs):
        """Save the DataImportRow object."""
        self.valid = self.validate()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Update the session progress when a row is deleted."""
        session = self.session
        super().delete(*args, **kwargs)
        session.check_complete()

    session = models.ForeignKey(
        DataImportSession,
        on_delete=models.CASCADE,
        verbose_name=_('Import Session'),
        related_name='rows',
    )

    row_index = models.PositiveIntegerField(default=0, verbose_name=_('Row Index'))

    row_data = models.JSONField(
        blank=True,
        null=True,
        verbose_name=_('Original row data'),
        encoder=DjangoJSONEncoder,
    )

    data = models.JSONField(
        blank=True, null=True, verbose_name=_('Data'), encoder=DjangoJSONEncoder
    )

    errors = models.JSONField(
        blank=True, null=True, verbose_name=_('Errors'), encoder=DjangoJSONEncoder
    )

    valid = models.BooleanField(default=False, verbose_name=_('Valid'))

    complete = models.BooleanField(default=False, verbose_name=_('Complete'))

    @property
    def default_values(self) -> dict:
        """Return a dict object of the 'default' values for this row."""
        defaults = self.session.field_defaults or {}

        if type(defaults) is not dict:
            try:
                defaults = json.loads(str(defaults))
            except json.JSONDecodeError:
                logger.warning('Failed to parse default values for import row')
                defaults = {}

        return defaults

    @property
    def override_values(self) -> dict:
        """Return a dict object of the 'override' values for this row."""
        overrides = self.session.field_overrides or {}

        if type(overrides) is not dict:
            try:
                overrides = json.loads(str(overrides))
            except json.JSONDecodeError:
                logger.warning('Failed to parse override values for import row')
                overrides = {}

        return overrides

    def extract_data(
        self,
        available_fields: Optional[dict] = None,
        field_mapping: Optional[dict] = None,
        field_lookup_mapping: Optional[dict] = None,
        commit=True,
    ):
        """Extract row data from the provided data dictionary.

        Arguments:
            available_fields: Field definitions for the session (computed if not provided)
            field_mapping: Field -> column mapping for the session (computed if not provided)
            field_lookup_mapping: Field -> lookup field mapping for the session (computed if not provided)
            commit: If True, save the row after extracting the data
        """
        if not field_mapping:
            field_mapping = self.session.field_mapping

        if not available_fields:
            available_fields = self.session.available_fields()

        override_values = self.override_values
        default_values = self.default_values

        data = {}
        extract_errors = {}

        self.related_field_map = {}

        if field_lookup_mapping is None:
            field_lookup_mapping = self.session.field_lookup_mapping

        # We have mapped column (file) to field (serializer) already
        for field, col in field_mapping.items():
            # Data override (force value and skip any further checks)
            if field in override_values:
                data[field] = override_values[field]
                continue

            # Default value (if provided)
            if field in default_values:
                data[field] = default_values[field]

            # If this field is *not* mapped to any column, skip
            if not col or col not in (self.row_data or {}):
                continue

            # Extract field type
            field_def = available_fields.get(field, {})

            field_type = field_def.get('type', None)

            value = self.row_data.get(col, None)

            if field_type == 'boolean':
                value = InvenTree.helpers.str2bool(value)
            elif field_type == 'date':
                value = self.convert_date_field(value)
            elif field_type == 'tags':
                value = self.convert_tags_field(value)
            elif field_type == 'related field':
                try:
                    value = self.lookup_related_field(
                        field, value, lookup_field=field_lookup_mapping.get(field)
                    )
                except DjangoValidationError as exc:
                    # exc.message only exists if the error was raised with a single
                    # message string - lookup_related_field may also raise with a
                    # dict (message_dict) or list (message), so use exc.messages,
                    # which normalizes any construction to a flat list of strings.
                    extract_errors[field] = '; '.join(exc.messages)
                    continue

            # Use the default value, if provided
            if value is None and field in default_values:
                value = default_values[field]

            # If the field provides a set of valid 'choices', use that as a lookup
            if field_type == 'choice' and 'choices' in field_def:
                choices = field_def.get('choices', None)

                if callable(choices):
                    choices = choices()

                # Try to match the provided value against the available choices
                choice_value = None

                for choice in choices:
                    primary_value = choice['value']
                    display_value = choice['display_name']

                    if primary_value == value:
                        choice_value = primary_value
                        # Break on first match against a primary choice value
                        break

                    if display_value == value:
                        choice_value = primary_value

                    elif (
                        str(display_value).lower().strip() == str(value).lower().strip()
                        and choice_value is None
                    ):
                        # Case-insensitive match against display value
                        choice_value = primary_value

                if choice_value is not None:
                    value = choice_value

            data[field] = value

        self.data = data

        if extract_errors:
            self.errors = extract_errors

        if commit:
            self.save()

    def convert_tags_field(self, value) -> list[str]:
        """Convert an imported value into a list of tags.

        Tags are provided as a comma-separated string (e.g. "tag1, tag2"),
        which is how they are handled internally.
        """
        if value is None:
            return []

        items = value if isinstance(value, (list, tuple)) else str(value).split(',')

        return [str(item).strip() for item in items if str(item).strip()]

    def convert_date_field(self, value) -> Optional[str]:
        """Convert an incoming date field to the correct format for the database.

        The value may be a string (CSV / JSON import), or a native date / datetime
        object (Excel import via tablib/openpyxl returns date-formatted cells as
        datetime.datetime objects).
        """
        if value in [None, '']:
            return None

        # Native date / datetime objects (note: datetime is a subclass of date)
        if isinstance(value, date):
            return value.strftime('%Y-%m-%d')

        value = str(value).strip()

        if not value:
            return None

        # Attempt conversion using accepted formats
        date_formats = ['%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%Y/%m/%d']

        for fmt in date_formats:
            try:
                dt = datetime.strptime(value, fmt)

                # If the date is valid, convert it to the standard format and return
                return dt.strftime('%Y-%m-%d')
            except ValueError:
                continue

        # Full ISO-8601 datetime string - e.g. a native datetime which has been
        # round-tripped through DjangoJSONEncoder when row_data was saved
        try:
            return datetime.fromisoformat(value).strftime('%Y-%m-%d')
        except ValueError:
            pass

        # If none of the formats matched, return the original value
        return value

    def lookup_related_field(
        self, field_name: str, value: str, lookup_field: Optional[str] = None
    ) -> Optional[int]:
        """Try to perform lookup against a related field.

        - This is used to convert a human-readable value (e.g. a supplier name) into a database reference (e.g. supplier ID).
        - Reference the value against the related model's allowable import fields

        Arguments:
            field_name: The name of the field to perform the lookup against
            value: The value to be looked up
            lookup_field: If provided, only query this specific model field (skips auto-lookup)

        Returns:
            A primary key value
        """
        if value is None or value == '':
            return value

        if field_name is None or field_name == '':
            return value

        # Use the session lookup cache, if one is active (see DataImportSession.import_data)
        cache = getattr(self.session, '_lookup_cache', None)

        try:
            cache_key = (field_name, lookup_field, value)
            hash(cache_key)
        except TypeError:
            cache = None

        if cache is None:
            return self._lookup_related_field(field_name, value, lookup_field)

        if cache_key not in cache:
            try:
                cache[cache_key] = (
                    self._lookup_related_field(field_name, value, lookup_field),
                    None,
                )
            except DjangoValidationError as exc:
                cache[cache_key] = (None, exc.messages)

        result, error = cache[cache_key]

        if error is not None:
            raise DjangoValidationError(error)

        return result

    def _lookup_related_field(
        self, field_name: str, value: str, lookup_field: Optional[str] = None
    ) -> Optional[int]:
        """Perform the related field lookup - see lookup_related_field()."""
        if field_name in self.related_field_map:
            model = self.related_field_map[field_name]
        else:
            # Cache the related model for this field name
            model = self.related_field_map[field_name] = self.session.get_related_model(
                field_name
            )

        if not model:
            raise DjangoValidationError({
                'session': f'No related model found for field: {field_name}'
            })

        base_filters = (
            self.session.field_filters.get(field_name, {})
            if self.session.field_filters
            else {}
        )

        # Re-validate filters before applying them to the queryset
        # (e.g. sessions created before filter validation was enforced)
        importer.validators.validate_field_filters({field_name: base_filters})

        # Note: The field filters are applied separately to the value lookup (below),
        # as both may refer to the same field (e.g. 'name')

        if lookup_field and type(lookup_field) is str:
            # A specific lookup field has been chosen by the user — query only that field
            try:
                queryset = model.objects.filter(**base_filters).filter(**{
                    lookup_field: value
                })
            except ValueError:
                return value
            except FieldError:
                # Field filters reference a field which does not exist on the related model
                raise DjangoValidationError(
                    _('Invalid filters for field: {field}').format(field=field_name)
                )

            results = list(queryset[:2])

            if len(results) == 1:
                return results[0].pk

            # Zero or multiple results — return raw value and let serializer report the error
            return value

        # Auto-lookup: try pk first, then any model-defined IMPORT_ID_FIELDS
        id_fields = ['pk']

        if custom_id_fields := getattr(model, 'IMPORT_ID_FIELDS', None):
            id_fields += custom_id_fields

        valid_items = set()

        for id_field in id_fields:
            try:
                queryset = model.objects.filter(**base_filters).filter(**{
                    id_field: value
                })
            except ValueError:
                continue
            except FieldError:
                # Field filters reference a field which does not exist on the related model
                raise DjangoValidationError(
                    _('Invalid filters for field: {field}').format(field=field_name)
                )

            # Evaluate at most two results to determine if there is exactly one match
            results = list(queryset[:2])
            if len(results) == 1:
                valid_items.add(results[0].pk)

        if len(valid_items) == 1:
            return valid_items.pop()

        if len(valid_items) > 1:
            raise DjangoValidationError(
                _(
                    'Multiple matches found for value - please ensure the value is unique, or select a specific lookup field'
                )
            )

        # No match found - return the original value and let the serializer validation handle it
        return value

    def serializer_data(self):
        """Construct data object to be sent to the serializer.

        - If available, we use the "default" values provided by the import session
        - If available, we use the "override" values provided by the import session
        """
        data = {}

        data.update(self.default_values)

        if self.data:
            data.update(self.data)

        # Override values take priority, if present
        data.update(self.override_values)

        return data

    def construct_serializer(self, instance=None, request=None):
        """Construct a serializer object for this row."""
        if serializer_class := self.session.serializer_class:
            return serializer_class(
                instance=instance,
                data=self.serializer_data(),
                # When updating an existing instance, treat this as a partial
                # update - fields not present in the imported data should fall
                # back to the existing value on the record, not fail validation
                # or be overwritten with a blank/default value
                partial=instance is not None,
                context={'request': request, 'importing': True},
            )

    def _get_update_instance(self, instance_id, queryset):
        """Fetch the target instance for an update, recording any error against this row.

        Arguments:
            instance_id: The primary key of the instance to fetch
            queryset: The queryset to fetch the instance from (may be locked)

        Returns:
            The fetched instance, or None if it could not be found/resolved
        """
        try:
            return queryset.get(pk=instance_id)
        except self.session.model_class.DoesNotExist:
            self.errors = {
                'non_field_errors': _('No record found with the provided ID')
                + f': {instance_id}'
            }
        except ValueError:
            self.errors = {
                'non_field_errors': _('Invalid ID format provided') + f': {instance_id}'
            }
        except Exception as e:
            self.errors = {'non_field_errors': str(e)}

        return None

    def _process_serializer(
        self, serializer, commit, check_complete: bool = True
    ) -> bool:
        """Run is_valid() against the provided serializer, and save it if requested.

        Arguments:
            serializer: The serializer to validate (and save)
            commit: If True, save the serializer data to the database
            check_complete: If True (and commit is True), check whether the session is complete
        """
        if not serializer:
            self.errors = {
                'non_field_errors': 'No serializer class linked to this import session'
            }
            return False

        result = False

        try:
            result = serializer.is_valid(raise_exception=True)
        except (DjangoValidationError, DRFValidationError) as e:
            self.errors = as_serializer_error(e)
        except Exception as e:
            self._handle_unexpected_error(e, serializer)

        if result:
            self.errors = None

            if commit:
                try:
                    # Use a savepoint, so that a failure part-way through save()
                    # does not leave partial data behind for this row.
                    # Data imports are not recorded in the audit log
                    with transaction.atomic(), disable_auditlog():
                        serializer.save()
                    self.complete = True

                except (DjangoValidationError, DRFValidationError) as e:
                    # Some model checks only run in save() (not in is_valid()),
                    # e.g. "cannot modify parameters of a locked item".
                    # Record the error against this row, rather than aborting
                    # the processing of all remaining rows.
                    self.errors = as_serializer_error(e)
                    result = False

                except Exception as e:
                    # Any other error is recorded against this row (and logged),
                    # so that the remaining rows can still be processed.
                    # The savepoint above has been rolled back, so the enclosing
                    # transaction (if any) remains usable.
                    self._handle_unexpected_error(e, serializer)
                    result = False

        if commit:
            # Persist errors discovered when revalidating against newly imported rows.
            self.save()

            if check_complete:
                self.session.check_complete()

        return result

    def _handle_unexpected_error(self, exc: Exception, serializer) -> None:
        """Record an unexpected (non-validation) error against this row.

        - The error is logged to the database via log_error
        - A validation error is recorded against the row

        Note: This must be called from within an 'except' block,
        as log_error() extracts the traceback from sys.exc_info()

        The exception message is only exposed in DEBUG mode, as unexpected
        errors may contain internal details (e.g. database errors).
        """
        request = serializer.context.get('request') if serializer else None
        user = getattr(request, 'user', None)

        InvenTree.exceptions.log_error(
            f'importer.session.{self.session_id}.row.{self.row_index}',
            scope='importer',
            user_id=getattr(user, 'pk', None),
        )

        if settings.DEBUG:
            detail = str(exc)
        else:
            detail = _('Error details can be found in the admin panel')

        self.errors = {
            'non_field_errors': [
                _('Error importing row') + f' ({type(exc).__name__}): {detail}'
            ]
        }

    def validate(self, commit=False, request=None, check_complete=True) -> bool:
        """Validate the data in this row against the linked serializer.

        Arguments:
            commit: If True, the data is saved to the database (if validation passes)
            request: The request object (if available) for extracting user information
            check_complete: If True (and commit is True), check whether the session is
                complete once this row is saved. When committing a batch of rows,
                pass False and call session.check_complete() once after the batch.

        Returns:
            True if the data is valid, False otherwise

        Raises:
            ValidationError: If the linked serializer is not valid
        """
        if self.complete:
            # Row has already been completed
            return True

        if self.errors:
            # Errors were set during data extraction (e.g. ambiguous FK lookup)
            return False

        if self.session.update_records:
            # Extract the ID field from the data
            instance_id = self.data.get(self.session.ID_FIELD_LABEL, None)

            if not instance_id:
                # Record the error against this row (rather than raising),
                # so that the remaining rows in the session can still be processed
                self.errors = {
                    'non_field_errors': _(
                        'ID is required for updating existing records.'
                    )
                }
                return False

            queryset = self.session.model_class.objects

            if commit:
                # Lock the target row for the duration of the transaction. Without
                # this, another process could modify the record between this read
                # and the serializer.save() call in _process_serializer() - and as
                # save() writes the *entire* instance (not just the fields present
                # in the imported data), that concurrent change would be silently
                # lost (a "lost update" race). The lock is held until the save
                # completes below, so a concurrent writer blocks until this commit
                # finishes rather than racing against it.
                with transaction.atomic():
                    instance = self._get_update_instance(
                        instance_id, queryset.select_for_update()
                    )

                    if instance is None:
                        return False

                    serializer = self.construct_serializer(
                        instance=instance, request=request
                    )
                    return self._process_serializer(
                        serializer, commit, check_complete=check_complete
                    )

            instance = self._get_update_instance(instance_id, queryset)

            if instance is None:
                return False

            serializer = self.construct_serializer(instance=instance, request=request)

        else:
            serializer = self.construct_serializer(request=request)

        return self._process_serializer(
            serializer, commit, check_complete=check_complete
        )
