"""Unit tests for the 'importer' app."""

import datetime
import json
import os
import threading
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import connection
from django.test import TransactionTestCase, skipUnlessDBFeature, tag
from django.urls import reverse

import InvenTree.tasks
from importer.models import DataImportColumnMap, DataImportRow, DataImportSession
from importer.status_codes import DataImportStatusCode
from InvenTree.unit_test import AdminTestCase, InvenTreeAPITestCase, InvenTreeTestCase


class ImporterMixin:
    """Helpers for import tests."""

    def helper_file(self, fn: str) -> ContentFile:
        """Return test data."""
        file_path = os.path.join(os.path.dirname(__file__), 'test_data', fn)

        with open(file_path, encoding='utf-8') as input_file:
            data = input_file.read()

        return ContentFile(data, fn)


class ImporterTest(ImporterMixin, InvenTreeTestCase):
    """Basic tests for file imports."""

    def test_import_session(self):
        """Test creation of a data import session."""
        from company.models import Company

        n = Company.objects.count()

        data_file = self.helper_file('companies.csv')

        session = DataImportSession.objects.create(
            data_file=data_file, model_type='company'
        )

        session.extract_columns()

        # One mapping for each importable field (including 'tags')
        self.assertEqual(session.column_mappings.count(), 15)

        # Check some of the field mappings
        for field, col in [
            ('website', 'Website'),
            ('is_customer', 'Is customer'),
            ('phone', 'Phone number'),
            ('description', 'Company description'),
            ('active', 'Active'),
        ]:
            self.assertTrue(
                session.column_mappings.filter(field=field, column=col).exists()
            )

        # Run the data import
        session.import_data()
        self.assertEqual(session.rows.count(), 12)

        # Check that some data has been imported
        rows = list(session.rows.all())
        self.assertEqual(len(rows), 12)

        for row in rows:
            self.assertIsNotNone(row.data.get('name', None))
            self.assertTrue(row.valid)

            row.validate(commit=True)
            self.assertTrue(row.complete)

        # All rows accepted: rows and mappings are cleared, session is retained
        session.refresh_from_db()
        self.assertEqual(session.rows.count(), 0)
        self.assertEqual(session.column_mappings.count(), 0)

        # Check that the new companies have been created
        self.assertEqual(n + 12, Company.objects.count())

    def test_import_not_audited(self):
        """Records created via a data import are not recorded in the audit log."""
        from audit.models import AuditLogEntry
        from company.models import Company

        content_type = Company.get_content_type()
        n = AuditLogEntry.objects.filter(content_type=content_type).count()

        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'), model_type='company'
        )
        session.extract_columns()
        session.import_data()

        companies = Company.objects.count()

        for row in session.rows.all():
            self.assertTrue(row.validate(commit=True))

        self.assertGreater(Company.objects.count(), companies)
        self.assertEqual(
            AuditLogEntry.objects.filter(content_type=content_type).count(), n
        )

        # Sanity check: companies created outside of the importer *are* recorded
        Company.objects.create(name='Not imported')
        self.assertEqual(
            AuditLogEntry.objects.filter(content_type=content_type).count(), n + 1
        )

    def test_row_data_datetime_serialization(self):
        """Test that row data containing native datetime values can be saved.

        Regression test for a Sentry crash: "Object of type datetime is not JSON
        serializable when serializing dict item 'COMMENT'". Excel imports (via
        tablib/openpyxl) return date-formatted cells as native datetime.datetime
        objects rather than strings. These flow unmodified into row_data, which
        is then persisted via DataImportRow.objects.bulk_create().

        DataImportRow.row_data / data / errors (and the related JSONFields on
        DataImportSession) previously had no `encoder=DjangoJSONEncoder`, so
        Django's JSONField fell back to the plain stdlib json.JSONEncoder, which
        cannot serialize datetime objects - raising a TypeError on save/bulk_create.
        """
        data_file = self.helper_file('companies.csv')

        session = DataImportSession.objects.create(
            data_file=data_file, model_type='company'
        )

        row = DataImportRow(
            session=session,
            row_index=0,
            row_data={'COMMENT': datetime.datetime(2024, 5, 1, 12, 30)},
        )

        # This must not raise: TypeError: Object of type datetime is not JSON serializable
        DataImportRow.objects.bulk_create([row])
        row = DataImportRow.objects.get(session=session, row_index=0)
        assert row.row_data is not None
        self.assertEqual(row.row_data['COMMENT'], '2024-05-01T12:30:00')

    def test_convert_date_field(self):
        """Test conversion of date values for import.

        Regression test for a Sentry crash: "'datetime.datetime' object has no
        attribute 'strip'". Excel imports provide date cells as native datetime
        objects, which convert_date_field() previously assumed to be strings.
        """
        row = DataImportRow(row_index=0, row_data={})

        for value, expected in [
            (None, None),
            ('', None),
            ('   ', None),
            (datetime.datetime(2024, 5, 1, 12, 30), '2024-05-01'),
            (datetime.date(2024, 5, 1), '2024-05-01'),
            # Native datetime after round-trip through DjangoJSONEncoder
            ('2024-05-01T12:30:00', '2024-05-01'),
            (' 2024-05-01 ', '2024-05-01'),
            ('01/05/2024', '2024-05-01'),
            ('2024/05/01', '2024-05-01'),
            ('not a date', 'not a date'),
        ]:
            self.assertEqual(row.convert_date_field(value), expected, msg=value)

    def test_convert_tags_field(self):
        """Test conversion of tag values for import."""
        row = DataImportRow(row_index=0, row_data={})

        for value, expected in [
            (None, []),
            ('', []),
            ('   ', []),
            ('alpha', ['alpha']),
            ('alpha,beta', ['alpha', 'beta']),
            (' alpha , beta ,, ', ['alpha', 'beta']),
            (['alpha', ' beta '], ['alpha', 'beta']),
            (123, ['123']),
        ]:
            self.assertEqual(row.convert_tags_field(value), expected, msg=value)

    def test_import_tags(self):
        """Test that the 'tags' field can be imported from a comma-separated list."""
        from company.models import Company

        data = '\n'.join([
            'Company name,Company description,Tags',
            'Tagged company,First company,"alpha, beta"',
            'Single tag company,Second company,gamma',
            'Untagged company,Third company,',
        ])

        session = DataImportSession.objects.create(
            data_file=ContentFile(data, 'tags.csv'), model_type='company'
        )

        # The tags field is available for import
        fields = session.available_fields()
        self.assertIn('tags', fields)
        self.assertEqual(fields['tags']['type'], 'tags')

        session.extract_columns()

        self.assertTrue(
            session.column_mappings.filter(field='tags', column='Tags').exists()
        )

        session.import_data()
        self.assertEqual(session.rows.count(), 3)

        for row in session.rows.all():
            self.assertTrue(row.valid, msg=row.errors)
            row.validate(commit=True)
            self.assertTrue(row.complete)

        def tags(name):
            return sorted(Company.objects.get(name=name).tags.names())

        self.assertEqual(tags('Tagged company'), ['alpha', 'beta'])
        self.assertEqual(tags('Single tag company'), ['gamma'])
        self.assertEqual(tags('Untagged company'), [])

    def test_column_mapped_once(self):
        """Each data column is automatically mapped to (at most) one field.

        Regression test: the set of already-matched columns was never updated, so a
        column matching the name, label or help text of several fields was mapped to
        all of them - and the duplicate mapping then failed validation when edited.
        """
        fields = {
            'name': {'label': 'Name', 'help_text': 'Company name'},
            # The help text of this field also matches the 'Company name' column,
            # which appears in the file before the 'Contact' column
            'contact': {'label': 'Contact', 'help_text': 'Company name'},
            'description': {'label': 'Description', 'help_text': 'Description'},
        }

        with mock.patch.object(
            DataImportSession, 'available_fields', return_value=fields
        ):
            session = DataImportSession.objects.create(
                data_file=self.helper_file('companies.csv'), model_type='company'
            )

        mappings = {m.field: m.column for m in session.column_mappings.all()}

        assert session.columns is not None
        columns = list(session.columns)
        self.assertLess(columns.index('Company name'), columns.index('Contact'))

        # 'Company name' is mapped to the first matching field only -
        # the next field falls through to its own (label) match
        self.assertEqual(mappings['name'], 'Company name')
        self.assertEqual(mappings['contact'], 'Contact')

        columns = [column for column in mappings.values() if column]
        self.assertEqual(len(columns), len(set(columns)))

    def test_import_header_whitespace(self):
        """Test that column headers with leading/trailing whitespace are handled correctly.

        Regression test: column mappings are built from *stripped* header names, but
        row data was previously extracted using the *raw* (unstripped) headers. If a
        header had surrounding whitespace, the mapped column name would never match a
        key in the row data, so that field was silently skipped during import.
        """
        from company.models import Company

        n = Company.objects.count()

        # Pad each header in the source file with extra whitespace
        raw = self.helper_file('companies.csv').read()
        lines = raw.splitlines()
        headers = [f'  {header}  ' for header in lines[0].split(',')]
        padded_data = '\n'.join([','.join(headers), *lines[1:]])

        data_file = ContentFile(padded_data, 'companies_whitespace.csv')

        session = DataImportSession.objects.create(
            data_file=data_file, model_type='company'
        )

        session.extract_columns()

        # Extracted column names should have whitespace stripped
        for col in session.columns or []:
            self.assertEqual(col, col.strip())

        # Field mappings should be created correctly, against the *stripped* names
        for field, col in [
            ('website', 'Website'),
            ('is_customer', 'Is customer'),
            ('phone', 'Phone number'),
            ('description', 'Company description'),
            ('active', 'Active'),
        ]:
            self.assertTrue(
                session.column_mappings.filter(field=field, column=col).exists()
            )

        # Run the data import
        session.import_data()
        self.assertEqual(session.rows.count(), 12)

        rows = list(session.rows.all())

        # Row data keys must be stripped, to match the mapped column names
        for row in rows:
            for key in row.row_data:
                self.assertEqual(key, key.strip())

        # Find the 'Arrow' row, and check that mapped fields were actually extracted
        arrow_row = next(row for row in rows if row.data.get('name') == 'Arrow')
        self.assertEqual(arrow_row.data.get('website'), 'https://www.arrow.com/')
        self.assertEqual(arrow_row.data.get('description'), 'Arrow Electronics')
        self.assertEqual(arrow_row.data.get('is_customer'), False)

        for row in rows:
            self.assertIsNotNone(row.data.get('name', None))
            self.assertTrue(row.valid)

            row.validate(commit=True)
            self.assertTrue(row.complete)

        # All rows accepted: rows and mappings are cleared, session is retained
        session.refresh_from_db()
        self.assertEqual(session.rows.count(), 0)
        self.assertEqual(session.column_mappings.count(), 0)

        # Check that the new companies have been created
        self.assertEqual(n + 12, Company.objects.count())

    def test_import_encoding(self):
        """Test that non-UTF-8 encoded data files are handled correctly.

        Regression test: CSV files exported from Excel on Windows are commonly
        encoded as cp1252 rather than utf-8. Previously, an unhandled
        UnicodeDecodeError was raised (surfaced to the user as a server error)
        instead of a well-formed ValidationError.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError

        raw = self.helper_file('companies.csv').read()

        # Encode the file data as cp1252, including a character not valid in utf-8
        lines = raw.splitlines()
        lines[1] = lines[1].replace('Arrow Electronics', 'Arrow Electronics \xb2')
        cp1252_data = '\n'.join(lines).encode('cp1252')

        data_file = ContentFile(cp1252_data, 'companies_cp1252.csv')

        session = DataImportSession.objects.create(
            data_file=data_file, model_type='company'
        )

        session.extract_columns()
        session.import_data()

        arrow_row = next(
            row for row in session.rows.all() if row.data.get('name') == 'Arrow'
        )
        self.assertEqual(arrow_row.data.get('description'), 'Arrow Electronics ²')

        # A file containing bytes which are not valid in either utf-8 or cp1252
        # should raise a ValidationError, rather than an unhandled exception
        invalid_data = ContentFile(b'name,website\r\n\x81\x8d,test\r\n', 'invalid.csv')

        with self.assertRaises(DjangoValidationError):
            DataImportSession.objects.create(
                data_file=invalid_data, model_type='company'
            ).extract_columns()

    def test_field_defaults(self):
        """Test default field values.

        Regression test for bug #30 (dev/todo/bugs.md): validate_field_defaults
        must reject any parsed JSON value that isn't actually a dict, not just
        values which fail to parse as JSON at all.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError

        def data_file():
            # full_clean() reads the file eagerly, so each session needs its own
            # freshly-opened (binary) copy
            content = self.helper_file('companies.csv').read()
            return ContentFile(content.encode(), 'companies.csv')

        # A dict value is accepted as-is
        session = DataImportSession(
            data_file=data_file(), model_type='company', field_defaults={'name': 'Test'}
        )
        session.full_clean()

        # A JSON-encoded dict string is also accepted (de-stringified)
        session = DataImportSession(
            data_file=data_file(),
            model_type='company',
            field_defaults='{"name": "Test"}',
        )
        session.full_clean()

        # A JSON-encoded list is valid JSON, but not a dict - must be rejected
        session = DataImportSession(
            data_file=data_file(), model_type='company', field_defaults='[1, 2, 3]'
        )
        with self.assertRaises(DjangoValidationError):
            session.full_clean()

        # Garbage which does not even parse as JSON must also be rejected
        session = DataImportSession(
            data_file=data_file(), model_type='company', field_defaults='not valid json'
        )
        with self.assertRaises(DjangoValidationError):
            session.full_clean()

    def test_update_existing_records(self):
        """Test updating existing records via import, providing only the ID field.

        Regression test for GH #12499: when updating existing records, only the
        primary key should be required. Fields which are not mapped to a column
        (and have no explicit override/default) must:
        - not be flagged as "required" and block the mapping wizard
        - not be auto-populated with a model-level "creation" default
        - not overwrite the existing value on the target record
        """
        from part.models import Part, PartCategory
        from stock.models import StockItem

        category = PartCategory.objects.create(
            name='Update Test Category', description='Test category'
        )
        part = Part.objects.create(
            category=category, name='Update Test Part', description='Test part'
        )

        item = StockItem.objects.create(part=part, quantity=42, batch='Original batch')

        csv_content = f'ID,batch\n{item.pk},Updated batch\n'
        data_file = ContentFile(csv_content, 'stock_update.csv')

        session = DataImportSession.objects.create(
            data_file=data_file, model_type='stockitem', update_records=True
        )

        # Only the 'id' field should be required - 'quantity' and 'part' already
        # exist on the target record, and must not be forced
        required = session.required_fields()
        self.assertIn('id', required)
        self.assertNotIn('quantity', required)
        self.assertNotIn('part', required)

        # No model-level "creation" default should have been auto-populated for
        # 'quantity' - doing so would silently overwrite the existing value
        self.assertNotIn('quantity', session.field_defaults or {})

        # Mapping is valid, even though 'quantity' and 'part' are unmapped
        session.accept_mapping()

        session.refresh_from_db()
        self.assertEqual(session.rows.count(), 1)

        row = session.rows.first()
        self.assertTrue(row.valid)

        # Unmapped fields must not appear in the extracted row data at all
        self.assertNotIn('quantity', row.data)
        self.assertNotIn('part', row.data)

        self.assertTrue(row.validate(commit=True))
        self.assertTrue(row.complete)

        # Existing values for unmapped fields must be preserved
        item.refresh_from_db()
        self.assertEqual(item.quantity, 42)
        self.assertEqual(item.part, part)
        self.assertEqual(item.batch, 'Updated batch')

    def test_update_records_missing_id(self):
        """A row without an ID in update mode is flagged as invalid (without blocking the session)."""
        from part.models import Part, PartCategory
        from stock.models import StockItem

        category = PartCategory.objects.create(
            name='Missing ID Category', description='Test category'
        )
        part = Part.objects.create(
            category=category, name='Missing ID Part', description='Test part'
        )
        item = StockItem.objects.create(part=part, quantity=10, batch='Original')

        csv_content = f'ID,batch\n{item.pk},Updated\n,No ID\n'
        data_file = ContentFile(csv_content, 'stock_missing_id.csv')

        session = DataImportSession.objects.create(
            data_file=data_file, model_type='stockitem', update_records=True
        )

        # Previously, the row without an ID raised an uncaught exception here
        session.accept_mapping()
        session.refresh_from_db()

        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)
        self.assertEqual(session.rows.count(), 2)

        valid_row = session.rows.get(row_index=0)
        invalid_row = session.rows.get(row_index=1)

        self.assertTrue(valid_row.valid)
        self.assertFalse(invalid_row.valid)
        self.assertIn('ID is required', str(invalid_row.errors['non_field_errors']))

        # Re-validating with commit=True must not raise either
        self.assertFalse(invalid_row.validate(commit=True))
        self.assertFalse(invalid_row.complete)

        # The valid row can still be imported
        self.assertTrue(valid_row.validate(commit=True))
        item.refresh_from_db()
        self.assertEqual(item.batch, 'Updated')

    def test_lookup_field_ambiguous_match(self):
        """Test the behavior of lookup_related_field for ambiguous and pinned matches."""
        from django.core.exceptions import ValidationError as DjangoValidationError

        from part.models import Part, PartCategory

        category = PartCategory.objects.create(
            name='Test Category', description='Test category'
        )

        # Two parts which collide under different IMPORT_ID_FIELDS ('IPN' and 'name')
        part_a = Part.objects.create(
            category=category, name='Widget', description='desc', IPN='AMBIG-001'
        )
        Part.objects.create(
            category=category, name='AMBIG-001', description='desc', IPN='WIDGET-002'
        )

        data_file = self.helper_file('companies.csv')
        session = DataImportSession.objects.create(
            data_file=data_file, model_type='stockitem'
        )

        row = DataImportRow(session=session)
        row.related_field_map = {}

        # Auto-lookup (no pinned lookup field) raises, as the value matches two different parts
        with self.assertRaises(DjangoValidationError):
            row.lookup_related_field('part', 'AMBIG-001')

        # Pinning the lookup field to 'IPN' resolves the match unambiguously
        result = row.lookup_related_field('part', 'AMBIG-001', lookup_field='IPN')
        self.assertEqual(result, part_a.pk)

        # Pinning the lookup field to 'name' resolves to the *other* part
        result = row.lookup_related_field('part', 'AMBIG-001', lookup_field='name')
        self.assertNotEqual(result, part_a.pk)

    def test_extract_data_related_field_validation_error(self):
        """Test that extract_data() handles a dict-constructed ValidationError.

        Regression test: django.core.exceptions.ValidationError only exposes a
        `.message` attribute when it was raised with a single message string.
        lookup_related_field can also raise with a dict (e.g. "no related model
        found for field") or a list, in which case `.message` does not exist and
        accessing it raises: AttributeError: 'ValidationError' object has no
        attribute 'message'. extract_data() must use `.messages` instead, which
        normalizes any construction to a flat list of strings.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError

        data_file = self.helper_file('companies.csv')
        session = DataImportSession.objects.create(
            data_file=data_file, model_type='stockitem'
        )

        row = DataImportRow(session=session, row_data={'Website': 'foo'})

        field_mapping = {'part': 'Website'}
        available_fields = {'part': {'type': 'related field'}}

        with mock.patch.object(
            DataImportRow,
            'lookup_related_field',
            side_effect=DjangoValidationError({
                'session': 'No related model found for field: part'
            }),
        ):
            # Must not raise: AttributeError: 'ValidationError' object has no attribute 'message'
            row.extract_data(
                field_mapping=field_mapping,
                available_fields=available_fields,
                commit=False,
            )

        self.assertEqual(row.errors, {'part': 'No related model found for field: part'})

    def test_field_filters_validation(self):
        """Test that field filters cannot be used to traverse related models.

        Field filters are applied as ORM filters against the related model,
        so lookups which traverse relations (or inject Q arguments) must be rejected.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError

        from importer.validators import validate_field_filters

        # Valid filters
        for filters in [
            None,
            {},
            {'part': {}},
            {'part': {'supplier': 1, 'active': True}},
            {'part': {'name': 'abc', 'pk': 1.5, 'category': None}},
        ]:
            validate_field_filters(filters)

        # Invalid filters
        for filters in [
            [],
            {'user': []},
            {'user': {'usersession__session_key__startswith': 'a'}},
            {'user': {'password__startswith': 'pbkdf2'}},
            {'part': {'name__icontains': 'abc'}},
            {'part': {'_negated': True}},
            {'part': {'_connector': 'OR'}},
            {'part': {'pk': 1, 'active': True, '': 1}},
            {'part': {'not a field': 1}},
            {'part': {'active': [True]}},
            {'part': {'active': {'a': 1}}},
        ]:
            with self.assertRaises(DjangoValidationError, msg=str(filters)):
                validate_field_filters(filters)

        # Invalid filters are rejected on save
        session = DataImportSession(
            data_file=self.helper_file('companies.csv'),
            model_type='stockitem',
            field_filters={'part': {'category__parent__name': 'abc'}},
        )

        with self.assertRaises(DjangoValidationError):
            session.save()

        # Filters stored before validation was enforced are rejected at lookup time
        session.field_filters = {}
        session.save()

        DataImportSession.objects.filter(pk=session.pk).update(
            field_filters={'part': {'category__parent__name': 'abc'}}
        )
        session.refresh_from_db()

        row = DataImportRow(session=session, row_data={})
        row.related_field_map = {}

        with self.assertRaises(DjangoValidationError):
            row.lookup_related_field('part', '1')

    def test_field_filters_invalid_field(self):
        """Test that field filters referencing a non-existent field do not crash the import.

        Regression test: an unknown filter key raises a FieldError from the ORM,
        which was not caught by lookup_related_field (only ValueError was handled).
        """
        from django.core.exceptions import ValidationError as DjangoValidationError

        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'),
            model_type='stockitem',
            field_filters={'part': {'not_a_field': 1}},
        )

        row = DataImportRow(session=session, row_data={'Website': '1'})

        # Auto-lookup: error is recorded against the row, rather than raising FieldError
        row.extract_data(
            field_mapping={'part': 'Website'},
            available_fields={'part': {'type': 'related field'}},
            commit=False,
        )

        self.assertEqual(row.errors, {'part': 'Invalid filters for field: part'})

        # Explicit lookup field
        with self.assertRaises(DjangoValidationError):
            row.lookup_related_field('part', '1', lookup_field='name')

    def test_field_filters_same_field(self):
        """Test that a field filter can refer to the same field as the value lookup."""
        from part.models import PartCategory

        category = PartCategory.objects.create(name='Match', description='Test')
        PartCategory.objects.create(name='Other', description='Test')

        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'),
            model_type='part',
            field_filters={'category': {'name': 'Match'}},
        )

        row = DataImportRow(session=session)
        row.related_field_map = {}

        # Both the automatic lookup, and a specific lookup field
        for lookup in [None, 'name']:
            with self.subTest(lookup=lookup):
                self.assertEqual(
                    row.lookup_related_field('category', 'Match', lookup), category.pk
                )

                # This category exists, but is excluded by the filter
                self.assertEqual(
                    row.lookup_related_field('category', 'Other', lookup), 'Other'
                )

    def test_lookup_field_validation(self):
        """Test that DataImportColumnMap.clean() validates the lookup_field value."""
        from django.core.exceptions import ValidationError as DjangoValidationError

        data_file = self.helper_file('companies.csv')
        session = DataImportSession.objects.create(
            data_file=data_file, model_type='stockitem'
        )

        part_mapping = session.column_mappings.get(field='part')
        quantity_mapping = session.column_mappings.get(field='quantity')

        # Valid lookup field for a related (FK) field
        part_mapping.lookup_field = 'IPN'
        part_mapping.save()
        part_mapping.refresh_from_db()
        self.assertEqual(part_mapping.lookup_field, 'IPN')

        # Invalid lookup field (not a valid IMPORT_ID_FIELDS option)
        part_mapping.lookup_field = 'not_a_real_field'
        with self.assertRaises(DjangoValidationError):
            part_mapping.save()

        # lookup_field cannot be set against a non-related field
        quantity_mapping.lookup_field = 'IPN'
        with self.assertRaises(DjangoValidationError):
            quantity_mapping.save()


