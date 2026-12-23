"""Data import operational functions."""

import csv
import io
import zipfile
from typing import Optional

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

import openpyxl
import tablib
import tablib.core

import InvenTree.helpers


def check_text_dimensions(
    data: str, file_format: str, max_rows: int, max_cols: int
) -> None:
    """Check the dimensions of a delimited text file, without loading it into memory.

    The file is streamed row-by-row, and parsing stops as soon as a limit is exceeded,
    so the cost of rejecting an oversized file is bounded by the limits themselves.
    Row counting mirrors the tablib CSV loader: the first row is the header row,
    and empty rows are skipped.

    Raises:
        ValidationError: If the file exceeds the provided limits, or cannot be parsed
    """
    delimiter = '\t' if file_format == 'tsv' else ','

    reader = csv.reader(io.StringIO(data), delimiter=delimiter)

    rows = 0

    try:
        for idx, row in enumerate(reader):
            if len(row) > max_cols:
                raise ValidationError(_('Data file contains too many columns'))

            if idx == 0 or not row:
                # Header row, or empty row (ignored by tablib)
                continue

            rows += 1

            if rows > max_rows:
                raise ValidationError(_('Data file contains too many rows'))
    except csv.Error:
        raise ValidationError(_('Could not parse data file'))


def check_xlsx_dimensions(data: bytes, max_rows: int, max_cols: int) -> None:
    """Check the dimensions of an Excel (xlsx) file, without loading it into memory.

    An xlsx file is a zip archive of XML documents, which can compress at very high ratios.
    The following checks are performed, before the sheet data is fully loaded:

    - The total uncompressed size of the archive is limited (bounds XML parsing, including
      the shared strings table which openpyxl loads in full when the workbook is opened)
    - The declared sheet width is checked against the column limit
    - Rows are streamed (in read-only mode), and parsing stops as soon as a limit is exceeded
    - Each streamed row is checked against the column limit (in case the dimension tag is absent)

    Row counting mirrors the tablib xlsx loader: the first row is the header row,
    and all subsequent rows (including empty rows) are counted.

    Raises:
        ValidationError: If the file exceeds the provided limits, or cannot be parsed
    """
    from importer.validators import IMPORTER_MAX_UNCOMPRESSED_SIZE

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            uncompressed_size = sum(info.file_size for info in archive.infolist())
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError):
        raise ValidationError(_('Could not read Excel file'))

    # Note: zipfile enforces the declared file_size when decompressing,
    # so this value cannot be under-reported to bypass the limit
    if uncompressed_size > IMPORTER_MAX_UNCOMPRESSED_SIZE:
        raise ValidationError(_('Data file exceeds maximum size limit'))

    workbook = None

    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=True
        )
        sheet = workbook.active

        if sheet is None:
            raise ValidationError(_('Data file contains no data'))

        # Width declared in the sheet's <dimension> element (may be absent)
        # tablib pads every row out to this width, so reject it up front
        if (sheet.max_column or 0) > max_cols:
            raise ValidationError(_('Data file contains too many columns'))

        # Note: max_col is *not* passed to iter_rows, as openpyxl silently drops cells
        # beyond max_col (which tablib would then load in full). Without a dimension tag,
        # each row is padded only up to its last cell (at most column XFD), one row at a time.
        for idx, row in enumerate(sheet.iter_rows(values_only=True)):
            # tablib uses the full row width (including empty trailing cells)
            if len(row) > max_cols:
                raise ValidationError(_('Data file contains too many columns'))

            # Row 0 is the header row
            if idx > max_rows:
                raise ValidationError(_('Data file contains too many rows'))
    except ValidationError:
        raise
    except Exception:
        # Malformed or malicious file content - openpyxl can raise a wide variety of errors
        raise ValidationError(_('Could not read Excel file'))
    finally:
        if workbook is not None:
            workbook.close()


