---
title: Importing Data
---

## Importing Data

External data can be imported via the [Admin Center](../settings/admin.md#admin-center), allowing for rapid integration of existing datasets, or bulk editing of table data.

!!! danger "Danger"
    Uploading bulk data directly is a non-reversible action.

!!! warning "Backup"
    Ensure you have made a backup of your database before performing bulk data import.

!!! warning "Supported Models"
    Not all models in the InvenTree database support bulk import actions.

### Required Permissions

To import data, the user must have the appropriate permission for the model in question:

- Importing new records requires the `add` permission
- Updating existing records requires the `change` permission

Some models (e.g. project codes, custom units and parameter templates) can only be imported by *staff* users. Staff access is also required to import data from the [Admin Center](#admin-center).

Some models require additional permissions, matching the permissions required to create those records via the API. For example, importing [stock item costs](../stock/costs.md#importing-costs) also requires `change` permission for the *Stock Items* role.

### Mapping to Existing Data

Many data models in InvenTree have relationships to other models. When importing data, the user must ensure that the related data is correctly mapped to existing records in the database. For example, when importing a list of parts, the user must ensure that the *part category* data has already been imported, and that the part category field in the imported file is correctly mapped to the existing part category records in the database.

!!! warning "Multi Level Import"
    Multi-level imports are explicitly not supported. Only one model can be imported at a time, and the user must ensure that any related data is imported beforehand.

### Data File Requirements

Data can be imported from `csv`, `tsv` or `xlsx` files. The first row of the file must contain the column headers.

The following limits apply to each data file:

| Limit | Value |
| --- | --- |
| File size | 32 MB |
| Uncompressed size (`xlsx` files only) | 32 MB |
| Rows (not including the header row) | 5000 |
| Columns | 1000 |

If any of these limits are exceeded, the file is rejected. Larger datasets must be split into multiple files, and imported separately.

!!! info "Upload Size Limit"
    The data file is also subject to the {{ globalsetting("INVENTREE_UPLOAD_MAX_SIZE", short=True) }} setting, which is 10 MB by default. To import a larger file (up to the 32 MB limit), this setting must be increased.

### Primary Key Fields

The default field used to map to existing data (i.e. related models which have already been imported into the database) is using the `ID` (primary key) field. Thus, it is important to ensure that the imported data file contains the correct `ID` values for any related data, otherwise the import process will fail to correctly link the imported data to existing records in the database.

Some models allow for mapping based on other "natural key" fields (e.g. the `reference` field for orders, or the `name` field for part categories). In such cases, the user must ensure that the correct field is mapped to the relevant column in the imported data file.

!!! warning "Unique Identifiers"
    If a unique identifier cannot be determined for any related field, the user must manually map the relevant field to the correct existing record in the database, during the import process.

### Tags

For models which support tags, the *Tags* field can be imported as a comma-separated list of tag names (e.g. `tag1, tag2, tag3`). Any tags which do not already exist are created automatically.

## Import Session

Importing data is a multi-step process, which is managed via an *import session*. An import session is created when the user initiates a data import, and is used to track the progress of the data import process.

### Import Session Status

Each import session has a specific status code, indicating where it is in the import process:

{{ statuscodes("DataImportStatusCode") }}

### Import Session List

The import session is managed by the InvenTree server, and all import session data is stored on the server. As the import process can be time-consuming, the user can navigate away from the import page and return later to check on the progress of the import.

Import sessions can be managed from the [Admin Center](../settings/admin.md#admin-center) page, which lists all available import sessions

### Context Sensitive Importing

Depending on the type of data being imported, an import session can be created from an appropriate page context in the user interface. In such cases, the import session will be automatically linked to the relevant data type being imported.

### Starting an Import Session

An import session can be initiated from a number of different contexts within the user interface:

### Admin Center

Staff users can create an import session from within the [Admin Center](../settings/admin.md#admin-center). This is a general-purpose import session, and the user will be required to select the type of data to import.

Users can quickly navigate to the data import management page from the [spotlight search](./ui/index.md#spotlight), by searching for "import" and selecting the "Import data" option.

### Data Tables

Some data tables allow the user to create an import session directly from the table view. In such cases, the import session will be automatically linked to the relevant data type being imported, and additional [context information](#context-sensitive-importing) will be automatically provided.

## Import Process

The following steps outline the process of importing data into InvenTree:

### Create Import Session

An import session can be created via the methods outlined above. The first step is to create an import session, and upload the data file to import. Note that depending on the context of the data import, the user may have to select the database model to import data into.

{{ image("admin/import_session_create.png", "Create import session") }}

### Map Data Fields

Next, the user must map the data fields in the uploaded file to the fields in the database model. This is a critical step, as the data fields must be correctly matched to the database fields.

{{ image("admin/import_session_map.png", "Map data fields") }}

The InvenTree server will attempt to automatically associate the data fields in the uploaded file with the database fields. However, the user may need to manually adjust the field mappings to ensure that the data is imported correctly.

### Import Data

Once the data fields have been mapped, the data is loaded from the file, and stored (temporarily) in the import session. This step is performed automatically by the InvenTree server once the user has confirmed the field mappings.

Note that this process may take some time if the data file is large. The import process is handled by the background worker process, and the user can navigate away from the import page and return later to check on the progress of the import.

### Process Data

Once the data has been loaded into the import session, the user can process the data. This step will attempt to validate the data, and check for any errors or issues that may prevent the data from being imported.

{{ image("admin/import_session_process.png", "Process data") }}

Note that each row must be selected and confirmed by the user before it is actually imported into the database. Any errors which are detected will be displayed to the user, and the user can choose to correct the data and re-process it.

During the processing step, the status of each row is displayed at the left of the table. Each row can be in one of the following states:

- **Error**: The row contains an error which must be corrected before it can be imported.
- **Pending**: The row contains no errors, and is ready to be imported.
- **Imported**: The row has been successfully imported into the database.

Each individual row can be imported, or removed (deleted) by the user. Once all the rows have been processed, the import session is considered *complete*.

### Import Completed

Once all records have been processed, the import session is considered complete. The import session can be closed, and the imported records are now stored in the database.

## Updating Existing Records

The data import process can also be used to update existing records in the database. This requires that the imported data file contains a unique identifier for each record, which can be used to match the records in the database.

The basic outline of this process is:

1. Export the existing records to a CSV file.
2. Modify the CSV file to update the records as required.
3. Upload the modified CSV file to the import session.

!!! note "Mixing Creation and Update"
    It is not possible to mix the creation of new records with the updating of existing records in a single import session. If you wish to create new records, you must create a separate import session for that purpose.

### Create Import Session

!!! note "Admin Center"
    Updating existing records can only be performed when creating a new import session from the [Admin Center](../settings/admin.md#admin-center).

Create a new import session, and ensure that the *Update Existing Records* option is selected. This will allow the import session to update existing records in the database.

{{ image("admin/import_session_create_update.png", "Update existing records") }}

### Map Data Fields

When mapping the data fields, ensure that the `ID` field is correctly mapped to the corresponding column in the file:

{{ image("admin/import_select_id.png", "Update existing records") }}

### Process Data

When processing the data, each row will be matched against an existing record in the database. If a match is found, the existing record will be updated with the new data from the imported file.

{{ image("admin/import_update_process.png", "Update existing records") }}