class DuplicateImportTest(ImporterMixin, InvenTreeTestCase):
    """Tests ensuring that data rows are not duplicated by repeated imports."""

    def helper_session(self) -> DataImportSession:
        """Create a company import session, ready for column mapping."""
        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'), model_type='company'
        )
        self.assertEqual(session.status, DataImportStatusCode.MAPPING.value)
        return session

    def assertNoDuplicateRows(self, session, expected: int):
        """Check that the session has the expected number of unique rows."""
        indices = list(session.rows.values_list('row_index', flat=True))
        self.assertEqual(len(indices), expected)
        self.assertEqual(len(set(indices)), expected)

    def test_accept_mapping_twice(self):
        """The column mapping can only be accepted once."""
        from django.core.exceptions import ValidationError

        session = self.helper_session()

        # Note: The background worker is not running, so the import runs synchronously
        session.accept_mapping()
        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)
        self.assertNoDuplicateRows(session, 12)

        pks = set(session.rows.values_list('pk', flat=True))

        # A repeated request (e.g. a double-click) is rejected
        with self.assertRaises(ValidationError):
            session.accept_mapping()

        # A stale session instance (loaded before the import started) is also rejected
        stale = DataImportSession.objects.get(pk=session.pk)
        stale.status = DataImportStatusCode.MAPPING.value

        with self.assertRaises(ValidationError):
            stale.trigger_data_import()

        # The original rows are untouched
        self.assertEqual(set(session.rows.values_list('pk', flat=True)), pks)

    def test_import_data_repeated(self):
        """Running the import task again (e.g. a duplicated task) is a no-op."""
        session = self.helper_session()

        session.import_data()
        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)
        self.assertNoDuplicateRows(session, 12)
        pks = set(session.rows.values_list('pk', flat=True))

        DataImportSession.objects.get(pk=session.pk).import_data()

        self.assertNoDuplicateRows(session, 12)
        self.assertEqual(set(session.rows.values_list('pk', flat=True)), pks)

    def test_import_data_overlapping(self):
        """Two overlapping import tasks for the same session do not duplicate rows.

        The second task starts (and completes) while the first task is still
        extracting row data - before the first task has written any rows.
        """
        session = self.helper_session()

        original_extract = DataImportRow.extract_data
        nested = []

        def extract_and_start_another_import(row, *args, **kwargs):
            if not nested:
                nested.append(True)
                # Run a complete, separate import while this one is in progress
                DataImportSession.objects.get(pk=session.pk).import_data()
            return original_extract(row, *args, **kwargs)

        with mock.patch.object(
            DataImportRow, 'extract_data', extract_and_start_another_import
        ):
            session.import_data()

        self.assertTrue(nested)
        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)
        self.assertNoDuplicateRows(session, 12)