def load_data_file(
    data_file,
    file_format: Optional[str] = None,
    max_rows: Optional[int] = None,
    max_cols: Optional[int] = None,
):
    """Load data file into a tablib dataset.

    The file size and dimensions are checked *before* the file is fully parsed,
    so that an oversized (or highly compressed) file is rejected cheaply.

    Arguments:
        data_file: django file object containing data to import (should be already opened!)
        file_format: Format specifier for the data file
        max_rows: Maximum number of data rows (excluding the header row) - defaults to IMPORTER_MAX_ROWS
        max_cols: Maximum number of columns - defaults to IMPORTER_MAX_COLS

    Raises:
        ValidationError: If the file is invalid, or exceeds the size / dimension limits
    """
    from importer.validators import (
        IMPORTER_MAX_COLS,
        IMPORTER_MAX_FILE_SIZE,
        IMPORTER_MAX_ROWS,
    )

    if max_rows is None:
        max_rows = IMPORTER_MAX_ROWS

    if max_cols is None:
        max_cols = IMPORTER_MAX_COLS

    # Introspect the file format based on the provided file
    if not file_format:
        file_format = data_file.name.split('.')[-1]

    if file_format and file_format.startswith('.'):
        file_format = file_format[1:]

    file_format = file_format.strip().lower()

    if file_format not in InvenTree.helpers.GetExportFormats():
        raise ValidationError(_('Unsupported data file format'))

    file_object = data_file.file

    if hasattr(file_object, 'open'):
        file_object.open(
            'rb'
        )  # opens the file in binary mode so other storage backends work

    file_object.seek(0)

    try:
        # Never read more than the maximum allowed file size (plus one byte, to detect overflow)
        # The reported file size cannot necessarily be trusted (e.g. for files already in storage)
        data = file_object.read(IMPORTER_MAX_FILE_SIZE + 1)
    except OSError:
        raise ValidationError(_('Failed to open data file'))

    if len(data) > IMPORTER_MAX_FILE_SIZE:
        raise ValidationError(_('Data file exceeds maximum size limit'))

    # Excel formats expect binary data
    if file_format in ['xls', 'xlsx']:
        check_xlsx_dimensions(data, max_rows, max_cols)
    else:
        # Attempt to decode the file data as UTF-8 first, falling back to
        # cp1252 (common for CSV files exported from Excel on Windows)
        try:
            data = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                data = data.decode('cp1252')
            except UnicodeDecodeError:
                raise ValidationError(_('Could not decode data file as text'))

        check_text_dimensions(data, file_format, max_rows, max_cols)

    try:
        data = tablib.Dataset().load(data, headers=True, format=file_format)
    except tablib.core.UnsupportedFormat:
        raise ValidationError(_('Unsupported data file format'))
    except tablib.core.InvalidDimensions:
        raise ValidationError(_('Invalid data file dimensions'))
    except csv.Error:
        raise ValidationError(_('Could not parse data file'))

    return data


def extract_column_names(data_file) -> list:
    """Extract column names from a data file.

    Uses the tablib library to extract column names from a data file.

    Args:
        data_file: File object containing data to import

    Returns:
        List of column names extracted from the file

    Raises:
        ValidationError: If the data file is not in a valid format
    """
    data = load_data_file(data_file)

    return normalize_headers(data.headers)


def normalize_headers(headers) -> list:
    """Normalize a list of raw column headers extracted from a data file.

    Strips whitespace from each header, and generates a default header
    for any column that does not have one. Must be used consistently
    wherever column headers are extracted, so that column names used for
    field mapping match the column names used when extracting row data.

    Args:
        headers: List of raw header values (as returned by tablib)

    Returns:
        List of normalized column names
    """
    result = []

    for idx, header in enumerate(headers):
        if header:
            result.append(str(header).strip())
        else:
            # If the header is empty, generate a default header
            result.append(f'Column {idx + 1}')

    return result


def get_field_label(field) -> Optional[str]:
    """Return the label for a field in a serializer class.

    Check for labels in the following order of descending priority:

    - The serializer class has a 'label' specified for the field
    - The underlying model has a 'verbose_name' specified
    - The field name is used as the label

    Arguments:
        field: Field instance from a serializer class

    Returns:
        str: Field label
    """
    if field and (label := getattr(field, 'label', None)):
        return label

    # TODO: Check if the field is a model field

    return None