@skipUnlessDBFeature('has_select_for_update')
class AcceptMappingConcurrencyTest(ImporterMixin, TransactionTestCase):
    """Concurrent requests to accept the column mapping start only one import."""

    def test_concurrent_accept_mapping(self):
        """Two concurrent requests: only one triggers the data import."""
        from django.core.exceptions import ValidationError

        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'), model_type='company'
        )

        # Ensure both threads have passed the initial status check before
        # either one attempts to trigger the import
        barrier = threading.Barrier(2, timeout=5)
        original_required_fields = DataImportSession.required_fields

        def synced_required_fields(instance):
            barrier.wait(timeout=5)
            return original_required_fields(instance)

        results = []

        def accept():
            try:
                DataImportSession.objects.get(pk=session.pk).accept_mapping()
                results.append('ok')
            except ValidationError:
                results.append('rejected')
            except Exception as exc:  # pragma: no cover - surfaced via results
                results.append(exc)
            finally:
                connection.close()

        with mock.patch.object(
            DataImportSession, 'required_fields', synced_required_fields
        ):
            threads = [threading.Thread(target=accept) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)

        self.assertEqual(sorted(results, key=str), ['ok', 'rejected'])

        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)

        indices = list(session.rows.values_list('row_index', flat=True))
        self.assertEqual(len(indices), 12)
        self.assertEqual(len(set(indices)), 12)


@skipUnlessDBFeature('has_select_for_update')
class DataImportRowConcurrencyTest(ImporterMixin, TransactionTestCase):
    """Genuine cross-transaction regression test for row locking during a data-import update.

    Uses two real threads (each with its own database connection) to reproduce the
    lost-update race: two concurrent import rows updating *different* fields on the
    same StockItem could both read the pre-update instance before either had
    committed its save() - and since save() writes the *entire* instance, whichever
    thread committed second would silently discard the first thread's change.

    DataImportRow.validate() now locks the target row (select_for_update, inside
    transaction.atomic()) for the duration of the read-modify-write cycle, so the
    second thread's read is forced to wait until the first thread's transaction
    commits - and therefore sees (and preserves) the first thread's change.
    """

    def setUp(self):
        """Create a single StockItem to update concurrently."""
        super().setUp()

        from part.models import Part, PartCategory
        from stock.models import StockItem

        category = PartCategory.objects.create(
            name='Concurrency Category', description='Test category'
        )
        self.part = Part.objects.create(
            category=category, name='Concurrency Part', description='Test part'
        )
        self.item = StockItem.objects.create(part=self.part, quantity=10)

    def helper_session(self) -> DataImportSession:
        """Construct a minimal DataImportSession configured for stock item updates."""
        return DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'),
            model_type='stockitem',
            update_records=True,
        )

    def test_concurrent_update_does_not_lose_writes(self):
        """Two concurrent updates to different fields must not clobber one another."""
        start_barrier = threading.Barrier(2, timeout=5)
        errors = []

        # Wrap DataImportRow._get_update_instance() so both threads reach the
        # (real, database-level) row lock at the same time - one wins the lock
        # and proceeds through to commit, the other blocks until the winner's
        # transaction completes.
        original_get_update_instance = DataImportRow._get_update_instance

        def synced_get_update_instance(row, instance_id, queryset):
            start_barrier.wait(timeout=5)
            return original_get_update_instance(row, instance_id, queryset)

        def update(field, value):
            try:
                row = DataImportRow(
                    session=self.helper_session(),
                    # 'part' is a required field on StockItemSerializer, so it must
                    # be included even though this row is only actually changing
                    # 'field' - the fix under test is *locking*, not partial-update
                    # support, so we work within the serializer's existing rules
                    data={'id': self.item.pk, 'part': self.part.pk, field: value},
                )
                if not row.validate(commit=True):
                    errors.append(row.errors)
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                errors.append(exc)
            finally:
                connection.close()

        with mock.patch.object(
            DataImportRow, '_get_update_instance', synced_get_update_instance
        ):
            # Note: 'batch' is deliberately avoided here - it has a model-level
            # default (generate_batch_code), and DRF applies a field's default to
            # *any* non-partial update where the field is omitted, regardless of
            # the existing instance value. That's a separate, already-tracked
            # issue (GH #12499) and would confound this test, which is only
            # about proving the row lock closes the read/write race.
            thread_a = threading.Thread(
                target=update, args=('link', 'https://example.com/a')
            )
            thread_b = threading.Thread(
                target=update, args=('packaging', 'packaging-b')
            )

            thread_a.start()
            thread_b.start()
            thread_a.join(timeout=10)
            thread_b.join(timeout=10)

        self.assertEqual(errors, [])

        self.item.refresh_from_db()
        self.assertEqual(self.item.link, 'https://example.com/a')
        self.assertEqual(self.item.packaging, 'packaging-b')


class ImportAPITest(ImporterMixin, InvenTreeAPITestCase):
    """End-to-end tests for the importer API."""

    def test_import(self):
        """Test full import process via the API."""
        from part.models import PartCategory

        N = PartCategory.objects.count()

        url = reverse('api-importer-session-list')

        # Initially the user does not have the right permissions
        self.post(
            url,
            {
                'model_type': 'partcategory',
                'data_file': self.helper_file('part_categories.csv'),
            },
            format='multipart',
            expected_code=403,
        )

        # Assign correct permission to user
        self.assignRole('part_category.add')

        # Load data file
        data_file = self.helper_file('part_categories.csv')

        data = self.post(
            url,
            {'model_type': 'partcategory', 'data_file': data_file},
            format='multipart',
            expected_code=201,
        ).data

        self.assertFalse(data['update_records'])
        self.assertEqual(data['model_type'], 'partcategory')

        # No data has been imported yet
        self.assertEqual(data['row_count'], 0)
        self.assertEqual(data['completed_row_count'], 0)

        field_names = data['available_fields'].keys()

        for fn in ['name', 'default_location', 'description']:
            self.assertIn(fn, field_names)

        self.assertEqual(len(data['columns']), 14)
        for col in ['Name', 'Parent Category', 'Path']:
            self.assertIn(col, data['columns'])

        session_id = data['pk']

        # Accept the field mappings
        url = reverse('api-import-session-accept-fields', kwargs={'pk': session_id})

        self.post(url, expected_code=200)

        session = self.get(
            reverse('api-import-session-detail', kwargs={'pk': session_id})
        ).data

        self.assertEqual(session['row_count'], 5)
        self.assertEqual(session['completed_row_count'], 0)

        # Fetch each row, and validate it
        rows = self.get(
            reverse('api-importer-row-list'), data={'session': session_id}
        ).data

        self.assertEqual(len(rows), 5)

        row_ids = []

        for row in rows:
            row_ids.append(row['pk'])
            self.assertEqual(row['session'], session_id)
            self.assertTrue(row['valid'])
            self.assertFalse(row['complete'])

        # Validate the rows
        url = reverse('api-import-session-accept-rows', kwargs={'pk': session_id})

        self.post(
            url,
            {
                'rows': row_ids[1:]  # Validate all but the first row
            },
        )

        # Update session information
        session = self.get(
            reverse('api-import-session-detail', kwargs={'pk': session_id})
        ).data

        self.assertEqual(session['row_count'], 5)
        self.assertEqual(session['completed_row_count'], 4)

        for idx, row in enumerate(row_ids):
            detail = self.get(
                reverse('api-importer-row-detail', kwargs={'pk': row})
            ).data

            self.assertEqual(detail['session'], session_id)
            self.assertEqual(detail['complete'], idx > 0)

        # Check that there are new database records
        self.assertEqual(PartCategory.objects.count(), N + 4)

    def test_manual_correction_revalidates_import_row(self):
        """Import manually corrected data instead of the invalid CSV value."""
        from part.models import Part
        from stock.models import StockItem

        part = Part.objects.create(
            name='Manual correction test part',
            description='Target part for a corrected import row',
        )
        initial_count = StockItem.objects.count()
        self.assignRole('stock.add')

        # Upload a row containing an invalid part reference.
        session_data = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'stockitem',
                'data_file': ContentFile(
                    'Part,Quantity\nunknown-part,5\n', 'manual_correction.csv'
                ),
            },
            format='multipart',
            expected_code=201,
        ).data
        session_id = session_data['pk']

        # Accept the column mapping to extract and validate the CSV row.
        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        row = DataImportRow.objects.get(session_id=session_id)
        self.assertFalse(row.valid)
        self.assertFalse(row.complete)
        self.assertIn('part', row.errors)
        assert row.row_data is not None
        self.assertEqual(row.row_data['Part'], 'unknown-part')
        self.assertEqual(StockItem.objects.count(), initial_count)

        original_row_data = row.row_data.copy()
        assert row.data is not None
        corrected_data = {**row.data, 'part': part.pk}

        # Correct the part reference through the same API used by the UI.
        response = self.patch(
            reverse('api-importer-row-detail', kwargs={'pk': row.pk}),
            {'data': corrected_data},
            format='json',
            expected_code=200,
        )
        self.assertTrue(response.data['valid'])
        self.assertFalse(response.data['errors'])

        # The correction must persist and clear the previous validation error.
        row.refresh_from_db()
        assert row.data is not None
        self.assertEqual(row.data['part'], part.pk)
        self.assertTrue(row.valid)
        self.assertFalse(row.errors)
        self.assertFalse(row.complete)
        self.assertEqual(row.row_data, original_row_data)
        self.assertEqual(StockItem.objects.count(), initial_count)

        # Confirm the corrected row and check the actual imported record.
        self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
            {'rows': [row.pk]},
            format='json',
            expected_code=201,
        )

        self.assertEqual(StockItem.objects.count(), initial_count + 1)
        item = StockItem.objects.get(part=part)
        self.assertEqual(item.quantity, 5)

    def test_accept_rows_persists_revalidation_errors(self):
        """Expose a row's validation error when an earlier import causes a conflict."""
        from company.models import Company

        initial_count = Company.objects.count()
        self.assignRole('purchase_order.add')

        session_data = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'company',
                'data_file': ContentFile(
                    'name,email,description\n'
                    'Conflicting import company,conflict@example.com,First row\n'
                    'Conflicting import company,conflict@example.com,Second row\n',
                    'conflicting_companies.csv',
                ),
            },
            format='multipart',
            expected_code=201,
        ).data
        session_id = session_data['pk']

        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        first_row, second_row = DataImportRow.objects.filter(
            session_id=session_id
        ).order_by('row_index')
        for row in [first_row, second_row]:
            self.assertTrue(row.valid)
            self.assertFalse(row.errors)
            self.assertFalse(row.complete)

        # Both rows pass initially, but the first import makes the second a duplicate.
        self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
            {'rows': [first_row.pk, second_row.pk]},
            format='json',
            expected_code=201,
        )

        self.assertEqual(Company.objects.count(), initial_count + 1)
        company = Company.objects.get(
            name='Conflicting import company', email='conflict@example.com'
        )
        self.assertEqual(company.description, 'First row')
        first_row.refresh_from_db()
        self.assertTrue(first_row.complete)

        # The UI fetches rows again after acceptance and must see the new error.
        detail = self.get(
            reverse('api-importer-row-detail', kwargs={'pk': second_row.pk})
        ).data
        self.assertFalse(detail['valid'])
        self.assertFalse(detail['complete'])
        self.assertTrue(detail['errors']['non_field_errors'])

    def test_accept_rows_save_error_recorded_against_row(self):
        """An error raised during save() is recorded against the failing row.

        Parameters cannot be saved against a locked part, but this check is only
        performed in Parameter.save() (not during serializer validation).
        The error must be logged against the individual row, and the remaining
        rows must still be imported.
        """
        from common.models import InvenTreeSetting, Parameter, ParameterTemplate
        from part.models import Part

        InvenTreeSetting.set_setting('PART_ENABLE_LOCKING', True)

        template = ParameterTemplate.objects.create(name='Locked import test')
        locked_part = Part.objects.create(
            name='Locked import part', description='Locked', locked=True
        )
        unlocked_part = Part.objects.create(
            name='Unlocked import part', description='Unlocked'
        )

        self.assignRole('part.change')

        session_data = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'parameter',
                'data_file': ContentFile(
                    'template,model_type,model_id,data\n'
                    f'{template.pk},part,{locked_part.pk},1\n'
                    f'{template.pk},part,{unlocked_part.pk},2\n',
                    'locked_parameters.csv',
                ),
            },
            format='multipart',
            expected_code=201,
        ).data
        session_id = session_data['pk']

        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        locked_row, unlocked_row = DataImportRow.objects.filter(
            session_id=session_id
        ).order_by('row_index')

        # Both rows pass serializer validation - the lock is only checked on save
        for row in [locked_row, unlocked_row]:
            self.assertTrue(row.valid, row.errors)
            self.assertFalse(row.complete)

        # The locked row is first, so the second row must still be processed
        self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
            {'rows': [locked_row.pk, unlocked_row.pk]},
            format='json',
            expected_code=201,
        )

        locked_row.refresh_from_db()
        unlocked_row.refresh_from_db()

        self.assertFalse(locked_row.complete)
        self.assertFalse(locked_row.valid)
        assert locked_row.errors is not None
        self.assertIn('non_field_errors', locked_row.errors)
        self.assertIn('locked', str(locked_row.errors['non_field_errors']))

        self.assertTrue(unlocked_row.complete)
        self.assertFalse(unlocked_row.errors)

        self.assertFalse(
            Parameter.objects.filter(
                template=template, model_id=locked_part.pk
            ).exists()
        )
        self.assertTrue(
            Parameter.objects.filter(
                template=template, model_id=unlocked_part.pk
            ).exists()
        )

    def test_accept_rows_unexpected_error_recorded_against_row(self):
        """An unexpected error during save() is logged, and recorded against the row.

        The remaining rows must still be imported.
        """
        from error_report.models import Error

        from company.models import Company
        from company.serializers import CompanySerializer

        self.assignRole('purchase_order.add')

        session_data = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'company',
                'data_file': ContentFile(
                    'name,description\n'
                    'Unexpected error company,First row\n'
                    'Imported company,Second row\n',
                    'unexpected_error.csv',
                ),
            },
            format='multipart',
            expected_code=201,
        ).data
        session_id = session_data['pk']

        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        bad_row, good_row = DataImportRow.objects.filter(
            session_id=session_id
        ).order_by('row_index')

        original_save = CompanySerializer.save

        def flaky_save(serializer, **kwargs):
            if serializer.validated_data.get('name') == 'Unexpected error company':
                raise RuntimeError('Something unexpected happened')
            return original_save(serializer, **kwargs)

        n_errors = Error.objects.count()

        with mock.patch.object(CompanySerializer, 'save', flaky_save):
            self.post(
                reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
                {'rows': [bad_row.pk, good_row.pk]},
                format='json',
                expected_code=201,
            )

        bad_row.refresh_from_db()
        good_row.refresh_from_db()

        # The error is recorded against the failing row
        self.assertFalse(bad_row.complete)
        self.assertFalse(bad_row.valid)
        assert bad_row.errors is not None
        msg = str(bad_row.errors['non_field_errors'])
        self.assertIn('RuntimeError', msg)
        # Exception details are not exposed outside of DEBUG mode
        self.assertNotIn('Something unexpected happened', msg)

        # The error is logged to the database
        self.assertEqual(Error.objects.count(), n_errors + 1)
        error = Error.objects.order_by('-pk').first()
        self.assertTrue(error.path.startswith('importer:'))
        self.assertIn('Something unexpected happened', error.info)

        # The remaining row is still imported
        self.assertTrue(good_row.complete)
        self.assertFalse(
            Company.objects.filter(name='Unexpected error company').exists()
        )
        self.assertTrue(Company.objects.filter(name='Imported company').exists())

    def test_column_mapping_lookup_field(self):
        """Test that the 'lookup_field' option can be specified via the column-mapping API."""
        f = self.helper_file('companies.csv')

        session = DataImportSession.objects.create(
            data_file=f, model_type='stockitem', user=self.user
        )

        self.assignRole('stock.add')

        # available_fields should expose the valid lookup field options for the 'part' FK field
        session_detail = self.get(
            reverse('api-import-session-detail', kwargs={'pk': session.pk})
        ).data
        part_field_info = session_detail['available_fields']['part']
        self.assertIn('lookup_fields', part_field_info)
        self.assertIn('IPN', part_field_info['lookup_fields'])
        self.assertIn('name', part_field_info['lookup_fields'])
        self.assertIn('pk', part_field_info['lookup_fields'])

        part_mapping = session.column_mappings.get(field='part')
        quantity_mapping = session.column_mappings.get(field='quantity')

        mapping_url = reverse(
            'api-importer-mapping-detail', kwargs={'pk': part_mapping.pk}
        )

        # Initially, no lookup field is set (defaults to 'auto')
        data = self.get(mapping_url).data
        self.assertIn(data['lookup_field'], [None, ''])

        # Set a valid lookup field
        data = self.patch(mapping_url, {'lookup_field': 'IPN'}, expected_code=200).data
        self.assertEqual(data['lookup_field'], 'IPN')

        # Confirm it persists
        data = self.get(mapping_url).data
        self.assertEqual(data['lookup_field'], 'IPN')

        # An invalid lookup field is rejected
        self.patch(mapping_url, {'lookup_field': 'not_a_real_field'}, expected_code=400)

        # Clear the lookup field (revert to 'auto')
        data = self.patch(mapping_url, {'lookup_field': None}, expected_code=200).data
        self.assertIn(data['lookup_field'], [None, ''])

        # lookup_field cannot be set against a non-related field
        quantity_url = reverse(
            'api-importer-mapping-detail', kwargs={'pk': quantity_mapping.pk}
        )
        self.patch(quantity_url, {'lookup_field': 'IPN'}, expected_code=400)

    def test_accept_rows_rejects_invalid_batch_without_partial_import(self):
        """Reject a mixed-validity batch without importing any rows."""
        from part.models import Part
        from stock.models import StockItem

        part = Part.objects.create(
            name='Mixed batch test part',
            description='Valid part in a rejected import batch',
        )
        initial_count = StockItem.objects.count()
        self.assignRole('stock.add')

        session_data = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'stockitem',
                'data_file': ContentFile(
                    f'Part,Quantity\n{part.pk},5\nunknown-part,3\n',
                    'mixed_validity.csv',
                ),
            },
            format='multipart',
            expected_code=201,
        ).data
        session_id = session_data['pk']

        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        rows = list(
            DataImportRow.objects.filter(session_id=session_id).order_by('row_index')
        )
        self.assertEqual(len(rows), 2)
        valid_row, invalid_row = rows
        self.assertTrue(valid_row.valid)
        self.assertFalse(valid_row.errors)
        self.assertFalse(invalid_row.valid)
        self.assertIn('part', invalid_row.errors)
        self.assertFalse(valid_row.complete)
        self.assertFalse(invalid_row.complete)
        self.assertEqual(StockItem.objects.count(), initial_count)

        # Put the valid row first to detect partial imports before rejection.
        response = self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
            {'rows': [valid_row.pk, invalid_row.pk]},
            format='json',
            expected_code=400,
        )
        self.assertIn('rows', response.data)
        self.assertTrue(response.data['rows'])

        self.assertEqual(StockItem.objects.count(), initial_count)
        valid_row.refresh_from_db()
        invalid_row.refresh_from_db()
        self.assertFalse(valid_row.complete)
        self.assertFalse(invalid_row.complete)

    def test_accept_rows_checks_complete_once(self):
        """Accepting a batch of rows checks for session completion once, not per row.

        Each row is also only validated (serializer constructed) once.
        """
        from part.models import Part
        from stock.models import StockItem

        part = Part.objects.create(
            name='Batch import part', description='Part for batch row import'
        )
        initial_count = StockItem.objects.count()
        self.assignRole('stock.add')

        n_rows = 10
        data = 'Part,Quantity\n' + ''.join(
            f'{part.pk},{idx + 1}\n' for idx in range(n_rows)
        )

        session_id = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'stockitem',
                'data_file': ContentFile(data, 'batch_rows.csv'),
            },
            format='multipart',
            expected_code=201,
        ).data['pk']

        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        rows = list(DataImportRow.objects.filter(session_id=session_id))
        self.assertEqual(len(rows), n_rows)

        url = reverse('api-import-session-accept-rows', kwargs={'pk': session_id})

        with (
            mock.patch.object(
                DataImportSession,
                'check_complete',
                autospec=True,
                side_effect=DataImportSession.check_complete,
            ) as check_complete,
            mock.patch.object(
                DataImportRow,
                'construct_serializer',
                autospec=True,
                side_effect=DataImportRow.construct_serializer,
            ) as construct_serializer,
        ):
            self.post(
                url,
                {'rows': [row.pk for row in rows]},
                format='json',
                expected_code=201,
            )

        self.assertEqual(check_complete.call_count, 1)
        self.assertEqual(construct_serializer.call_count, n_rows)

        # All rows were imported, and the session is complete
        self.assertEqual(StockItem.objects.count(), initial_count + n_rows)

        session = DataImportSession.objects.get(pk=session_id)
        self.assertEqual(session.status, DataImportStatusCode.COMPLETE.value)

    def test_accept_rows_imports_duplicate_row_ids_once(self):
        """Import each selected row once even when its ID appears repeatedly."""
        from part.models import Part
        from stock.models import StockItem

        part = Part.objects.create(
            name='Duplicate row import part',
            description='Part shared by distinct import rows',
        )
        initial_count = StockItem.objects.count()
        self.assignRole('stock.add')

        session_data = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'stockitem',
                'data_file': ContentFile(
                    f'Part,Quantity\n{part.pk},5\n{part.pk},7\n', 'duplicate_rows.csv'
                ),
            },
            format='multipart',
            expected_code=201,
        ).data
        session_id = session_data['pk']
        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        rows = list(
            DataImportRow.objects.filter(session_id=session_id).order_by('row_index')
        )
        self.assertEqual(len(rows), 2)
        first_row, second_row = rows
        for row in rows:
            self.assertTrue(row.valid)
            self.assertFalse(row.errors)
            self.assertFalse(row.complete)
        self.assertEqual(StockItem.objects.count(), initial_count)

        url = reverse('api-import-session-accept-rows', kwargs={'pk': session_id})
        response = self.post(
            url,
            {'rows': [first_row.pk, second_row.pk, first_row.pk]},
            format='json',
            expected_code=201,
        )
        # The repeated row ID is only counted once
        self.assertEqual(response.data['total'], 2)

        # Both distinct rows must import, but the repeated ID must not add stock.
        self.assertEqual(StockItem.objects.count(), initial_count + 2)
        self.assertEqual(
            list(
                StockItem.objects
                .filter(part=part)
                .order_by('quantity')
                .values_list('quantity', flat=True)
            ),
            [5, 7],
        )

    def test_accept_fields_twice(self):
        """A repeated request to accept the field mapping is rejected."""
        self.assignRole('purchase_order.add')

        session_id = self.post(
            reverse('api-importer-session-list'),
            {'model_type': 'company', 'data_file': self.helper_file('companies.csv')},
            format='multipart',
            expected_code=201,
        ).data['pk']

        url = reverse('api-import-session-accept-fields', kwargs={'pk': session_id})

        self.post(url, expected_code=200)

        response = self.post(url, expected_code=400)
        self.assertIn('already been started', str(response.data['error']))

        self.assertEqual(DataImportRow.objects.filter(session=session_id).count(), 12)

    def test_session_null_characters(self):
        """Test that NUL characters are rejected in the JSON fields of an import session."""
        self.user.is_staff = True
        self.user.save()
        self.assignRole('purchase_order.add')

        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'),
            model_type='company',
            user=self.user,
        )

        url = reverse('api-import-session-detail', kwargs={'pk': session.pk})

        for field in ['field_defaults', 'field_overrides', 'field_filters']:
            for value in [
                {'name': ['a\x00b']},
                # The value may also be supplied as a JSON encoded string
                json.dumps({'name': 'a\x00b'}),
            ]:
                with self.subTest(field=field, value=value):
                    response = self.patch(url, {field: value}, expected_code=400)
                    self.assertIn('Null characters', str(response.data[field]))

    def test_session_list(self):
        """Test API endpoint which details the list of import sessions."""
        url = reverse('api-importer-session-list')

        # Construct a dummy file
        f = self.helper_file('companies.csv')

        for ii in range(5):
            DataImportSession.objects.create(
                data_file=f,
                model_type='company',
                user=self.user if ii % 2 == 0 else None,
            )

        # Staff user should see all sessions
        self.user.is_staff = True
        self.user.save()

        response = self.get(url)
        self.assertEqual(len(response.data), 5)

        # Non-staff user should only see sessions which they own
        self.user.is_staff = False
        self.user.save()

        response = self.get(url)
        self.assertEqual(len(response.data), 3)
        for session in response.data:
            self.assertEqual(session['user'], self.user.pk)

    def test_accept_fields_ownership(self):
        """Test that accept_fields rejects requests for sessions owned by another user."""
        other_user = User.objects.create_user(
            username='other_accept', password='password'
        )

        f = self.helper_file('companies.csv')
        session = DataImportSession.objects.create(
            data_file=f, model_type='company', user=other_user
        )

        url = reverse('api-import-session-accept-fields', kwargs={'pk': session.pk})

        # Non-owner, non-staff should be denied
        self.user.is_staff = False
        self.user.save()
        self.post(url, expected_code=403)

        # Staff should be allowed (subject to model permission)
        # Company is part of the purchase_order ruleset
        self.user.is_staff = True
        self.user.save()
        self.assignRole('purchase_order.add')
        self.post(url, expected_code=200)

    def test_staff_only_models(self):
        """Test that models with IMPORT_REQUIRES_STAFF cannot be imported by non-staff users.

        The importer must enforce the same restrictions as the API endpoints for these models.
        """
        import common.models

        self.user.is_staff = False
        self.user.save()

        url = reverse('api-importer-session-list')

        for model_type in [
            'customunit',
            'projectcode',
            'parametertemplate',
            'inventreecustomuserstatemodel',
        ]:
            # Non-staff user cannot create an import session for a staff-only model
            response = self.post(
                url,
                {
                    'model_type': model_type,
                    'data_file': ContentFile('name\nx', 'x.csv'),
                },
                format='multipart',
                expected_code=400,
            )
            self.assertIn('model_type', response.data)

        # A pre-existing session (e.g. created while the user was staff) cannot be accepted
        self.user.is_staff = True
        self.user.save()

        data = self.post(
            url,
            {
                'model_type': 'customunit',
                'data_file': ContentFile(
                    'name,definition\nimported_unit,2 * kilogram', 'units.csv'
                ),
            },
            format='multipart',
            expected_code=201,
        ).data

        accept_url = reverse(
            'api-import-session-accept-fields', kwargs={'pk': data['pk']}
        )
        accept_rows_url = reverse(
            'api-import-session-accept-rows', kwargs={'pk': data['pk']}
        )

        self.user.is_staff = False
        self.user.save()

        self.post(accept_url, expected_code=403)
        self.post(accept_rows_url, {'rows': []}, expected_code=403)

        # Staff user can accept the mapping
        self.user.is_staff = True
        self.user.save()

        self.post(accept_url, expected_code=200)

        row_ids = list(
            DataImportRow.objects.filter(session__pk=data['pk']).values_list(
                'pk', flat=True
            )
        )
        self.assertEqual(len(row_ids), 1)

        # Non-staff user cannot accept the rows
        self.user.is_staff = False
        self.user.save()

        self.post(accept_rows_url, {'rows': row_ids}, expected_code=403)
        self.assertFalse(
            common.models.CustomUnit.objects.filter(name='imported_unit').exists()
        )

        # Staff user can accept the rows
        self.user.is_staff = True
        self.user.save()

        self.post(accept_rows_url, {'rows': row_ids}, expected_code=201)
        self.assertTrue(
            common.models.CustomUnit.objects.filter(name='imported_unit').exists()
        )

    def test_field_filters_api(self):
        """Test that the API rejects field filters which traverse related models."""
        import json

        self.assignRole('purchase_order.add')

        url = reverse('api-importer-session-list')

        for filters in [
            {'user': {'usersession__session_key__startswith': 'a'}},
            {'user': {'_negated': True}},
        ]:
            response = self.post(
                url,
                {
                    'model_type': 'stockitemtestresult',
                    'data_file': self.helper_file('companies.csv'),
                    'field_filters': json.dumps(filters),
                },
                format='multipart',
                expected_code=400,
            )
            self.assertIn('field_filters', response.data)

        # Simple equality filters are accepted
        data = self.post(
            url,
            {
                'model_type': 'purchaseorderlineitem',
                'data_file': self.helper_file('companies.csv'),
                'field_filters': json.dumps({'part': {'supplier': 1, 'active': True}}),
            },
            format='multipart',
            expected_code=201,
        ).data

        self.assertEqual(
            data['field_filters'], {'part': {'supplier': 1, 'active': True}}
        )

        # Filters cannot be modified to traverse related models after creation
        self.patch(
            reverse('api-import-session-detail', kwargs={'pk': data['pk']}),
            {'field_filters': {'part': {'supplier__name': 'abc'}}},
            expected_code=400,
        )

    def test_model_type_immutable(self):
        """Test that a session's model_type cannot be changed after creation.

        Regression test for a security report (dev/todo/import-retarget.md) where a
        user could create a session against a model they have permission for, then
        retarget it (via PATCH) to a different model they do not have permission for -
        bypassing the permission checks which are resolved against the model type at
        the time they run, rather than the model type the session was created against.
        """
        f = self.helper_file('companies.csv')

        session = DataImportSession.objects.create(
            data_file=f, model_type='company', user=self.user
        )

        # 'company' is part of the 'purchase_order' ruleset
        self.assignRole('purchase_order.add')

        url = reverse('api-import-session-detail', kwargs={'pk': session.pk})

        # Attempting to retarget the session to a different model is rejected
        response = self.patch(url, {'model_type': 'partcategory'}, expected_code=400)
        self.assertIn('model_type', response.data)

        session.refresh_from_db()
        self.assertEqual(session.model_type, 'company')

        # Re-submitting the *same* model_type value is not treated as a change
        self.patch(url, {'model_type': 'company'}, expected_code=200)

    def test_retarget_permission_bypass(self):
        """Test that retargeting a session cannot be used to bypass model permissions.

        Regression test for a security report (dev/todo/import-retarget.md):
        a user with permission for one model (e.g. purchase orders) must not be able
        to accept the field mapping for that model, then retarget the session to a
        different model (e.g. part categories) for which they have no permission.
        """
        from part.models import PartCategory
        from users.permissions import check_user_permission

        f = self.helper_file('companies.csv')

        session = DataImportSession.objects.create(
            data_file=f, model_type='company', user=self.user
        )

        # Grant permission for 'company' (via the 'purchase_order' ruleset) only
        self.assignRole('purchase_order.add')

        # Sanity check: the user has no part_category permissions
        self.assertFalse(check_user_permission(self.user, PartCategory, 'change'))

        # The user is permitted to accept the field mapping for the model they have access to
        accept_fields_url = reverse(
            'api-import-session-accept-fields', kwargs={'pk': session.pk}
        )
        self.post(accept_fields_url, expected_code=200)

        # Attempting to retarget the session to 'partcategory' must be rejected
        detail_url = reverse('api-import-session-detail', kwargs={'pk': session.pk})
        self.patch(detail_url, {'model_type': 'partcategory'}, expected_code=400)

        session.refresh_from_db()
        self.assertEqual(session.model_type, 'company')

    def test_accept_rows_ownership(self):
        """Test that accept_rows rejects requests for sessions owned by another user."""
        other_user = User.objects.create_user(
            username='other_accept_rows', password='password'
        )

        f = self.helper_file('companies.csv')
        session = DataImportSession.objects.create(
            data_file=f, model_type='company', user=other_user
        )
        session.extract_columns()

        url = reverse('api-import-session-accept-rows', kwargs={'pk': session.pk})

        self.user.is_staff = False
        self.user.save()
        self.post(url, {'rows': []}, expected_code=403)

        # Staff can reach the endpoint (rows list is empty so validation rejects with 400, not 403)
        # Company is part of the purchase_order ruleset
        self.user.is_staff = True
        self.user.save()
        self.assignRole('purchase_order.add')
        self.post(url, {'rows': []}, expected_code=400)

    def test_session_cleanup_on_complete(self):
        """Test that a completed import session deletes itself and all associated data."""
        self.assignRole('part_category.add')

        url = reverse('api-importer-session-list')
        data_file = self.helper_file('part_categories.csv')

        data = self.post(
            url,
            {'model_type': 'partcategory', 'data_file': data_file},
            format='multipart',
        ).data

        session_id = data['pk']
        session_pk = session_id

        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        rows = self.get(
            reverse('api-importer-row-list'), data={'session': session_id}
        ).data
        row_ids = [r['pk'] for r in rows]
        self.assertGreater(len(row_ids), 0)

        # Confirm rows and mappings exist before acceptance
        self.assertTrue(DataImportRow.objects.filter(session_id=session_pk).exists())
        self.assertTrue(
            DataImportColumnMap.objects.filter(session_id=session_pk).exists()
        )

        # Accept all rows — this should trigger cleanup of rows and mappings
        self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
            {'rows': row_ids},
        )

        # Rows and column mappings must be cleared
        self.assertFalse(DataImportRow.objects.filter(session_id=session_pk).exists())
        self.assertFalse(
            DataImportColumnMap.objects.filter(session_id=session_pk).exists()
        )

        # Session itself is retained as an audit record with COMPLETE status
        from importer.models import DataImportSession
        from importer.status_codes import DataImportStatusCode

        session_obj = DataImportSession.objects.get(pk=session_pk)
        self.assertEqual(session_obj.status, DataImportStatusCode.COMPLETE.value)

        detail = self.get(
            reverse('api-import-session-detail', kwargs={'pk': session_id}),
            expected_code=200,
        ).data
        self.assertEqual(detail['row_count'], 0)
        self.assertEqual(detail['completed_row_count'], 0)

    def test_row_and_mapping_ownership(self):
        """Test that DataImportRow and DataImportColumnMap endpoints filter by session ownership."""
        f = self.helper_file('companies.csv')

        other_user = User.objects.create_user(
            username='other_importer', password='password'
        )

        # Session owned by self.user
        session_mine = DataImportSession.objects.create(
            data_file=f, model_type='company', user=self.user
        )
        session_mine.extract_columns()

        # Session owned by another user
        f2 = self.helper_file('companies.csv')
        session_other = DataImportSession.objects.create(
            data_file=f2, model_type='company', user=other_user
        )
        session_other.extract_columns()

        row_list_url = reverse('api-importer-row-list')
        mapping_list_url = reverse('api-importer-mapping-list')

        # Non-staff: should only see rows/mappings from own session
        self.user.is_staff = False
        self.user.save()

        rows = self.get(row_list_url).data
        for row in rows:
            self.assertEqual(row['session'], session_mine.pk)

        mappings = self.get(mapping_list_url).data
        for mapping in mappings:
            self.assertEqual(mapping['session'], session_mine.pk)

        # Detail endpoint: own session's row/mapping should be accessible
        own_row = DataImportRow.objects.filter(session=session_mine).first()
        other_row = DataImportRow.objects.filter(session=session_other).first()

        if own_row:
            self.get(
                reverse('api-importer-row-detail', kwargs={'pk': own_row.pk}),
                expected_code=200,
            )
        if other_row:
            self.get(
                reverse('api-importer-row-detail', kwargs={'pk': other_row.pk}),
                expected_code=404,
            )

        own_mapping = DataImportColumnMap.objects.filter(session=session_mine).first()
        other_mapping = DataImportColumnMap.objects.filter(
            session=session_other
        ).first()

        if own_mapping:
            self.get(
                reverse('api-importer-mapping-detail', kwargs={'pk': own_mapping.pk}),
                expected_code=200,
            )
        if other_mapping:
            self.get(
                reverse('api-importer-mapping-detail', kwargs={'pk': other_mapping.pk}),
                expected_code=404,
            )

        # Staff user: should see rows/mappings from all sessions
        self.user.is_staff = True
        self.user.save()

        all_row_pks = set(DataImportRow.objects.values_list('pk', flat=True))
        response_rows = self.get(row_list_url).data
        self.assertEqual({r['pk'] for r in response_rows}, all_row_pks)

        all_mapping_pks = set(DataImportColumnMap.objects.values_list('pk', flat=True))
        response_mappings = self.get(mapping_list_url).data
        self.assertEqual({m['pk'] for m in response_mappings}, all_mapping_pks)


class AdminTest(ImporterMixin, AdminTestCase):
    """Tests for the admin interface integration."""

    def test_admin(self):
        """Test the admin URL."""
        data_file = self.helper_file('companies.csv')

        session = self.helper(
            model=DataImportSession,
            model_kwargs={'data_file': data_file, 'model_type': 'company'},
        )
        self.helper(model=DataImportRow, model_kwargs={'session_id': session.id})

    def test_admin_does_not_modify_model_fields(self):
        """Rendering a session in the admin must not change the (shared) model fields.

        Regression test: the column mapping inline set the choices of the
        DataImportColumnMap.column model field to the columns of the displayed session.
        As model fields are shared by the whole process, model validation then
        rejected the columns of every other import session - so updating a column
        mapping via the API failed with "Value '...' is not a valid choice".
        """
        column_field = DataImportColumnMap._meta.get_field('column')
        model_type_field = DataImportSession._meta.get_field('model_type')

        column_choices = column_field.choices
        model_type_choices = model_type_field.choices

        # Display a session (and its column mappings) in the admin
        session = self.helper(
            model=DataImportSession,
            model_kwargs={
                'data_file': self.helper_file('companies.csv'),
                'model_type': 'company',
            },
        )
        self.assertTrue(session.column_mappings.exists())

        self.assertEqual(column_field.choices, column_choices)
        self.assertEqual(model_type_field.choices, model_type_choices)

        # A column mapping of another session (with other columns) can still be updated
        other = DataImportSession.objects.create(
            data_file=self.helper_file('part_categories.csv'),
            model_type='partcategory',
            user=self.user,
        )

        self.assertNotEqual(set(other.columns), set(session.columns))

        mapping = other.column_mappings.get(field='name')
        mapping.column = 'Name'
        mapping.full_clean()
        mapping.save()


class ImportRowsTaskTest(ImporterMixin, InvenTreeAPITestCase):
    """Tests for importing rows via the background worker."""

    roles = ['purchase_order.add', 'part.add']

    def helper_session(self, model_type: str, data: str) -> int:
        """Create an import session, and accept the column mapping."""
        session_id = self.post(
            reverse('api-importer-session-list'),
            {'model_type': model_type, 'data_file': ContentFile(data, 'data.csv')},
            format='multipart',
            expected_code=201,
        ).data['pk']

        self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=200,
        )

        return session_id

    def helper_rows(self, session_id: int) -> list[int]:
        """Return the IDs of all rows in the session."""
        return list(
            DataImportRow.objects
            .filter(session_id=session_id)
            .order_by('row_index')
            .values_list('pk', flat=True)
        )

    def helper_companies(self, n: int = 3) -> int:
        """Create a company import session with n rows."""
        data = 'name,description\n' + ''.join(
            f'Task import company {i},Row {i}\n' for i in range(n)
        )
        return self.helper_session('company', data)

    def test_accept_rows_offloaded(self):
        """Accepting rows offloads the import to the background worker."""
        from common.models import DataOutput
        from company.models import Company
        from importer.tasks import import_rows

        session_id = self.helper_companies(3)
        row_ids = self.helper_rows(session_id)

        with mock.patch('InvenTree.tasks.offload_task') as offload:
            response = self.post(
                reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
                {'rows': row_ids},
                format='json',
                expected_code=201,
            )

        # The response is a DataOutput object, which is not yet complete
        data = response.data
        self.assertEqual(data['output_type'], 'import')
        self.assertEqual(data['total'], 3)
        self.assertEqual(data['progress'], 0)
        self.assertFalse(data['complete'])
        self.assertEqual(data['user'], self.user.pk)

        # No data has been imported by the request itself
        self.assertFalse(
            Company.objects.filter(name__startswith='Task import').exists()
        )

        offload.assert_called_once()
        args, kwargs = offload.call_args
        self.assertEqual(
            args, (import_rows, session_id, row_ids, data['pk'], self.user.pk)
        )
        self.assertEqual(kwargs, {'group': 'importer'})

        # Now run the task (as the background worker would)
        import_rows(*args[1:])

        output = DataOutput.objects.get(pk=data['pk'])
        self.assertTrue(output.complete)
        self.assertEqual(output.progress, 3)
        self.assertIsNone(output.errors)

        self.assertEqual(
            Company.objects.filter(name__startswith='Task import').count(), 3
        )

        # The progress can be monitored via the API
        detail = self.get(
            reverse('api-data-output-detail', kwargs={'pk': data['pk']})
        ).data
        self.assertTrue(detail['complete'])
        self.assertEqual(detail['progress'], 3)

    def test_accept_rows_sync(self):
        """Without a background worker, the task is run within the request."""
        from company.models import Company

        session_id = self.helper_companies(2)

        response = self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
            {'rows': self.helper_rows(session_id)},
            format='json',
            expected_code=201,
        )

        self.assertTrue(response.data['complete'])
        self.assertEqual(response.data['progress'], 2)
        self.assertEqual(
            Company.objects.filter(name__startswith='Task import').count(), 2
        )

        # All rows were imported, so the session is complete
        session = DataImportSession.objects.get(pk=session_id)
        self.assertEqual(session.status, DataImportStatusCode.COMPLETE.value)

    def test_progress(self):
        """Progress is updated as each row is imported."""
        from common.models import DataOutput
        from importer.tasks import import_rows

        session_id = self.helper_companies(4)
        row_ids = self.helper_rows(session_id)

        output = DataOutput.objects.create(user=self.user, total=4)

        observed = []
        original_validate = DataImportRow.validate

        def validate(row, *args, **kwargs):
            # Note: validate() is also called (without commit) when the row is saved
            if kwargs.get('commit'):
                observed.append(DataOutput.objects.get(pk=output.pk).progress)
            return original_validate(row, *args, **kwargs)

        with mock.patch.object(DataImportRow, 'validate', validate):
            import_rows(session_id, row_ids, output.pk, self.user.pk)

        self.assertEqual(observed, [0, 1, 2, 3])

        output.refresh_from_db()
        self.assertTrue(output.complete)
        self.assertEqual(output.progress, 4)

    def test_offloaded_tasks_batched(self):
        """Background tasks triggered by imported rows are batched and de-duplicated.

        Regression test: each row previously offloaded its own tasks individually
        (each scanning the entire worker queue for duplicates), so that importing
        many rows for the same parent object (e.g. BOM lines for one assembly)
        queued the same follow-up task once per row.
        """
        from django_q.models import OrmQ

        from common.models import DataOutput
        from importer.tasks import import_rows

        session_id = self.helper_companies(5)
        row_ids = self.helper_rows(session_id)

        output = DataOutput.objects.create(user=self.user, total=5)

        original_validate = DataImportRow.validate

        def validate(row, *args, **kwargs):
            if kwargs.get('commit'):
                # Every row triggers the same follow-up task
                InvenTree.tasks.offload_task(
                    'dummy_module.follow_up', session_id, force_async=True
                )
            return original_validate(row, *args, **kwargs)

        OrmQ.objects.all().delete()

        with (
            self.captureOnCommitCallbacks(execute=True),
            mock.patch.object(DataImportRow, 'validate', validate),
        ):
            import_rows(session_id, row_ids, output.pk, self.user.pk)

            # Nothing is offloaded until the batch is flushed
            self.assertEqual(OrmQ.objects.count(), 0)

        tasks = [t for t in OrmQ.objects.all() if t.func() == 'dummy_module.follow_up']
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].args(), (session_id,))

        output.refresh_from_db()
        self.assertTrue(output.complete)

    def test_repeated_task(self):
        """Running the task again does not import rows a second time."""
        from common.models import DataOutput
        from company.models import Company
        from importer.tasks import import_rows

        session_id = self.helper_companies(3)
        row_ids = self.helper_rows(session_id)

        # Import a single row first
        first = DataOutput.objects.create(user=self.user, total=1)
        import_rows(session_id, row_ids[:1], first.pk, self.user.pk)

        # A completed task is not run again
        with mock.patch.object(DataImportRow, 'validate') as validate:
            import_rows(session_id, row_ids[:1], first.pk, self.user.pk)
            validate.assert_not_called()

        # A new task (including the already imported row) skips the completed row
        second = DataOutput.objects.create(user=self.user, total=3)
        import_rows(session_id, row_ids, second.pk, self.user.pk)

        second.refresh_from_db()
        self.assertTrue(second.complete)
        self.assertEqual(second.progress, 3)
        self.assertEqual(
            Company.objects.filter(name__startswith='Task import').count(), 3
        )

    def test_rows_from_other_session(self):
        """The task only imports rows which belong to the specified session."""
        from common.models import DataOutput
        from company.models import Company
        from importer.tasks import import_rows

        session_id = self.helper_companies(1)
        other_session_id = self.helper_companies(1)

        output = DataOutput.objects.create(user=self.user, total=1)
        import_rows(
            session_id, self.helper_rows(other_session_id), output.pk, self.user.pk
        )

        self.assertFalse(
            Company.objects.filter(name__startswith='Task import').exists()
        )

    def test_task_failure(self):
        """An unexpected error is logged, and reported via the DataOutput."""
        from error_report.models import Error

        from common.models import DataOutput
        from company.models import Company
        from importer.tasks import import_rows

        session_id = self.helper_companies(3)
        row_ids = self.helper_rows(session_id)

        output = DataOutput.objects.create(user=self.user, total=3)
        original_validate = DataImportRow.validate

        def validate(row, *args, **kwargs):
            if row.pk == row_ids[1]:
                raise RuntimeError('Something went wrong')
            return original_validate(row, *args, **kwargs)

        n_errors = Error.objects.count()

        with mock.patch.object(DataImportRow, 'validate', validate):
            import_rows(session_id, row_ids, output.pk, self.user.pk)

        output.refresh_from_db()
        self.assertFalse(output.complete)
        self.assertEqual(output.progress, 1)
        self.assertEqual(output.errors, {'error': 'Something went wrong'})

        self.assertEqual(Error.objects.count(), n_errors + 1)

        # The first row was imported, the remaining rows were not
        self.assertEqual(
            Company.objects.filter(name__startswith='Task import').count(), 1
        )

    def test_missing_user(self):
        """The task fails if the requesting user no longer exists."""
        from common.models import DataOutput
        from importer.tasks import import_rows

        session_id = self.helper_companies(1)

        output = DataOutput.objects.create(total=1)
        import_rows(session_id, self.helper_rows(session_id), output.pk, 999999)

        output.refresh_from_db()
        self.assertFalse(output.complete)
        self.assertIn('error', output.errors)

    def test_parameter_import_user(self):
        """The requesting user is available to the serializer in the background task.

        The Parameter serializer requires the request user, which is recorded
        against each imported parameter.
        """
        from common.models import DataOutput, Parameter, ParameterTemplate
        from importer.tasks import import_rows
        from part.models import Part

        template = ParameterTemplate.objects.create(name='Task import template')
        part = Part.objects.create(name='Task import part', description='Part')

        session_id = self.helper_session(
            'parameter',
            f'template,model_type,model_id,data\n{template.pk},part,{part.pk},123\n',
        )

        output = DataOutput.objects.create(user=self.user, total=1)
        import_rows(session_id, self.helper_rows(session_id), output.pk, self.user.pk)

        output.refresh_from_db()
        self.assertTrue(output.complete, output.errors)

        parameter = Parameter.objects.get(template=template, model_id=part.pk)
        self.assertEqual(parameter.data, '123')
        self.assertEqual(parameter.updated_by, self.user)


class LargeImportTest(ImporterMixin, InvenTreeTestCase):
    """Regression tests for importing a very large data file.

    The data file simply updates the 'link' field of existing parts.
    """

    DATA_FILE = 'part_links_large.csv'

    # ID of the first part in the data file
    FIRST_ID = 1_000_001

    # Upper limit on the number of database queries required to import each row
    MAX_QUERIES_PER_ROW = 20

    def helper_import(self, n_rows: int):
        """Import the first n_rows of the data file, and check the results.

        Returns:
            The list of database queries executed by the background task
        """
        from common.models import DataOutput
        from importer.tasks import import_rows
        from part.models import Part

        lines = self.helper_file(self.DATA_FILE).read().splitlines()
        data = '\n'.join(lines[: n_rows + 1])
        expected = dict(line.split(',') for line in lines[1 : n_rows + 1])
        self.assertEqual(len(expected), n_rows)

        Part.objects.bulk_create([
            Part(
                pk=self.FIRST_ID + idx,
                name=f'Large import {idx}',
                description='Large import test',
                tree_id=self.FIRST_ID + idx,
                level=0,
                lft=1,
                rght=2,
            )
            for idx in range(n_rows)
        ])

        session = DataImportSession.objects.create(
            data_file=ContentFile(data, self.DATA_FILE),
            model_type='part',
            user=self.user,
            update_records=True,
        )
        session.import_data()
        self.assertEqual(session.rows.filter(valid=True).count(), n_rows)

        row_ids = list(session.rows.order_by('row_index').values_list('pk', flat=True))
        output = DataOutput.objects.create(user=self.user, total=n_rows)

        # Note: Django only retains a limited number of queries (see queries_limit),
        # so the queries are counted with a wrapper, rather than CaptureQueriesContext
        queries = []

        def record_query(execute, sql, params, many, context):
            queries.append(sql)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(record_query):
            import_rows(session.pk, row_ids, output.pk, self.user.pk)

        output.refresh_from_db()
        self.assertTrue(output.complete, output.errors)
        self.assertEqual(output.progress, n_rows)

        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.COMPLETE.value)
        self.assertEqual(session.completed_row_count_history, n_rows)

        # Every part has been updated with the matching link
        links = Part.objects.filter(pk__gte=self.FIRST_ID).values_list('pk', 'link')
        self.assertEqual({str(pk): link for pk, link in links}, expected)

        return queries

    def helper_check_queries(self, queries: list, n_rows: int):
        """Check that the number of database queries is acceptable."""
        self.assertLess(len(queries), n_rows * self.MAX_QUERIES_PER_ROW)

        # Data which is common to every row must not be fetched again for each row
        for table in ['plugin_pluginconfig', 'importer_dataimportsession']:
            n = len([q for q in queries if f'FROM "{table}"' in q.replace('`', '"')])
            self.assertLess(n, 10, f'{n} queries against {table}')

    def test_data_file(self):
        """The data file contains the maximum number of rows, and can be loaded."""
        from importer.operations import load_data_file
        from importer.validators import IMPORTER_MAX_ROWS

        dataset = load_data_file(self.helper_file(self.DATA_FILE))

        self.assertEqual(dataset.headers, ['id', 'link'])
        self.assertEqual(len(dataset), IMPORTER_MAX_ROWS)

    def test_query_count(self):
        """The number of queries per row is limited (using part of the data file)."""
        n_rows = 100
        self.helper_check_queries(self.helper_import(n_rows), n_rows)

    @tag('performance_test')
    def test_full_import(self):
        """Import the entire data file."""
        from importer.validators import IMPORTER_MAX_ROWS

        self.helper_check_queries(
            self.helper_import(IMPORTER_MAX_ROWS), IMPORTER_MAX_ROWS
        )


class ImportPermissionTest(ImporterMixin, InvenTreeAPITestCase):
    """Tests for the permissions required to import data.

    - Importing new records requires 'add' permission for the target model
    - Updating existing records requires 'change' permission for the target model
    """

    def create_session(self, update_records: bool = False, expected_code=201):
        """Create a company import session via the API."""
        return self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'company',
                'data_file': self.helper_file('companies.csv'),
                'update_records': update_records,
            },
            format='multipart',
            expected_code=expected_code,
        )

    def accept_fields(self, session_id: int, expected_code=200):
        """Accept the field mapping for an import session."""
        return self.post(
            reverse('api-import-session-accept-fields', kwargs={'pk': session_id}),
            expected_code=expected_code,
        )

    def test_create_requires_add(self):
        """A user with only 'change' permission cannot import new records."""
        from company.models import Company

        self.assignRole('purchase_order.change')

        response = self.create_session(expected_code=403)
        self.assertIn('permission', str(response.data))

        # An existing session (e.g. created before the permission was removed)
        # cannot be processed either
        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'),
            model_type='company',
            user=self.user,
        )

        self.assertFalse(session.check_import_permission(self.user))
        self.accept_fields(session.pk, expected_code=403)

        # Stage the rows directly, and attempt to accept them
        session.import_data()
        row_ids = list(session.rows.values_list('pk', flat=True))
        self.assertGreater(len(row_ids), 0)

        n = Company.objects.count()

        self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session.pk}),
            {'rows': row_ids},
            format='json',
            expected_code=403,
        )

        self.assertEqual(Company.objects.count(), n)

        # With 'add' permission, the import can proceed
        self.assignRole('purchase_order.add')
        self.assertTrue(session.check_import_permission(self.user))
        self.create_session(expected_code=201)

    def test_update_requires_change(self):
        """Updating existing records only requires 'change' permission.

        Note: 'add' permission always implies 'change' (see RuleSet.save),
        so there is no "add only" case to test here.
        """
        self.assignRole('purchase_order.change')

        session_id = self.create_session(update_records=True).data['pk']
        self.accept_fields(session_id)

    def test_update_records_switch(self):
        """Switching a session from 'update' to 'create' requires 'add' access."""
        from company.models import Company

        self.assignRole('purchase_order.change')

        session_id = self.create_session(update_records=True).data['pk']

        url = reverse('api-import-session-detail', kwargs={'pk': session_id})

        # Switching to create new records is denied
        self.patch(url, {'update_records': False}, expected_code=403)

        session = DataImportSession.objects.get(pk=session_id)
        self.assertTrue(session.update_records)

        # Other changes to the session are still allowed
        self.patch(url, {'field_defaults': {'description': 'abc'}}, expected_code=200)

        # Even if the session is switched to 'create' mode outside the API,
        # rows cannot be imported without 'add' permission
        session.update_records = False
        session.save()
        session.import_data()

        row_ids = list(session.rows.values_list('pk', flat=True))
        self.assertGreater(len(row_ids), 0)

        n = Company.objects.count()

        self.post(
            reverse('api-import-session-accept-rows', kwargs={'pk': session_id}),
            {'rows': row_ids},
            format='json',
            expected_code=403,
        )

        self.assertEqual(Company.objects.count(), n)


class ImportLookupCacheTest(ImporterMixin, InvenTreeTestCase):
    """Tests for caching of related field lookups while loading a data file."""

    def helper_session(self, rows: list[str]) -> DataImportSession:
        """Create a part import session from the provided CSV rows, ready to load."""
        data = '\n'.join(['Name,Description,Category', *rows])

        session = DataImportSession.objects.create(
            data_file=ContentFile(data, 'parts.csv'), model_type='part'
        )

        self.assertEqual(session.field_mapping['category'], 'Category')

        DataImportSession.objects.filter(pk=session.pk).update(
            status=DataImportStatusCode.IMPORTING.value
        )
        session.refresh_from_db()

        return session

    def test_lookup_cached_per_value(self):
        """Each distinct related value is only looked up once per load."""
        from part.models import PartCategory

        widgets = PartCategory.objects.create(name='Widgets')
        gadgets = PartCategory.objects.create(name='Gadgets')

        session = self.helper_session([
            *[f'Widget {idx},A widget,Widgets' for idx in range(20)],
            *[f'Gadget {idx},A gadget,Gadgets' for idx in range(10)],
        ])

        with mock.patch.object(
            DataImportRow,
            '_lookup_related_field',
            autospec=True,
            side_effect=DataImportRow._lookup_related_field,
        ) as lookup:
            session.import_data()

        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)

        # One lookup for each distinct category name
        self.assertEqual(lookup.call_count, 2)

        rows = list(session.rows.order_by('row_index'))
        self.assertEqual(len(rows), 30)

        for row in rows[:20]:
            self.assertEqual(row.data['category'], widgets.pk)
            self.assertTrue(row.valid)

        for row in rows[20:]:
            self.assertEqual(row.data['category'], gadgets.pk)
            self.assertTrue(row.valid)

        # The lookup cache only exists for the duration of the load
        self.assertIsNone(session._lookup_cache)

    def test_lookup_cached_error(self):
        """A lookup error is cached, and recorded against every row which uses that value."""
        from part.models import PartCategory

        # Two categories which match the same value, via different ID fields:
        # one by primary key, and the other by name
        other = PartCategory.objects.create(name='Other')
        ambiguous_value = str(other.pk)
        PartCategory.objects.create(name=ambiguous_value)

        session = self.helper_session([
            f'Part {idx},A part,{ambiguous_value}' for idx in range(5)
        ])

        with mock.patch.object(
            DataImportRow,
            '_lookup_related_field',
            autospec=True,
            side_effect=DataImportRow._lookup_related_field,
        ) as lookup:
            session.import_data()

        self.assertEqual(lookup.call_count, 1)

        rows = list(session.rows.all())
        self.assertEqual(len(rows), 5)

        for row in rows:
            self.assertFalse(row.valid)
            self.assertIn('Multiple matches found', row.errors['category'])

    def test_lookup_not_cached_outside_load(self):
        """Lookups outside of a data load (e.g. a single row) are not cached."""
        from part.models import PartCategory

        category = PartCategory.objects.create(name='Widgets')

        session = self.helper_session(['Widget,A widget,Widgets'])

        row = DataImportRow(session=session)
        row.related_field_map = {}

        self.assertEqual(row.lookup_related_field('category', 'Widgets'), category.pk)

        # The category is renamed - a fresh lookup sees the change
        category.name = 'Renamed'
        category.save()

        self.assertEqual(row.lookup_related_field('category', 'Widgets'), 'Widgets')

    def test_temporary_session_cache(self):
        """Values are cached within a temporary session cache, which is removed on exit."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from InvenTree.cache import (
            create_session_cache,
            delete_session_cache,
            get_cached_content_types,
            get_session_cache,
            set_session_cache,
            temporary_session_cache,
        )

        with temporary_session_cache():
            with CaptureQueriesContext(connection) as ctx:
                for _ in range(5):
                    get_cached_content_types()

            self.assertEqual(len(ctx.captured_queries), 1)

        # The cache is removed on exit
        self.assertIsNone(get_session_cache('all_content_types'))

        # An existing (request) session cache is reused, and not removed on exit
        create_session_cache(None)

        try:
            set_session_cache('test_key', 'value')

            with temporary_session_cache():
                self.assertEqual(get_session_cache('test_key'), 'value')

            self.assertEqual(get_session_cache('test_key'), 'value')
        finally:
            delete_session_cache()


class ImportFailureTest(ImporterMixin, InvenTreeAPITestCase):
    """Tests ensuring that a failed data import does not leave the session stuck."""

    def helper_session(self) -> DataImportSession:
        """Create a company import session, ready for column mapping."""
        session = DataImportSession.objects.create(
            data_file=self.helper_file('companies.csv'),
            model_type='company',
            user=self.user,
        )
        self.assertEqual(session.status, DataImportStatusCode.MAPPING.value)
        return session

    def test_load_failure_reverts_status(self):
        """A failure while loading the data file returns the session to MAPPING."""
        from error_report.models import Error

        session = self.helper_session()

        # Simulate the session having been handed to the background worker
        DataImportSession.objects.filter(pk=session.pk).update(
            status=DataImportStatusCode.IMPORTING.value
        )
        session.refresh_from_db()

        n_errors = Error.objects.count()

        with mock.patch(
            'importer.operations.load_data_file', side_effect=OSError('File missing')
        ):
            session.import_data()

        self.assertEqual(session.status, DataImportStatusCode.MAPPING.value)
        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.MAPPING.value)
        self.assertEqual(session.rows.count(), 0)

        # The error has been logged
        self.assertEqual(Error.objects.count(), n_errors + 1)
        self.assertIn(
            f'importer.session.{session.pk}.import_data', Error.objects.last().path
        )

    def test_extract_failure_creates_no_rows(self):
        """A failure partway through extracting rows does not leave partial rows."""
        session = self.helper_session()

        DataImportSession.objects.filter(pk=session.pk).update(
            status=DataImportStatusCode.IMPORTING.value
        )

        original_extract = DataImportRow.extract_data
        calls = []

        def extract_then_fail(row, *args, **kwargs):
            calls.append(row)
            if len(calls) > 5:
                raise RuntimeError('Unexpected error')
            return original_extract(row, *args, **kwargs)

        with mock.patch.object(DataImportRow, 'extract_data', extract_then_fail):
            session.import_data()

        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.MAPPING.value)
        self.assertEqual(session.rows.count(), 0)

    def test_failure_does_not_revert_completed_import(self):
        """A failing (e.g. duplicated) task does not revert an already imported session."""
        session = self.helper_session()
        session.accept_mapping()
        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)

        with mock.patch(
            'importer.operations.load_data_file', side_effect=OSError('File missing')
        ):
            DataImportSession.objects.get(pk=session.pk).import_data()

        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)
        self.assertEqual(session.rows.count(), 12)

    def test_accept_fields_failure_reported(self):
        """A synchronous import failure is reported to the user, who can retry."""
        self.assignRole('purchase_order.add')

        session = self.helper_session()
        url = reverse('api-import-session-accept-fields', kwargs={'pk': session.pk})

        # Note: The background worker is not running, so the import runs synchronously
        with mock.patch(
            'importer.operations.load_data_file', side_effect=OSError('File missing')
        ):
            response = self.post(url, expected_code=400)

        self.assertIn('Failed to import data', str(response.data['error']))

        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.MAPPING.value)

        # Once the problem is resolved, the import can be attempted again
        self.post(url, expected_code=200)

        session.refresh_from_db()
        self.assertEqual(session.status, DataImportStatusCode.PROCESSING.value)
        self.assertEqual(session.rows.count(), 12)


class DataFileLimitTest(ImporterMixin, InvenTreeAPITestCase):
    """Tests for the size and dimension limits applied when loading a data file.

    The limits must be enforced *before* the file is fully parsed,
    so that a small (or highly compressed) file cannot consume excessive resources.
    """

    roles = []

    def csv_file(self, rows: int, cols: int = 2, name: str = 'data.csv') -> ContentFile:
        """Construct a CSV file with a header row and the given number of data rows."""
        lines = [','.join(f'col{c}' for c in range(cols))]
        lines += [','.join(str(r) for _ in range(cols)) for r in range(rows)]
        return ContentFile('\n'.join(lines).encode(), name)

    def xlsx_bytes(self, rows: int, cols: int = 2) -> bytes:
        """Construct an xlsx file with a header row and the given number of data rows."""
        import io

        import openpyxl

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append([f'col{c}' for c in range(cols)])

        for r in range(rows):
            sheet.append([r] * cols)

        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue()

    def rewrite_xlsx(self, data: bytes, func) -> bytes:
        """Rewrite each member of an xlsx archive with the provided function."""
        import io
        import zipfile

        output = io.BytesIO()

        with (
            zipfile.ZipFile(io.BytesIO(data)) as src,
            zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in src.infolist():
                dst.writestr(info.filename, func(info.filename, src.read(info)))

        return output.getvalue()

    def sheet_xml(self, func):
        """Return a rewrite function which modifies only the worksheet XML."""

        def rewrite(filename, content):
            if filename == 'xl/worksheets/sheet1.xml':
                return func(content.decode()).encode()
            return content

        return rewrite

    def assertRejected(self, data_file, message: str, **kwargs):
        """Assert that the data file is rejected with the provided message."""
        from django.core.exceptions import ValidationError

        from importer.operations import load_data_file

        with self.assertRaises(ValidationError) as ctx:
            load_data_file(data_file, **kwargs)

        self.assertIn(message, str(ctx.exception))

    def test_csv_limits(self):
        """Row and column limits for delimited text files."""
        from importer.operations import load_data_file

        dataset = load_data_file(self.csv_file(10), max_rows=10)
        self.assertEqual(len(dataset), 10)

        self.assertRejected(self.csv_file(11), 'too many rows', max_rows=10)
        self.assertRejected(self.csv_file(1, cols=6), 'too many columns', max_cols=5)

        # Empty rows are ignored by tablib, and so are not counted
        data = ContentFile(b'a,b\n' + b'1,2\n\n\n\n' * 10, 'data.csv')
        self.assertEqual(len(load_data_file(data, max_rows=10)), 10)

        # TSV files use a different delimiter
        data = ContentFile(b'a\tb\n' + b'1\t2\n' * 11, 'data.tsv')
        self.assertRejected(data, 'too many rows', max_rows=10)

        # An oversized field is reported as a validation error (not a server error)
        data = ContentFile(b'a,b\n"' + b'x' * 200_000 + b'",1\n', 'data.csv')
        self.assertRejected(data, 'Could not parse data file')

    def test_xlsx_limits(self):
        """Row and column limits for Excel files."""
        from importer.operations import load_data_file

        dataset = load_data_file(
            ContentFile(self.xlsx_bytes(10), 'data.xlsx'), max_rows=10
        )
        self.assertEqual(len(dataset), 10)

        self.assertRejected(
            ContentFile(self.xlsx_bytes(11), 'data.xlsx'), 'too many rows', max_rows=10
        )

        self.assertRejected(
            ContentFile(self.xlsx_bytes(1, cols=6), 'data.xlsx'),
            'too many columns',
            max_cols=5,
        )

    def test_xlsx_sparse_rows(self):
        """A single cell at a very high row index is rejected without filling every row."""
        data = self.rewrite_xlsx(
            self.xlsx_bytes(1),
            self.sheet_xml(
                lambda xml: xml.replace(
                    '</sheetData>',
                    '<row r="1000000"><c r="A1000000" t="n"><v>1</v></c></row></sheetData>',
                ).replace('<dimension ref="A1:B2"/>', '')
            ),
        )

        self.assertRejected(ContentFile(data, 'data.xlsx'), 'too many rows')

    def test_xlsx_wide_rows(self):
        """A cell at a very high column index is rejected, with or without a dimension tag."""
        wide_cell = '<c r="XFD2" t="n"><v>1</v></c></row>'

        # The dimension tag declares the full sheet width
        data = self.rewrite_xlsx(
            self.xlsx_bytes(1),
            self.sheet_xml(
                lambda xml: xml.replace('A1:B2', 'A1:XFD2').replace(
                    '</row>', wide_cell, 2
                )
            ),
        )
        self.assertRejected(ContentFile(data, 'data.xlsx'), 'too many columns')

        # No dimension tag, so the width is only discovered while reading the rows
        data = self.rewrite_xlsx(
            self.xlsx_bytes(1),
            self.sheet_xml(
                lambda xml: xml.replace('<dimension ref="A1:B2"/>', '').replace(
                    '</row>', wide_cell
                )
            ),
        )
        self.assertNotIn(b'<dimension', data)
        self.assertRejected(ContentFile(data, 'data.xlsx'), 'too many columns')

    def test_xlsx_uncompressed_size(self):
        """A highly compressed xlsx file is rejected before it is decompressed."""
        # Pad the shared strings table - which openpyxl loads in full on open
        data = self.rewrite_xlsx(
            self.xlsx_bytes(1),
            lambda filename, content: (
                content + b' ' * 1_000_000
                if filename == 'xl/worksheets/sheet1.xml'
                else content
            ),
        )

        # The compressed file is small, but the uncompressed size exceeds the limit
        self.assertLess(len(data), 50_000)

        with mock.patch('importer.validators.IMPORTER_MAX_UNCOMPRESSED_SIZE', 500_000):
            self.assertRejected(
                ContentFile(data, 'data.xlsx'), 'exceeds maximum size limit'
            )

    def test_null_characters(self):
        """Text files which contain NUL characters must be rejected."""
        for name in ['data.csv', 'data.tsv']:
            for data in [
                b'na\x00me\nA\n',
                b'name\nA\x00\n',
                'name\nA\n'.encode('utf-16'),
            ]:
                with self.subTest(name=name, data=data):
                    self.assertRejected(ContentFile(data, name), 'invalid characters')

    def test_invalid_xlsx(self):
        """Malformed Excel files are reported as validation errors."""
        self.assertRejected(
            ContentFile(b'not a zip file', 'data.xlsx'), 'Could not read Excel file'
        )

        # Valid zip archive, but not a valid workbook
        data = self.rewrite_xlsx(
            self.xlsx_bytes(1), self.sheet_xml(lambda xml: xml[: len(xml) // 2])
        )
        self.assertRejected(ContentFile(data, 'data.xlsx'), 'Could not read Excel file')

    def test_file_size(self):
        """The file size limit is enforced on the data actually read."""
        with mock.patch('importer.validators.IMPORTER_MAX_FILE_SIZE', 100):
            self.assertRejected(self.csv_file(50), 'exceeds maximum size limit')

    def test_api_row_limit(self):
        """A user without any roles cannot bypass the row limit via the API.

        'parameter' imports require no role permissions, so this is reachable
        by any authenticated user.
        """
        from importer.validators import IMPORTER_MAX_ROWS

        response = self.post(
            reverse('api-importer-session-list'),
            {
                'model_type': 'parameter',
                'data_file': ContentFile(
                    self.xlsx_bytes(IMPORTER_MAX_ROWS + 1), 'data.xlsx'
                ),
            },
            format='multipart',
            expected_code=400,
        )

        self.assertIn('too many rows', str(response.data['data_file']))
        self.assertEqual(DataImportSession.objects.count(), 0)

    def assertDatasetsEqual(self, actual, expected):
        """Assert that two tablib datasets contain the same headers and rows."""
        self.assertEqual(actual.headers, expected.headers)
        self.assertEqual(len(actual), len(expected))

        for a, b in zip(actual, expected, strict=True):
            self.assertEqual(tuple(a), tuple(b))

    def test_matches_tablib(self):
        """The streamed dataset matches the dataset produced by tablib directly."""
        import tablib

        from importer.operations import load_data_file

        files = [
            # Test data files
            *[
                self.helper_file(fn)
                for fn in os.listdir(
                    os.path.join(os.path.dirname(__file__), 'test_data')
                )
            ],
            # Short rows (padded), empty rows (skipped), quoted fields
            ContentFile(b'a,b,c\n1\n\n2,"x,y",3\n\n', 'data.csv'),
            ContentFile(b'a\tb\n1\t2\n\n3\n', 'data.tsv'),
            # Non UTF-8 encoding
            ContentFile(
                'name,desc\nr\xe9sistance,\xb5F\n'.encode('cp1252'), 'data.csv'
            ),
            ContentFile(self.xlsx_bytes(5, cols=3), 'data.xlsx'),
        ]

        # xlsx with empty rows, and short rows
        data = self.rewrite_xlsx(
            self.xlsx_bytes(1),
            self.sheet_xml(
                lambda xml: xml.replace('A1:B2', 'A1:B5').replace(
                    '</sheetData>',
                    '<row r="5"><c r="A5" t="n"><v>7</v></c></row></sheetData>',
                )
            ),
        )
        files.append(ContentFile(data, 'data.xlsx'))

        for data_file in files:
            with self.subTest(name=data_file.name):
                fmt = data_file.name.split('.')[-1]
                raw = data_file.read()
                data_file.seek(0)

                if fmt != 'xlsx' and isinstance(raw, bytes):
                    try:
                        raw = raw.decode('utf-8-sig')
                    except UnicodeDecodeError:
                        raw = raw.decode('cp1252')

                expected = tablib.Dataset().load(raw, headers=True, format=fmt)
                self.assertDatasetsEqual(load_data_file(data_file), expected)

    def test_single_parse(self):
        """Creating an import session via the API parses the data file only once."""
        import importer.operations

        self.assignRole('part.add')

        for data_file, func in [
            (self.helper_file('companies.csv'), 'read_text_data'),
            (ContentFile(self.xlsx_bytes(5), 'data.xlsx'), 'read_xlsx_data'),
        ]:
            with (
                self.subTest(func=func),
                mock.patch.object(
                    importer.operations, func, wraps=getattr(importer.operations, func)
                ) as parser,
            ):
                response = self.post(
                    reverse('api-importer-session-list'),
                    {'model_type': 'parameter', 'data_file': data_file},
                    format='multipart',
                    expected_code=201,
                )

                self.assertEqual(parser.call_count, 1)

                # Columns were still extracted from the (cached) dataset
                session = DataImportSession.objects.get(pk=response.data['pk'])
                self.assertGreater(len(session.columns), 0)
                self.assertGreater(session.column_mappings.count(), 0)

    def test_cache_key(self):
        """A cached dataset is only reused for the same load options."""
        import importer.operations

        data_file = self.csv_file(10)

        with mock.patch.object(
            importer.operations,
            'read_text_data',
            wraps=importer.operations.read_text_data,
        ) as parser:
            first = importer.operations.load_data_file(data_file)
            self.assertIs(importer.operations.load_data_file(data_file), first)
            self.assertEqual(parser.call_count, 1)

            # Different limits - must be re-parsed (and re-checked)
            self.assertRejected(data_file, 'too many rows', max_rows=5)
            self.assertEqual(parser.call_count, 2)

        # An unsaved file reference exposes the cached dataset, without reading the file
        self.assertIs(importer.operations.get_cached_dataset(data_file), first)
        self.assertIsNone(
            importer.operations.get_cached_dataset(self.csv_file(10, name='other.csv'))
        )
