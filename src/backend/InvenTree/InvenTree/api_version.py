"""InvenTree API version information."""

# InvenTree API version
INVENTREE_API_VERSION = 618
"""Increment this API version number whenever there is a significant change to the API that any clients need to know about."""

INVENTREE_API_TEXT = """

v618 -> 2026-12-28 : https://github.com/inventree/InvenTree/pull/13294
    - Adds StockItemCostEntry and StockItemCost (summary) models to the "pricing" app
    - Access to these endpoints requires the "pricing" role, and the "stock" role (view to read, change to write)
    - Adds optional "pricing_detail" field to the StockItem API (requires the "pricing" view role)
    - Breaking: Removes the "purchase_price" and "purchase_price_currency" fields from the StockItem API (read and write) - stock item costs are managed via /api/pricing/stock-cost-entry/, and the cost summary is available via "pricing_detail"
    - Breaking: Removes the "has_purchase_price" filter and "purchase_price" ordering option from the StockItem API
    - Adds "copy_costs" option (default True) when duplicating a StockItem via the API
    - Adds "has_unit_cost" and "incomplete_cost" filters, and "unit_cost" ordering option to the StockItem API (ignored for users without the "pricing" view role)
    - Breaking: The per-line "purchase_price" / "purchase_price_currency" fields of the stock disassembly endpoint are renamed to "unit_cost" / "unit_cost_currency". Explicit unit costs create "material" cost entries (and no longer set the purchase price), and default to the default currency
    - Breaking: Stock disassembly only allocates the remaining cost of the assembly (less explicit unit costs and installed item costs) to lines without a unit cost if part pricing is available for every such line - otherwise no cost is recorded (no "even" split)
    - Breaking: Removes the "PURCHASEORDER_CONVERT_CURRENCY" global setting
    - The "source" and "source_data" fields of /api/pricing/stock-cost-entry/ are read-only - entries created via the API are always "manual" entries
    - Adds data export and import support for stock item cost entries ("stockitemcostentry" import model type, which requires the "pricing" add permission - or change, to update existing entries - and the "stock" change permission)
    - Adds the read-only "source_text" field (human readable label for the "source" field) to /api/pricing/stock-cost-entry/

v617 -> 2026-12-30 : https://github.com/inventree/InvenTree/pull/13711
    - Adds /api/supplier/update/<pk>/ endpoint: GET reports whether an active plugin can update the supplier part, POST starts the update in the background worker
    - Adds "supplier-data" plugin mixin type
    - The SupplierPart list API endpoint can be ordered by the "available" field

v616 -> 2026-12-29 : https://github.com/inventree/InvenTree/pull/13666
    - Adds "require_serial" field to the Part API
    - Stock items cannot be created or received without serial numbers, if the (trackable) part has "require_serial" enabled

v615 -> 2026-12-29 : https://github.com/inventree/InvenTree/pull/13718
    - Adds "throttled" status to the /api/admin/api-calls/ endpoint, for calls refused by a plugin's rate limit

v614 -> 2026-12-29 : https://github.com/inventree/InvenTree/pull/13705
    - Adds 'magic_link_enabled' field to the server info API endpoint

v613 -> 2026-12-28 : https://github.com/inventree/InvenTree/pull/13640
    - Adds /api/admin/api-calls/ endpoint, listing calls made by plugins to external APIs (staff users with the admin role)
    - Adds /api/admin/api-calls/summary/ endpoint, summarizing recorded API calls

v612 -> 2026-12-27 : https://github.com/inventree/InvenTree/pull/13681
    - Fix broken search and ordering fields across multiple API endpoints
    - Fix Settings list API endpoint(s)
    - Fix EmailViewSet API endpoint
    - Fix StockLocationTree API endpoint

v611 -> 2026-12-26 : https://github.com/inventree/InvenTree/pull/13665
    - The "model_type" field is now required when creating a Parameter via the API

v610 -> 2026-12-25 : https://github.com/inventree/InvenTree/pull/13664
    - The /api/currency/refresh/ endpoint offloads the exchange rate update to the background worker, and returns the details of the background task

v609 -> 2026-12-25 : https://github.com/inventree/InvenTree/pull/13435
    - API endpoints which use role-based permissions now deny access (for non-superusers) when the required role cannot be determined from the endpoint
    - Plugin API views without a model-backed serializer must declare "role_required"

v608 -> 2026-12-24 : https://github.com/inventree/InvenTree/pull/13647
    - Adds "lead_time_days" field to the SupplierPart API

v607 -> 2026-12-22 : https://github.com/inventree/InvenTree/pull/13626
    - StockLocation changes are now recorded in the audit log, and reported with the "history" model feature

v606 -> 2026-12-22 : https://github.com/inventree/InvenTree/pull/13617
    - PartStocktake cost fields (and the generated stocktake report) now require the "pricing" role
    - Copying the BOM when duplicating a Part now requires the "bom.add" role
    - Fixes server error when manually creating a PartStocktake entry via the API

v605 -> 2026-12-20 : https://github.com/inventree/InvenTree/pull/13547
    - Adds read-only "removed_quantity" to each item in the stock removal API response

v604 -> 2026-12-20 : https://github.com/inventree/InvenTree/pull/13599
    - SSO (SocialApp) and OAuth2 application admin endpoints now require the staff flag and the admin role, including for read access
    - The SocialApp "secret" field is now write-only, and a blank value on update keeps the existing secret
    - The built-in default OIDC client can no longer be modified via the API
    - Staff-only error report, background task and currency refresh endpoints now require the staff scope for OAuth2 tokens

v603 -> 2026-12-18 : https://github.com/inventree/InvenTree/pull/13573
    - Enforce user permission checks automatically for nested fields

v602 -> 2026-12-17 : https://github.com/inventree/InvenTree/pull/13564
    - The "accept_rows" endpoint for a data import session now offloads the import to the background worker
    - The "accept_rows" endpoint now returns a DataOutput object, which can be used to monitor import progress
    - Adds "import" to the DataOutput output types

v601 -> 2026-12-16 : https://github.com/inventree/InvenTree/pull/13562
    - Adds read-only "protected" field to the settings API endpoints, indicating that the value of the setting is hidden

v600 -> 2026-12-15 : https://github.com/inventree/InvenTree/pull/13538
    - Adds optional "substitutes" field to the BuildLine API endpoint
    - Adds "has_substitutes" filter to the BuildLine and BomItem API endpoints

v599 -> 2026-12-13 : https://github.com/inventree/InvenTree/pull/13526
    - more reauth functions provided by allauth

v598 -> 2026-12-13 : https://github.com/inventree/InvenTree/pull/13451
    - Adds "context" field to AuditLogEntry API responses for point-in-time field snapshots (e.g. StockItem quantity)
    - Merges custom status changes into a single "status" change detail row with "status_class" and display labels

v597 -> 2026-12-10 : https://github.com/inventree/InvenTree/pull/13511
    - Adds role and settings maps for feature toggles

v596 -> 2026-12-09 : https://github.com/inventree/InvenTree/pull/13509
    - Adds optional "quantity" field to the BuildOrder auto-allocate API endpoint, to allocate untracked stock for a number of additional build outputs
    - Adds "auto_allocate_stock" and nested "allocation_options" fields to the BuildOutput complete API endpoint

v595 -> 2026-12-08 : https://github.com/inventree/InvenTree/pull/13484
    - Adds "project_code", "project_code_label", and "project_code_detail" fields to the StockItem API endpoints
    - Adds "project_code" and "has_project_code" filters to the StockItem list endpoint
    - Adds optional "project_code" field to the PurchaseOrder receive API endpoint (top-level and per line item)

v594 -> 2026-12-08 : https://github.com/inventree/InvenTree/pull/13485
    - The "model_type" and "model_id" fields of the Attachment, Note and Parameter API endpoints are read-only after creation
    - The "template" field of the Note API endpoint is read-only after creation

v593 -> 2026-12-06 : https://github.com/inventree/InvenTree/issues/12853
    - Adds independent regional formatting preferences and calendar metadata to user profiles and server information

v592 -> 2026-12-04 : https://github.com/inventree/InvenTree/pull/13456
    - Adds read-only "effective_owner" field to the StockItem and StockLocation API endpoints
    - Adds "owner" and "owned_by_me" filters to the StockItem and StockLocation list endpoints

v591 -> 2026-12-04 : https://github.com/inventree/InvenTree/pull/13446
    - The report and label template list endpoints now expose the "model_type" filter as a string without a static enum in OpenAPI
    - Available "model_type" choices are provided in OPTIONS responses

v590 -> 2026-12-02 : https://github.com/inventree/InvenTree/pull/13437
    - Add notes to the search field for AuditLog list endpoint

v589 -> 2026-12-02 : https://github.com/inventree/InvenTree/pull/13434
    - The "PartThumb" API endpoint now requires that the user has the 'part view' role permission

v588 -> 2026-12-01 : https://github.com/inventree/InvenTree/pull/13430
    - The "quantity" field for the barcode sales order allocation endpoint must be greater than zero

v587 -> 2026-11-30 : https://github.com/inventree/InvenTree/pull/13418
    - "tags" fields are now reported with the "tags" type (instead of "list") in OPTIONS responses
    - "tags" fields can now be imported via the data importer (as a comma-separated list)

v586 -> 2026-11-29 : https://github.com/inventree/InvenTree/pull/13410
    - Stock, build and order "action" endpoints now require the correct user role action (e.g. "change") rather than "add"
    - Deleting build outputs now requires the "build.delete" role

v585 -> 2026-11-23 : https://github.com/inventree/InvenTree/pull/13356
    - Adds "locked" field to the instance-info API endpoint as a new generic model mixin is added for lockable models

v584 -> 2026-11-23 : https://github.com/inventree/InvenTree/pull/13346
    - Adds "search_fields" query parameter to list endpoints, to limit a search to a subset of the searchable fields
    - Adds "search_fields" information to the OPTIONS response for list endpoints

v583 -> 2026-11-20 : https://github.com/inventree/InvenTree/issues/12121
    - Adds parameter support to the StockLocationType model and API endpoints

v582 -> 2026-11-19 : https://github.com/inventree/InvenTree/pull/13329
    - The title tag of the part's override_min/max_currency had been moved by the API generator generating diff in the schema, no functional changes

v581 -> 2026-11-17 : https://github.com/inventree/InvenTree/pull/13305
    - Assign correct BOM permission role to part/copy-bom API endpoint

v580 -> 2026-11-14 : https://github.com/inventree/InvenTree/pull/13072
    - Adds feature info to contenttype endpoint

v579 -> 2026-11-14 : https://github.com/inventree/InvenTree/pull/13271
    - The "consumed" field on the BuildLine API is now read-only - stock must be consumed via the build order endpoints
    - The "received_date" field on the ReturnOrderLineItem API is now read-only - line items must be received via the return order "receive" endpoint
    - The "barcode_hash" field on the ManufacturerPart and SalesOrderShipment APIs is now read-only - barcodes must be assigned via the barcode endpoints
    - The "issue_date" field on the SalesOrder, ReturnOrder and TransferOrder APIs is now read-only (as per the PurchaseOrder API) - it is set when the order is issued
    - The "complete_date" field on the ReturnOrder and TransferOrder APIs is now read-only (as per the PurchaseOrder API) - it is set when the order is completed

v578 -> 2026-11-13 : https://github.com/inventree/InvenTree/pull/13265
    - The "is_building" and "build" fields on the StockItem API are now read-only - build outputs must be created, completed or scrapped via the build order endpoints

v577 -> 2026-11-12 : https://github.com/inventree/InvenTree/pull/13236
    - non-function doc changes from allauth

v576 -> 2026-11-11 : https://github.com/inventree/InvenTree/pull/13247
    - Adds /api/system/messages/ endpoint: staff-only, read-only; classified system messages are provided in the "messages" array

v575 -> 2026-11-10 : https://github.com/inventree/InvenTree/pull/13208
    - Adds optional read-only "consumed_by_detail" to the StockItem API

v574 -> 2026-11-07 : https://github.com/inventree/InvenTree/pull/13169
    - breaking: Basic authentication can now be disabled - controlled with INVENTREE_AUTH_METHODS subkey basic

v573 -> 2026-11-07 : https://github.com/inventree/InvenTree/pull/13221
    - Mark audit log changes_detail field as nullable
    - Add warning field to ApiToken

v572 -> 2026-11-07 : https://github.com/inventree/InvenTree/pull/13212
    - Username and email fields on the /api/user/me endpoint are now read-only

v571 -> 2026-11-03 : https://github.com/inventree/InvenTree/pull/13166
    - Adds "exclude_from_stock" field and filter to the StockLocation API endpoint
    - Adds "exclude_from_stock" filter to the StockItem API endpoint

v570 -> 2026-11-03 : https://github.com/inventree/InvenTree/pull/13175
    - Token API (/api/user/tokens/): "revoked", "revoked_by", "issued_by", "token_version", "revocation_reason" and "last_seen" fields are read-only
    - Token API (/api/user/tokens/): "expiry" must be between today and 365 days in the future

v569 -> 2026-10-30 : https://github.com/inventree/InvenTree/security/advisories
    - Hardens OAuth2 token usage in the API
    - OAuth2 tokens can not be used to issue or manage API tokens (/api/user/me/token/, /api/user/tokens/)

v568 -> 2026-10-30 : https://github.com/inventree/InvenTree/pull/13141
    - token endpoints now have a warning if notifications cannot be sent

v567 -> 2026-10-28 : https://github.com/inventree/InvenTree/pull/13128
    - Allow ordering of SupplierPart API by "on_order" field

v566 -> 2026-10-25 : https://github.com/inventree/InvenTree/pull/13101
    - Audit log API (/api/audit/) is available to all authenticated users (entries are filtered by model permissions)
    - Adds "event_type", "event_label", "notes" and "deltas" fields to the audit log API
    - Adds "event_type" filter to the audit log API
    - Stock item history is recorded in the audit log (StockItem events, with event_type values from StockHistoryCode)
    - Breaking: Removes the stock tracking API endpoints (/api/stock/track/, /api/stock/track/<id>/, /api/stock/track/status/) - use /api/audit/ instead
    - Breaking: Removes the "tracking_items" field from the StockItem API
    - Breaking: Removes the "copy_history" option when duplicating a StockItem

v565 -> 2026-10-24 : https://github.com/inventree/InvenTree/pull/13069
    - Adds read-only audit log API endpoints (/api/audit/)
    - OPTIONS metadata includes a "filters" entry, listing the available choices for choice-based list filters

v564 -> 2026-10-24 : https://github.com/inventree/InvenTree/pull/13090
    - BomItem "can_build", "pricing_min_total" and "pricing_max_total" fields now account for "piece_count"
    - BuildLine "unit_quantity" ordering now accounts for the BOM "piece_count"

v563 -> 2026-10-22 : https://github.com/inventree/InvenTree/pull/13030
    - Adds optional 'link_nonce' mechanism to the API root

v562 -> 2026-10-21 : https://github.com/inventree/InvenTree/pull/13034
    - Adds new "pricing" user role, covering the PartPricing, PartSellPriceBreak and PartInternalPriceBreak models
    - The "part" role no longer grants access to part pricing data
    - Cached pricing fields (pricing_min, pricing_max, etc) are omitted from Part and BomItem API responses for users without the "pricing" view permission
    - This also applies to nested (embedded) part data, e.g. "part_detail" and "sub_part_detail" fields
    - Moves part pricing endpoints to the new /api/pricing/ namespace:
        - /api/part/sale-price/ -> /api/pricing/sale-price/
        - /api/part/internal-price/ -> /api/pricing/internal-price/
        - /api/part/<id>/pricing/ -> /api/pricing/part/<id>/
    - The legacy endpoints redirect (HTTP 308, preserving the request method and body) to the new endpoints

v561 -> 2026-10-21 : https://github.com/inventree/InvenTree/pull/13046
    - Fix ordering of social applications in API schema

v560 -> 2026-10-17 : https://github.com/inventree/InvenTree/pull/12737
    - Adds search and ordering fields across remaining API endpoints (machine, stock, importer, report)

v559 -> 2026-10-17 : https://github.com/inventree/InvenTree/pull/13023
    - Enforce maximum length for "notes" field in stock-adjustment API endpoints

v558 -> 2026-10-15 : https://github.com/inventree/InvenTree/pull/9768
    - Adds "receiving_company" and "delivery_address" fields to the PurchaseOrder API endpoint

v557 -> 2026-10-15 : https://github.com/inventree/InvenTree/pull/12978
    - Adds tips endpoints

v556 -> 2026-10-14 : https://github.com/inventree/InvenTree/pull/13017
    - Adds 'is_internal' field (and filter) to the Company API endpoint
    - Adds 'INVENTREE_DEFAULT_INTERNAL_COMPANY' global setting
    - Exposes 'model_filters' on the global and user settings API endpoints

v555 -> 2026-10-14 : https://github.com/inventree/InvenTree/pull/13016
    - Adds "contact" field to the SalesOrderShipment model and API endpoint
    - Adds "phone" and "email" fields to the Address model and API endpoint

v554 -> 2026-10-09 : https://github.com/inventree/InvenTree/pull/12986
    - Add missing nullable annotations for read_only fields

v553 -> 2026-10-04 : https://github.com/inventree/InvenTree/pull/12965
    - Fix user creation with 'group_ids' via the User API endpoint

v552 -> 2026-10-02 : https://github.com/inventree/InvenTree/pull/12967
    - Fix transitions endpoint schema to indicate that it returns a list

v551 -> 2026-09-21 : https://github.com/inventree/InvenTree/pull/12693
    - Docstring updates for automated transition API documentation generation
    - New transitions insights endpoints

v550 -> 2026-09-22 : https://github.com/inventree/InvenTree/pull/12912
    - Adds a top-level 'batch_code' field to the PurchaseOrderReceive API endpoint

v549 -> 2026-09-22 : https://github.com/inventree/InvenTree/pull/12908
    - Adds filtering / ordering / searching options to the SelectionList API endpoint

v548 -> 2026-09-19 : https://github.com/inventree/InvenTree/pull/12886
    - Fix API permissions for multiple endpoints

v547 -> 2026-09-12 : https://github.com/inventree/InvenTree/pull/12850
    - Added more details to API token management

v546 -> 2026-09-12 : https://github.com/inventree/InvenTree/pull/12842
    - Added setting flags to the settings APIs (read-only)

v545 -> 2026-09-08 : https://github.com/inventree/InvenTree/pull/12808
    - Ensure consistent ordering of SSO options in API documentation

v544 -> 2026-09-07 : https://github.com/inventree/InvenTree/pull/12807
    - Adds filtering by filename on the Attachment list API endpoint

v543 -> 2026-09-05 : https://github.com/inventree/InvenTree/pull/12762
    - Adds admin APIs for managing SSO applications

v542 -> 2026-09-03 : https://github.com/inventree/InvenTree/pull/12731
    - Adds management APIs for oAuth2 provider applications

v541 -> 2026-09-03 : https://github.com/inventree/InvenTree/pull/12770
    - Prevent DELETE operation against the /api/user/me/ endpoint

v540 -> 2026-09-04 : https://github.com/inventree/InvenTree/pull/12773
    - Adds a "system_state" field to the info endpoint for non-critical general system state information

v539 -> 2026-09-02 : https://github.com/inventree/InvenTree/pull/12723
    - Adds search fields to AddressList, ContactList, UserList, GroupList, RuleSetList, and TokenListView API endpoints

v538 -> 2026-09-02 : https://github.com/inventree/InvenTree/pull/12763
    - Fix API permissions for the SelectionList endpoints

v537 -> 2026-08-31 : https://github.com/inventree/InvenTree/pull/11971
    - Removes direct "notes" field from any models which previously supported markdown notes
    - Adds a generic "Note" model which can be attached to any model type via a generic foreign key relationship
    - Allow multiple notes to be attached to a single object, and for notes to be created / edited / deleted via the API

v536 -> 2026-08-30 : https://github.com/inventree/InvenTree/pull/12713
    - Adds SCIM 2 provisioning support

v535 -> 2026-08-29 : https://github.com/inventree/InvenTree/pull/12739
    - Adds SSO registration API endpoint for creating new users via SSO

v534 -> 2026-08-21 : https://github.com/inventree/InvenTree/pull/12672
    - rename 'tags' filter to 'tag_name' to avoid name clash with the 'tags' field on various API endpoints

v533 -> 2026-08-18 : https://github.com/inventree/InvenTree/pull/12317
    - Refactors the PurchaseOrder, PurchaseOrderLineItem and PurchaseOrderExtraLine API endpoints to use DRF viewsets

v532 -> 2026-08-15 : https://github.com/inventree/InvenTree/pull/12422
    - Adds "piece_count" field to the BomItem model and API endpoints (for cut-to-length parts)

v531 -> 2026-08-13 : https://github.com/inventree/InvenTree/pull/12635
    - Adds "bulk update" support for the ReturnOrderLineItem API endpoint

v530 -> 2026-07-28 : https://github.com/inventree/InvenTree/pull/12487
    - Adds searching against ReportSnippet API endpoint

v529 -> 2026-07-26 : https://github.com/inventree/InvenTree/pull/12471
    - Adds "on_order" filter to the Part API
    - Enable sorting by "ordering" quantity on the Part API endpoint

v528 -> 2026-07-26 : https://github.com/inventree/InvenTree/pull/12469
    - Additional ordering options for SalesOrderAllocation API endpoint

v527 -> 2026-07-24 : https://github.com/inventree/InvenTree/pull/12454
    - Extend API with dedicated login-by-code re-send endpoint

v526 -> 2026-07-24 : https://github.com/inventree/InvenTree/pull/12463
    - Fix for data export on SalesOrderAllocation API endpoint

v525 -> 2026-07-20 : https://github.com/inventree/InvenTree/pull/12409
    - Type clarifications for some fields; no functional changes

v524 -> 2026-07-20 : https://github.com/inventree/InvenTree/pull/12393
    - Adds "discount" field to order line items (and extra line items)

v523 -> 2026-07-14 : https://github.com/inventree/InvenTree/pull/12391
    - Adds "bulk delete" support for order line item API endpoints (PurchaseOrder / SalesOrder / ReturnOrder / TransferOrder)
    - Adds "bulk delete" support for order extra line item API endpoints
    - Completed TransferOrder objects are now "locked" (controlled by the new TRANSFERORDER_EDIT_COMPLETED_ORDERS global setting)

v522 -> 2026-07-14 : https://github.com/inventree/InvenTree/pull/12388
    - Adds "unique" field to the ParameterTemplate model

v521 -> 2026-07-12 : https://github.com/inventree/InvenTree/pull/12360
    - Removes the MPTT mixin from the StockItem model, and removes the self-referential tree structure from the database.

v520 -> 2026-07-11 : https://github.com/inventree/InvenTree/pull/12310
    - Adds new "disassemble" API endpoint for stock items
    - Allows a stock item to be broken down into component parts, based on its Bill of Materials

v519 -> 2026-07-09 : https://github.com/inventree/InvenTree/pull/12334
    - Adds optional "roles" and "permissions" fields to the /user/me/ API endpoint, via the "?roles=true" query parameter

v518 -> 2026-07-09 : https://github.com/inventree/InvenTree/pull/12341
    - Enable import of internal part prices via the API

v517 -> 2026-07-08 : https://github.com/inventree/InvenTree/pull/12336
    - Fix currency code options for the PartPricing  model and API endpoints

v516 -> 2026-07-03 : https://github.com/inventree/InvenTree/pull/12295
    - Adds "consumable" field to the Part model and API endpoints

v515 -> 2026-07-03 : https://github.com/inventree/InvenTree/pull/12298
    - Change the file fields definition to binary (from uri) in the upload requests

v514 -> 2026-07-02 : https://github.com/inventree/InvenTree/pull/12294
    - Adds "duplicate" field to the BuildOrder, Company, ManufacturerPart, SupplierPart and SalesOrderShipment API endpoints
    - Order duplication options: renames "order_id" field to "original", which now performs primary-key validation
    - Part duplication options: renames "part" field to "original"

v513 -> 2026-06-25 : https://github.com/inventree/InvenTree/pull/12250
    - Adds "active" field to the ProjectCode model and API endpoints

v512 -> 2026-06-20 : https://github.com/inventree/InvenTree/pull/12022
    - Adds optional "merge" field to each item in the Stock Transfer API endpoint
    - When merge is enabled, transferred stock is combined into compatible existing stock at the destination
    - Stock merge tracking entries now include an "added" delta field.

v511 -> 2026-06-19 : https://github.com/inventree/InvenTree/pull/12204
    - Adds new filtering options to PartCategoryTree and StockLocationTree API endpoints

v510 -> 2026-06-18 : https://github.com/inventree/InvenTree/pull/12197
    - Require "staff" access permissions for the machine restart API endpoint

v509 -> 2026-06-17 : https://github.com/inventree/InvenTree/pull/12184
    - Adds "completed_row_count_history" and "row_count_history" fields to the DataImportSession model, which store the historic count of completed rows and total rows for a data import session.

v508 -> 2026-06-17 : https://github.com/inventree/InvenTree/pull/11982
   - An order's "status_custom_key" can be updated via PATCH API endpoint

v507 -> 2026-06-16 : https://github.com/inventree/InvenTree/pull/12180
    - Adds "lookup_field" parameter to the DataImportSessionSerializer, which allows for more flexible lookup of related objects during data import operations

v506 -> 2026-06-15 : https://github.com/inventree/InvenTree/pull/12168
    - Reduce permissions scope for a number of API endpoints, to improve security and ensure that users only have access to the data they need

v505 -> 2026-06-15 : https://github.com/inventree/InvenTree/pull/12165
    - Allow parameters to be specified against the PartCategory model

v504 -> 2026-06-13 : https://github.com/inventree/InvenTree/pull/12139
    - Adjustments to the SelectionList and SelectionListEntry API endpoints to support more efficient queries and data retrieval

v503 -> 2026-06-11 : https://github.com/inventree/InvenTree/pull/12155
    - Adds additional filtering and sorting options to the LabelTemplate API endpoint
    - Adds additional filtering and sorting options to the ReportTemplate API endpoint

v502 -> 2026-06-10 : https://github.com/inventree/InvenTree/pull/12142
    - Prevents users from printing reports or labels against models for which they do not have adequate permissions. This change improves the security of the system by ensuring that users cannot access or print reports or labels for models they do not have permission to view.

v501 -> 2026-06-05 : https://github.com/inventree/InvenTree/pull/12093
    - Adds "read_only" attribute to PluginSetting API endpoint, which indicates whether a particular plugin setting is read-only (i.e. cannot be modified via the API)

v500 -> 2026-06-03 : https://github.com/inventree/InvenTree/pull/12077
    - Adds "tags" fields to multiple new model types
    - Adds /api/tag/ endpoint for fetching tags
    - Enable filtering various model types by tags

v499 -> 2026-06-01 : https://github.com/inventree/InvenTree/pull/12057
    - Fixes search field issues on the BarcodeScanHistory API endpoint

v498 -> 2026-05-31 : https://github.com/inventree/InvenTree/pull/12055
    - Updates the "status_text" field for models which support custom status values

v497 -> 2026-05-27 : https://github.com/inventree/InvenTree/pull/12019
    - Adds "location" field to StockCount API endpoint

v496 -> 2026-05-26 : https://github.com/inventree/InvenTree/pull/12011
    - Add "creation_date" field to the StockItem API endpoint

v495 -> 2026-05-25 : https://github.com/inventree/InvenTree/pull/12000
    - Adds "auto-allocate" API endpoint for sales orders
    - Allow bulk-delete of SalesOrderAllocation objects via the API
    - Add new allocation options to the Build auto-allocate API endpoint

v494 -> 2026-05-23 : https://github.com/inventree/InvenTree/pull/11990
    - Offload build output operations to a background task, and return a task ID which can be used to monitor the progress of the task

v493 -> 2026-05-22 : https://github.com/inventree/InvenTree/pull/11961
    - Adds "thumbnail" field to the Attachment API endpoint, which provides a URL to a thumbnail image for image attachments (if available)

v492 -> 2026-05-22 : https://github.com/inventree/InvenTree/pull/11281
    - Add Transfer Order model and associated API endpoint

v491 -> 2026-05-21 : https://github.com/inventree/InvenTree/pull/11979
    - Add API serializer for deleting a part category
    - Add API serializer for deleting a stock location

v490 -> 2026-05-19 : https://github.com/inventree/InvenTree/pull/11963
    - Moves user-self-filtered endpoints to /user/me/ to make their security boundaries clearer

v489 -> 2026-05-18 : https://github.com/inventree/InvenTree/pull/11962
    - Removes the "remote_image" field from the Part API endpoint
    - Removes the "remote_image" field from the Company API endpoint

v488 -> 2026-05-17 : https://github.com/inventree/InvenTree/pull/11920
    - Allow renaming of attachments after upload via the API

v487 -> 2026-05-15 : https://github.com/inventree/InvenTree/pull/11948
    - Make SelectionList default nullable
    - Add icon to TreePath schema

v486 -> 2026-05-10 : https://github.com/inventree/InvenTree/pull/11914
    - Adds "maximum_stock" field to the Part model and associated API endpoints
    - Adds "high_stock" filter to the Part API endpoint to filter parts which are above their maximum stock level

v485 -> 2026-05-10 : https://github.com/inventree/InvenTree/pull/11631
    - Adds "raw_amount" field to the BomItem API endpoint

v484 -> 2026-05-10 : https://github.com/inventree/InvenTree/pull/11910
    - Adds more docstrings to (scheduled) tasks

v483 -> 2026-05-04 : https://github.com/inventree/InvenTree/pull/11861
    - Enable bulk-update operations on the BomItem API endpoint, allowing multiple BOM items to be updated in a single API call

v482 -> 2026-03-15 : https://github.com/inventree/InvenTree/pull/11540
    - Add id to the ordering fields of the Parts model

v481 -> 2026-04-28 : https://github.com/inventree/InvenTree/pull/11825
    - Adds new "bom" ruleset and associated permissions for BOM management, separate from the "part" ruleset which remains focused on part management

v480 -> 2026-04-27 : https://github.com/inventree/InvenTree/pull/11816
    - The "issued_by" field on the Build API endpoint is now read-only, and is automatically set to the current user when a build is created

v479 -> 2026-04-11 : https://github.com/inventree/InvenTree/pull/11723
    - POST /api/notifications/readall/ now requires a POST action
    - POST /api/admin/email/test/ - now returns a 200 on. a successful test
    - GET /api/notifications/ - now uses user-centric permissions, not a general read

v478 -> 2026-04-11 : https://github.com/inventree/InvenTree/pull/11073
    - Add OptionalField class for cleaner handling of optional fields in serializers

v477 -> 2026-04-11 : https://github.com/inventree/InvenTree/pull/11617
    - Non-functional refactor, adaptations of descriptions

v476 -> 2026-04-09 : https://github.com/inventree/InvenTree/pull/11705
    - Adds sorting / filtering / searching functionality to the SelectionListEntry API endpoint

v475 -> 2026-04-09 : https://github.com/inventree/InvenTree/pull/11702
    - Adds "updated" and "updated_by" fields to the LabelTemplate and ReportTemplate API endpoints

v474 -> 2026-04-08 : https://github.com/inventree/InvenTree/pull/11693
    - Adds DataImportMixin to the ManufacturerPartList API endpoint

v473 -> 2026-04-08 : https://github.com/inventree/InvenTree/pull/11692
    - Adds "line" field to PurchaseOrderLineItem and PurchaseOrderExtraLineItem API endpoints
    - Adds "line" field to SalesOrderLineItem and SalesOrderExtraLineItem API endpoints
    - Adds "line" field to ReturnOrderLineItem and ReturnOrderExtraLineItem API endpoints

v472 -> 2026-04-01 : https://github.com/inventree/InvenTree/pull/xxxx
    - Fixes writable fields on the user detail endpoint

v471 -> 2026-04-07 : https://github.com/inventree/InvenTree/pull/11685
    - Adds data importer support for the "SalesOrderShipment" model

v470 -> 2026-04-01 : https://github.com/inventree/InvenTree/pull/11659
    - Renames "is_staff" field to "is_admin" and updates help texts accordingly to highlight current security boundaries

v469 -> 2026-03-31 : https://github.com/inventree/InvenTree/pull/11641
    - Adds parameter support to the SalesOrderShipment model and API endpoints

v468 -> 2026-03-31 : https://github.com/inventree/InvenTree/pull/11649
    - Add ordering to contentype related fields - no functional changes

v467 -> 2026-03-20 : https://github.com/inventree/InvenTree/pull/11573
    - Fix definition for the "parent" field on the StockItemSerializer

v466 -> 2026-03-17 : https://github.com/inventree/InvenTree/pull/11525
    - SalesOrderShipmentComplete endpoint now returns a task ID which can be used to track the progress of the shipment completion process

v465 -> 2026-03-16 : https://github.com/inventree/InvenTree/pull/11529/
    - BuildOrderAutoAllocate endpoint now returns a task ID which can be used to track the progress of the auto-allocation process
    - BuildOrderConsume endpoint now returns a task ID which can be used to track the progress of the stock consumption process

v464 -> 2026-03-15 : https://github.com/inventree/InvenTree/pull/11527
    - Add API endpoint for monitoring the progress of a particular background task

v463 -> 2026-03-12 : https://github.com/inventree/InvenTree/pull/11499
    - Allow "bulk update" actions against StockItem endpoint

v462 -> 2026-03-12 : https://github.com/inventree/InvenTree/pull/11497
    - Allow "ScheduledTask" API endpoint to be filtered by "name" field

v461 -> 2026-03-10 : https://github.com/inventree/InvenTree/pull/11479
    - Adds option to copy parameters when duplicating an order via the API

v460 -> 2026-02-25 : https://github.com/inventree/InvenTree/pull/11374
    - Adds "updated_at" field to PurchaseOrder, SalesOrder and ReturnOrder API endpoints
    - Adds "updated_before" and "updated_after" date filters to all three order list endpoints
    - Adds "updated_at" ordering option to all three order list endpoints

v459 -> 2026-02-23 : https://github.com/inventree/InvenTree/pull/11411
    - Changed PurchaseOrderLine "auto_pricing" default value from true to false

v458 -> 2026-02-22 : https://github.com/inventree/InvenTree/pull/11401
    - Switches token refresh endpoint to use POST instead of GET (upstream allauth change)

v457 -> 2026-02-11 : https://github.com/inventree/InvenTree/pull/10887
    - Extend the "auto allocate" wizard API to include tracked items

v456 -> 2026-02-20 : https://github.com/inventree/InvenTree/pull/11303
    - Adds "primary" field to the SupplierPart API
    - Removes "default_supplier" field from the Part API

v455 -> 2026-02-19 : https://github.com/inventree/InvenTree/pull/11383
    - Adds "exists_for_model_id" filter to ParameterTemplate API endpoint
    - Adds "exists_for_related_model" filter to ParameterTemplate API endpoint
    - Adds "exists_for_related_model_id" filter to ParameterTemplate API endpoint

v454 -> 2026-02-19 : https://github.com/inventree/InvenTree/pull/11379
    - Adds "purchase_price" ordering option to StockItem API endpoint

v453 -> 2026-02-11 : https://github.com/inventree/InvenTree/pull/11244
    - Adds (internal) endpoint to end a observability tooling session

v452 -> 2026-02-10 : https://github.com/inventree/InvenTree/pull/11276
    - Adds "install_into_detail" field to the BuildItem API endpoint

v451 -> 2026-02-10 : https://github.com/inventree/InvenTree/pull/11277
    - Adds sorting to multiple part related endpoints (part, IPN, ...)

v450 -> 2026-02-10 : https://github.com/inventree/InvenTree/pull/11260
    - Adds "part" field to the StockItemTracking model and API endpoints
    - Additional filtering options for the StockItemTracking API endpoint

v449 -> 2026-02-07 : https://github.com/inventree/InvenTree/pull/11266
    - Add missing nullable annotations to PartStocktakeSerializer

v448 -> 2026-02-05 : https://github.com/inventree/InvenTree/pull/11257
    - Adds API endpoint for manually generating a stocktake entry

v447 -> 2026-02-02 : https://github.com/inventree/InvenTree/pull/11242
    - Adds "sub_part_active" filter to BomItem API endpoint

v446 -> 2026-02-01 : https://github.com/inventree/InvenTree/pull/11232
    - Allow ordering of test results by started_datetime and finished_datetime fields
    - Allow ordering of test results by test_station field

v445 -> 2026-01-29 : https://github.com/inventree/InvenTree/pull/11102
    - Added "allocated_lines" field to SalesOrderSerializer to track fully allocated line items

v444 -> 2026-01-27 : https://github.com/inventree/InvenTree/pull/11208
    - Add customize option to disable theme loading from user profile (mainly for demo site use)

v443 -> 2026-01-21 : https://github.com/inventree/InvenTree/pull/11177
    - Adds IPN ordering option for BomItem API endpoint
    - Adds IPN ordering option for BuildLine API endpoint

v442 -> 2026-01-17 : https://github.com/inventree/InvenTree/pull/11157
    - Typo fixes, no functional changes

v441 -> 2026-01-17 : https://github.com/inventree/InvenTree/pull/11153
    - Allow export of supplier part pricing data

v440 -> 2026-01-15 : https://github.com/inventree/InvenTree/pull/10796
    - Adds confirm and confirm_text to all settings

v439 -> 2026-01-09 : https://github.com/inventree/InvenTree/pull/11092
    - Add missing nullable annotations

v438 -> 2026-01-09 : https://github.com/inventree/InvenTree/pull/11104
    - Adds a simpler / faster health check endpoint at /api/system/health/

v437 -> 2026-01-07 : https://github.com/inventree/InvenTree/pull/11084
    - Adds generic parameter support for the StockLocation model

v436 -> 2026-01-06 : https://github.com/inventree/InvenTree/pull/11035
    - Removes model-specific metadata endpoints and replaces them with redirects
    - Adds new generic /api/metadata/<model_name>/ endpoint to retrieve metadata for any model

v435 -> 2025-12-16 : https://github.com/inventree/InvenTree/pull/11030
    - Adds token refresh endpoint to auth API

v434 -> 2025-12-16 : https://github.com/inventree/InvenTree/pull/11021
    - The "tags" fields (on various API endpoints) is now optional, and disabled by default
    - To request tags information, add "tags=true" to the API request query parameters

v433 -> 2025-12-16 : https://github.com/inventree/InvenTree/pull/11023
    - "substitutes" field on the BomItem API endpoint is now excluded by default
    - Add "?substitutes=true" query parameter to include substitute parts in BomItem API endpoint(s)

v432 -> 2025-12-15 : https://github.com/inventree/InvenTree/pull/11012
    - The "part_detail" field on the SupplierPart API endpoint is now optional
    - The "supplier_detail" field on the SupplierPart API endpoint is now optional
    - The "manufacturer_detail" field on the ManufacturerPart API endpoint is now optional
    - The "part_detail" field on the StockItem API is now disabled by default

v431 -> 2025-12-14 : https://github.com/inventree/InvenTree/pull/11006
    - Remove duplicate "address" field on the Company API endpoint
    - Make "primary_address" field optional on the Company API endpoint
    - Remove "address_count" field from the Company API endpoint

v430 -> 2025-12-04 : https://github.com/inventree/InvenTree/pull/10699
    - Removed the "PartParameter" and "PartParameterTemplate" API endpoints
    - Removed the "ManufacturerPartParameter" API endpoint
    - Added generic "Parameter" and "ParameterTemplate" API endpoints

v429 -> 2025-12-04 : https://github.com/inventree/InvenTree/pull/10938
    - Adjust default values for currency codes in the API schema
    - Note that this does not change any functional behavior, only the schema documentation

v428 -> 2025-11-28 : https://github.com/inventree/InvenTree/pull/10926
    - Various typo fixes in API - no functional changes

v427 -> 2025-11-24 : https://github.com/inventree/InvenTree/pull/10896
    - Fixes a spelling mistake in the API field labels

v426 -> 2025-11-19 : https://github.com/inventree/InvenTree/pull/10867
    - Adds optional "price_breaks" filter to the SupplierPart API endpoint

v425 -> 2025-11-11 : https://github.com/inventree/InvenTree/pull/10802
    - Adds "on_order" filter to the BuildLine API endpoint
    - Allow BuildLine list to be ordered by "on_order" and "in_production" fields

v424 -> 2025-11-11 : https://github.com/inventree/InvenTree/pull/10730
    - Adds more lower / upper bounds to integer fields in the API schema due to bump to Django 5.2- no functional changes

v423 -> 2025-11-05 : https://github.com/inventree/InvenTree/pull/10772
    - Adds "category_detail" field to BomItem API endpoints
    - Adds "category_detail" field to BuildLine API endpoints

v422 -> 2025-11-03 : https://github.com/inventree/InvenTree/pull/10750
    - Adds ability to search StockItem API by supplier SKU
    - Adds ability to search StockItem API by manufacturer MPN

v421 -> 2025-10-31 : https://github.com/inventree/InvenTree/pull/10724
    - Allow upload of attachments against SupplierPart objects via the API

v420 -> 2025-10-26 : https://github.com/inventree/InvenTree/pull/10675
    - Adds optional "customer_detail" filter to SalesOrderShipment API endpoint

v419 -> 2025-10-24 : https://github.com/inventree/InvenTree/pull/10659
    - Fixes regression introduced in v417 which reverted the changes from v416

v418 -> 2025-10-24 : https://github.com/inventree/InvenTree/pull/10657
    - Add "project_code" field(s) to OrderLineItem API endpoint(s)
    - Add "project_code" field(s) to ExtraOrderLineItem API endpoint(s)

v417 -> 2025-10-22 : https://github.com/inventree/InvenTree/pull/10654
    - Adds "checked" filter to SalesOrderShipment API endpoint
    - Adds "order_status" filter to SalesOrderShipment API endpoint
    - Adds "order_outstanding" filter to SalesOrderShipment API endpoint

v416 -> 2025-10-22 : https://github.com/inventree/InvenTree/pull/10651
    - Add missing nullable to make price_breaks (from v412) optional

v415 -> 2025-10-22 : https://github.com/inventree/InvenTree/pull/10650
    - Adds "shipment_address" fields to the SalesOrderShipment API endpoints

v414 -> 2025-10-20 : https://github.com/inventree/InvenTree/pull/10629
    - Add enums for all ordering fields in schema - no functional changes

v413 -> 2025-10-20 : https://github.com/inventree/InvenTree/pull/10624
    - Upstream fixes to django-allauth schema - no functional changes

v412 -> 2025-10-19 : https://github.com/inventree/InvenTree/pull/10549
    - added a new query parameter for the PartsList api: price_breaks (default: false)

v411 -> 2025-10-19 : https://github.com/inventree/InvenTree/pull/10630
    - Editorial changes to machine api - no functional changes

v410 -> 2025-10-12 : https://github.com/inventree/InvenTree/pull/9761
    - Add supplier search and import API endpoints
    - Add part parameter bulk create API endpoint

v409 -> 2025-10-17 : https://github.com/inventree/InvenTree/pull/10601
    - Adds ability to filter StockList API by manufacturer part ID

v408 -> 2025-10-13: https://github.com/inventree/InvenTree/pull/10561
    - Allow search of assembly fields in BOM API endpoint

v407 -> 2025-10-09: https://github.com/inventree/InvenTree/pull/10538
    - Breaking: Set error status code for plugin action call instead of just returning error data

v406 -> 2025-10-08: https://github.com/inventree/InvenTree/pull/10532
    - Set return type for background task overview
    - Implement serializer for part serial number detail

v405 -> 2025-10-07: https://github.com/inventree/InvenTree/pull/10530
    - Add response to generic/status endpoint
    - Fix logic for generic status model lookup to allow searching by class name string

v404 -> 2025-10-06: https://github.com/inventree/InvenTree/pull/10497
    - Add minimum_stock to PartBrief api response

v403 -> 2025-10-06: https://github.com/inventree/InvenTree/pull/10499
    - Adds ability to partially scrap a build output
    - Adds ability to partially complete a build output

v402 -> 2025-10-05 : https://github.com/inventree/InvenTree/pull/10495
    - Refactors 'part_detail' param in BuildList API endpoint
    - Refactors 'order_detail' param in GeneralExtraLineList API endpoint
    - Refactors 'part_detail', 'template_detail' param in PartParameterList / PartParameterDetail API endpoint

v401 -> 2025-10-05 : https://github.com/inventree/InvenTree/pull/10381
    - Adds machine properties to machine API endpoints

v400 -> 2025-10-05 : https://github.com/inventree/InvenTree/pull/10486
    - Adds return datatypes for admin/config and flags endpoints

v399 -> 2025-10-05 : https://github.com/inventree/InvenTree/pull/10445
    - Refactors 'customer_detail' param in SalesOrder API endpoint
    - Refactors 'customer_detail' param in ReturnOrder API endpoint
    - Refactors 'supplier_detail' param in PurchaseOrder API endpoint
    - Refactors 'part_detail' and 'order_detail' params in PurchaseOrderLineItem API endpoint
    - Refactors 'part_detail', 'item_detail' and 'order_detail' params in ReturnOrderLineItem API endpoint
    - Refactors 'part_detail', 'order_detail' and 'customer_detail' params in SalesOrderLineItem API endpoint
    - Refactors 'part_detail', 'item_detail', 'order_detail', 'location_detail' and 'customer_detail' params in SalesOrderAllocation API endpoint

v398 -> 2025-10-05 : https://github.com/inventree/InvenTree/pull/10487
    - Refactors 'part_detail', 'path_detail', 'supplier_part_detail', 'location_detail' and 'tests' params in Stock API endpoint

v397 -> 2025-10-01 : https://github.com/inventree/InvenTree/pull/10444
    - Refactors 'path_detail' param in StockLocation API endpoint
    - Refactors 'user_detail' and 'template_detail' params in StockItemTestResult API endpoint
    - Refactors 'item_detail' and 'user_detail' params in StockTracking API endpoint
    - Refactors 'include_installed' and 'stock_item' params in StockItemTestResult API endpoint

v396 -> 2025-10-01 : https://github.com/inventree/InvenTree/pull/10443
    - Refactors 'part_detail', 'manufacturer_detail' and 'pretty' params in Manufacturer API endpoint
    - Refactors 'manufacturer_part_detail' param in ManufacturerPartParameter API endpoint
    - Refactors 'part_detail' and 'supplier_detail' param in SupplierPriceBreak API endpoint

v395 -> 2025-10-01 : https://github.com/inventree/InvenTree/pull/10441
    - Refactors 'parameters', 'category_detail', 'location_detail' and 'path_detail' params in Part API endpoint
    - Refactors 'can_build', 'part_detail', 'sub_part_detail' and 'path_detail' params in BOM API endpoint
    - Refactors 'path_detail' params in user Category API endpoint
    - Refactors 'exclude_id', 'related' and 'exclude_related' params in Part API endpoint

v394 -> 2025-10-01 : https://github.com/inventree/InvenTree/pull/10438
    - Refactors 'bom_item_detail', 'assembly_detail', 'part_detail', 'build_detail' and 'allocations' params in BuildLine API endpoint
    - Refactors 'part_detail', 'location_detail', 'stock_detail' and 'build_detail' params in BuildItem API endpoint

v393 -> 2025-10-01 : https://github.com/inventree/InvenTree/pull/10437
    - Refactors 'user_detail', 'permission_detail', 'role_detail' params in user GroupList API endpoint

v392 -> 2025-09-22 : https://github.com/inventree/InvenTree/pull/10374
    - Refactors 'part_detail', 'supplier_detail', 'manufacturer_detail'and 'pretty' params in SupplierPartList API endpoint

v391 -> 2025-09-06 : https://github.com/inventree/InvenTree/pull/10279
    - Refactors 'exclude_tree', 'cascade', and 'location' filters in StockList API endpoint

v390 -> 2025-09-03 : https://github.com/inventree/InvenTree/pull/10257
    - Fixes limitation on adding virtual parts to a SalesOrder
    - Additional query filter options for BomItem API endpoint

v389 -> 2025-08-27 : https://github.com/inventree/InvenTree/pull/10214
    - Adds "output" filter to the BuildItem API endpoint
    - Removes undocumented 'output' query parameter handling

v388 -> 2025-08-23 : https://github.com/inventree/InvenTree/pull/10213
    - Disable paging on PurchaseOrderReceive call

v387 -> 2025-08-19 : https://github.com/inventree/InvenTree/pull/10188
    - Adds "update_records" field to the DataImportSession API

v386 -> 2025-08-11 : https://github.com/inventree/InvenTree/pull/8191
    - Adds "consumed" field to the BuildItem API
    - Adds API endpoint to consume stock against a BuildOrder

v385 -> 2025-08-15 : https://github.com/inventree/InvenTree/pull/10174
    - Adjust return type of PurchaseOrderReceive API serializer
    - Now returns list of of the created stock items when receiving

v384 -> 2025-08-08 : https://github.com/inventree/InvenTree/pull/9969
    - Bump allauth

v383 -> 2025-08-08 : https://github.com/inventree/InvenTree/pull/9969
    - Correctly apply changes listed in v358
    - Breaking: StockCreate now always returns a list of StockItem

v382 -> 2025-08-07 : https://github.com/inventree/InvenTree/pull/10146
    - Adds ability to "bulk create" test results via the API
    - Removes legacy functionality to auto-create test result templates based on provided test names

v381 -> 2025-08-06 : https://github.com/inventree/InvenTree/pull/10132
    - Refactor the "return stock item" API endpoint to align with other stock adjustment actions

v380 -> 2025-08-06 : https://github.com/inventree/InvenTree/pull/10135
    - Fixes "issued_by" filter for the BuildOrder list API endpoint

v379 -> 2025-08-04 : https://github.com/inventree/InvenTree/pull/10124
    - Removes "PartStocktakeReport" model and associated API endpoints
    - Remove "last_stocktake" field from the Part model
    - Remove "user" field from PartStocktake model
    - Remove "note" field from PartStocktake model

v378 -> 2025-08-01 : https://github.com/inventree/InvenTree/pull/10111
    - Adds "scheduled_to_build" annotated field to BuildLine serializer

v377 -> 2025-08-01 : https://github.com/inventree/InvenTree/pull/10109
    - Allow email records to be deleted via the API

v376 -> 2025-08-01 : https://github.com/inventree/InvenTree/pull/10108
    - Fix search fields for ReturnOrderLineItem API list endpoint

v375 -> 2025-07-28 : https://github.com/inventree/InvenTree/pull/10095
    - Sorts searched fields to keep API stable

v374 -> 2025-07-28 : https://github.com/inventree/InvenTree/pull/10092
    - Add nullable to a few details fields that lack it
    - Add the list of searched fields to the search parameter comments

v373 -> 2025-06-21 : https://github.com/inventree/InvenTree/pull/9735
    - Adds PluginUserSetting model (and associated endpoints)
    - Remove NotificationSetting model (and associated endpoints)

v372 -> 2025-07-19 : https://github.com/inventree/InvenTree/pull/10056
    - Adds BOM validation information to the Part API

v371 -> 2025-07-18 : https://github.com/inventree/InvenTree/pull/10042
    - Adds "setup_quantity" and "attrition" fields to BomItem API endpoints
    - Remove "overage" field from BomItem API endpoints
    - Adds "rounding_multiple" field to BomItem API endpoints

v370 -> 2025-07-17 : https://github.com/inventree/InvenTree/pull/10036
    - Adds optional "assembly_detail" information to BuildLine API endpoint
    - Adds "include_variants" filter to SalesOrderLineItem API endpoint
    - Improves the "PartRequirements" API endpoint to include variant aggregations

v369 -> 2025-07-15 : https://github.com/inventree/InvenTree/pull/10023
    - Adds "note", "updated", "updated_by" fields to the PartParameter API endpoints

v368 -> 2025-07-11 : https://github.com/inventree/InvenTree/pull/9673
    - Adds 'tax_id' to company model
    - Adds 'tax_id' to search fields in the 'CompanyList' API endpoint

v367 -> 2025-07-10 : https://github.com/inventree/InvenTree/pull/10001
    - Adds OAuth2 scopes for importer sessions

v366 -> 2025-07-09 : https://github.com/inventree/InvenTree/pull/9987
    - Adds "category" filter to BomItem API endpoint

v365 -> 2025-07-09 : https://github.com/inventree/InvenTree/pull/9984
    - Allow filtering of DataOutput API by "user" field
    - Allow individual deletion of DataOutput objects via the API

v364 -> 2025-07-06 : https://github.com/inventree/InvenTree/pull/9962
    - Fix permissions for the DataImportSession API endpoints

v363 -> 2025-07-04 : https://github.com/inventree/InvenTree/pull/9954
    - Adds "user_detail" field to the ApiToken serializer

v362 -> 2025-07-02 : https://github.com/inventree/InvenTree/pull/9939
    - Allow filtering of BuildItem API by "location" of StockItem
    - Allow filtering of SalesOrderAllocation API by "location" of StockItem

v361 -> 2025-07-03 : https://github.com/inventree/InvenTree/pull/9944
    - Enable SalesOrderAllocation list to be filtered by part IPN value
    - Enable SalesOrderAllocation list to be ordered by part MPN value

v360 -> 2025-07-02 : https://github.com/inventree/InvenTree/pull/9937
    - Provide more detailed StockItem information in the BuildItem serializer
    - Provide more detailed StockItem information in the SalesOrderAllocation serializer

v359 -> 2025-07-01 : https://github.com/inventree/InvenTree/pull/9909
    - Fixes annotated types for various part fields

v358 -> 2025-06-25 : https://github.com/inventree/InvenTree/pull/9857
    - Provide list of generated stock items against "StockItemSerialize" API endpoint
    - Provide list of generated stock items against "StockList" API endpoint
    - Provide list of generated stock items against "BuildOutputCreate" API endpoint

v357 -> 2025-06-25 : https://github.com/inventree/InvenTree/pull/9856
    - Adds "units" field to PluginSetting API endpoints

v356 -> 2025-06-20 : https://github.com/inventree/InvenTree/pull/9817
    - Enable generation of reports against the Company model type

v355 -> 2025-06-20 : https://github.com/inventree/InvenTree/pull/9811
    - Removes legacy "PartScheduling" API endpoints

v354 -> 2025-06-09 : https://github.com/inventree/InvenTree/pull/9532
    - Adds "merge" field to the ReportTemplate model

v353 -> 2025-06-19 : https://github.com/inventree/InvenTree/pull/9608
    - Adds email endpoints

v352 -> 2025-06-18 : https://github.com/inventree/InvenTree/pull/9803
    - Make PurchaseOrderLineItem link to BuildOrder reference nullable
    - Add valid fields to ordering field descriptions

v351 -> 2025-06-18 : https://github.com/inventree/InvenTree/pull/9602
    - Adds password reset API endpoint for admin users

v350 -> 2025-06-17 : https://github.com/inventree/InvenTree/pull/9798
    - Adds "can_build" field to the part requirements API endpoint
    - Remove "allocated" and "required" fields from the part requirements API endpoint
    - Add detailed serializer to the part requirements API endpoint

v349 -> 2025-06-13 : https://github.com/inventree/InvenTree/pull/9574
    - Remove the 'create_child_builds' flag from the BuildOrder creation API endpoint

v348 -> 2025-06-12 : https://github.com/inventree/InvenTree/pull/9312
    - Adds "external" flag for BuildOrder
    - Adds link between PurchaseOrderLineItem and BuildOrder

v347 -> 2025-06-12 : https://github.com/inventree/InvenTree/pull/9764
    - Adds "copy_tests" field to the DuplicatePart API endpoint

v346 -> 2025-06-07 : https://github.com/inventree/InvenTree/pull/9718
    - Adds "read_only" field to the GlobalSettings API endpoint(s)

v345 -> 2025-06-07 : https://github.com/inventree/InvenTree/pull/9745
    - Adds barcode information to SalesOrderShipment API endpoint

v344 -> 2025-06-02 : https://github.com/inventree/InvenTree/pull/9714
    - Updates allauth version and adds device trust as a factor

v343 -> 2025-06-02 : https://github.com/inventree/InvenTree/pull/9717
    - Add ISO currency codes to the description text for currency options

v342 -> 2025-05-09 : https://github.com/inventree/InvenTree/pull/9651
    - Fix serializer to match Generate API for serial numbers

v341 -> 2025-04-21 : https://github.com/inventree/InvenTree/pull/9547
    - Require pagination limit on list queries

v340 -> 2025-04-15 : https://github.com/inventree/InvenTree/pull/9546
    - Add nullable to various fields to make them not required

v339 -> 2025-04-15 : https://github.com/inventree/InvenTree/pull/9283
    - Remove need for source in /plugins/ui/features

v338 -> 2025-04-15 : https://github.com/inventree/InvenTree/pull/9333
    - Adds oAuth2 support for the API

v337 -> 2025-04-15 : https://github.com/inventree/InvenTree/pull/9505
    - Adds API endpoint with extra serial number information for a given StockItem object

v336 -> 2025-04-10 : https://github.com/inventree/InvenTree/pull/9492
    - Fixed query and response serialization for units_all and version_text
    - Fixed LicenseView and VersionInformation serialization

v335 -> 2025-04-09 : https://github.com/inventree/InvenTree/pull/9476
    - Adds "roles" detail to the Group API endpoint
    - Adds "users" detail to the Group API endpoint
    - Adds "groups" detail to the User API endpoint

v334 -> 2025-04-08 : https://github.com/inventree/InvenTree/pull/9453
    - Fixes various operationId and enum collisions and help texts

v333 -> 2025-04-03 : https://github.com/inventree/InvenTree/pull/9452
    - Currency string is no longer restricted to a hardcoded enum
    - Customizable status keys are no longer hardcoded enum values

v332 -> 2025-04-02 : https://github.com/inventree/InvenTree/pull/9393
    - Adds 'search_notes' parameter to all searchable API endpoints

v331 -> 2025-04-01 : https://github.com/inventree/InvenTree/pull/9437
    - Set correct types on various formerly-string PK fields as well permissions
    - Include metadata request and response types

v330 -> 2025-03-31 : https://github.com/inventree/InvenTree/pull/9420
    - Deconflict operation id between single and bulk destroy operations
    - Add request body definition for bulk destroy operations

v329 -> 2025-03-30 : https://github.com/inventree/InvenTree/pull/9399
    - Convert url path regex-specified PKs to int

v328 -> 2025-03-29 : https://github.com/inventree/InvenTree/pull/9407
    - Updates schema to include paging arguments

v327 -> 2025-03-20 : https://github.com/inventree/InvenTree/pull/9339
    - Adds "is_mandatory" field to the Plugin API
    - Adds ability to filter by "mandatory" status in the Plugin API

v326 -> 2025-03-18 : https://github.com/inventree/InvenTree/pull/9096
    - Overhaul the data-export API functionality
    - Allow customization of data exporting via plugins
    - Consolidate LabelOutput and ReportOutput API endpoints into single DataOutput endpoint

v325 -> 2024-03-17 : https://github.com/inventree/InvenTree/pull/9244
    - Adds the option for superusers to list all user tokens
    - Make list endpoints sortable, filterable and searchable

v324 -> 2025-03-17 : https://github.com/inventree/InvenTree/pull/9320
    - Adds BulkUpdate support for the SalesOrderAllocation model
    - Adds BulkUpdate support for the PartCategory model
    - Adds BulkUpdate support for the StockLocation model

v323 -> 2025-03-17 : https://github.com/inventree/InvenTree/pull/9313
    - Adds BulkUpdate support to the Part API endpoint
    - Remove legacy API endpoint to set part category for multiple parts

v322 -> 2025-03-16 : https://github.com/inventree/InvenTree/pull/8933
    - Add min_date and max_date query filters for orders, for use in calendar views

v321 -> 2025-03-06 : https://github.com/inventree/InvenTree/pull/9236
    - Adds conditionally-returned fields to the schema to match API behavior
    - Removes required flag for nullable read-only fields to match API behavior

v320 -> 2025-03-05 : https://github.com/inventree/InvenTree/pull/9243
    - Link fields are now up to 2000 chars long

v319 -> 2025-03-04 : https://github.com/inventree/InvenTree/pull/9199
    - Add detail API endpoint for the LabelOutput model
    - Add detail API endpoint for the ReportOutput model

v318 -> 2025-02-25 : https://github.com/inventree/InvenTree/pull/9116
    - Adds user profile API endpoints

v317 -> 2025-02-26 : https://github.com/inventree/InvenTree/pull/9143
    - Default 'overdue' field to False in Build serializer
    - Add allow_null to various fields in Build, Settings, Order, Part, and Stock serializers
    - Add type hints to Users model to properly type fields

v316 -> 2025-02-26 : https://github.com/inventree/InvenTree/pull/9185
    - Allow 'icon' field to be nullified in the PartCategory API
    - Allow 'custom_icon' field to be nullified in the StockLocation API

v315 -> 2025-02-22 : https://github.com/inventree/InvenTree/pull/9150
    - Remove outdated 'url' field from some API endpoints

v314 -> 2025-02-17 : https://github.com/inventree/InvenTree/pull/6293
    - Removes a considerable amount of old auth endpoints
    - Introduces allauth-provided auth endpoints

v313 -> 2025-02-17 : https://github.com/inventree/InvenTree/pull/9087
    - Adds instance id optionally to the info view endpoint

v312 -> 2025-02-15 : https://github.com/inventree/InvenTree/pull/9079
    - Remove old API endpoints associated with legacy BOM import functionality

v311 -> 2025-02-14 : https://github.com/inventree/InvenTree/pull/9076
    - Adds "model_filters" attribute to settings API

v310 -> 2025-02-14 : https://github.com/inventree/InvenTree/pull/9077
    - Adds 'is_variant' filter to the Part list API

v309 -> 2025-02-02 : https://github.com/inventree/InvenTree/pull/9008
    - Bug fixes for the "Part" serializer
    - Fixes for data import API endpoints

v308 -> 2025-02-01 : https://github.com/inventree/InvenTree/pull/9003
    - Adds extra detail to the ReportOutput and LabelOutput API endpoints
    - Allows ordering of output list endpoints

v307 -> 2025-01-29 : https://github.com/inventree/InvenTree/pull/8969
    - Extend Info Endpoint to include customizations

v306 -> 2025-01-28 : https://github.com/inventree/InvenTree/pull/8966
    - Adds "start_date" to PurchasesOrder API
    - Adds "start_date" to SalesOrder API
    - Adds "start_date" to ReturnOrder API
    - Updated API filters

v305 -> 2025-01-26 : https://github.com/inventree/InvenTree/pull/8950
    - Bug fixes for the SupplierPart API
    - Refactoring for data export via API

v304 -> 2025-01-22 : https://github.com/inventree/InvenTree/pull/8940
    - Adds "category" filter to build list API

v303 -> 2025-01-20 : https://github.com/inventree/InvenTree/pull/8915
    - Adds "start_date" field to Build model and API endpoints
    - Adds additional API filtering and sorting options for Build list

v302 -> 2025-01-18 : https://github.com/inventree/InvenTree/pull/8905
    - Fix schema definition on the /label/print endpoint

v301 -> 2025-01-14 : https://github.com/inventree/InvenTree/pull/8894
    - Remove ui preferences from the API

v300 -> 2025-01-13 : https://github.com/inventree/InvenTree/pull/8886
    - Allow null value for 'expiry_date' field introduced in #8867

v299 -> 2025-01-10 : https://github.com/inventree/InvenTree/pull/8867
    - Adds 'expiry_date' field to the PurchaseOrderReceive API endpoint
    - Adds 'default_expiry` field to the PartBriefSerializer, affecting API endpoints which use it

v298 -> 2025-01-07 : https://github.com/inventree/InvenTree/pull/8848
    - Adds 'created_by' field to PurchaseOrder API endpoints
    - Adds 'created_by' field to SalesOrder API endpoints
    - Adds 'created_by' field to ReturnOrder API endpoints

v297 -> 2024-12-29 : https://github.com/inventree/InvenTree/pull/8438
    - Adjustments to the CustomUserState API endpoints and serializers

v296 -> 2024-12-25 : https://github.com/inventree/InvenTree/pull/8732
    - Adjust default "part_detail" behavior for StockItem API endpoints

v295 -> 2024-12-23 : https://github.com/inventree/InvenTree/pull/8746
    - Improve API documentation for build APIs

v294 -> 2024-12-23 : https://github.com/inventree/InvenTree/pull/8738
    - Extends registration API documentation

v293 -> 2024-12-14 : https://github.com/inventree/InvenTree/pull/8658
    - Adds new fields to the supplier barcode API endpoints

v292 -> 2024-12-03 : https://github.com/inventree/InvenTree/pull/8625
    - Add "on_order" and "in_stock" annotations to SupplierPart API
    - Enhanced filtering for the SupplierPart API

v291 -> 2024-11-30 : https://github.com/inventree/InvenTree/pull/8596
    - Allow null / empty values for plugin settings

v290 -> 2024-11-29 : https://github.com/inventree/InvenTree/pull/8590
    - Adds "quantity" field to ReturnOrderLineItem model and API

v289 -> 2024-11-27 : https://github.com/inventree/InvenTree/pull/8570
    - Enable status change when transferring stock items

v288 -> 2024-11-27 : https://github.com/inventree/InvenTree/pull/8574
    - Adds "consumed" filter to StockItem API

v287 -> 2024-11-27 : https://github.com/inventree/InvenTree/pull/8571
    - Adds ability to set stock status when returning items from a customer

v286 -> 2024-11-26 : https://github.com/inventree/InvenTree/pull/8054
    - Adds "SelectionList" and "SelectionListEntry" API endpoints

v285 -> 2024-11-25 : https://github.com/inventree/InvenTree/pull/8559
    - Adds better description for registration endpoints

v284 -> 2024-11-25 : https://github.com/inventree/InvenTree/pull/8544
    - Adds new date filters to the StockItem API
    - Adds new date filters to the BuildOrder API
    - Adds new date filters to the SalesOrder API
    - Adds new date filters to the PurchaseOrder API
    - Adds new date filters to the ReturnOrder API

v283 -> 2024-11-20 : https://github.com/inventree/InvenTree/pull/8524
    - Adds "note" field to the PartRelated API endpoint

v282 -> 2024-11-19 : https://github.com/inventree/InvenTree/pull/8487
    - Remove the "test statistics" API endpoints
    - This is now provided via a custom plugin

v281 -> 2024-11-15 : https://github.com/inventree/InvenTree/pull/8480
    - Fixes StockHistory API data serialization

v280 -> 2024-11-10 : https://github.com/inventree/InvenTree/pull/8461
    - Makes schema for API information endpoint more informing
    - Removes general not found endpoint

v279 -> 2024-11-09 : https://github.com/inventree/InvenTree/pull/8458
    - Adds "order_outstanding" and "part" filters to the BuildLine API endpoint
    - Adds "order_outstanding" filter to the SalesOrderLineItem API endpoint

v278 -> 2024-11-07 : https://github.com/inventree/InvenTree/pull/8445
    - Updates to the SalesOrder API endpoints
    - Add "shipment count" information to the SalesOrder API endpoints
    - Allow null value for SalesOrderAllocation.shipment field
    - Additional filtering options for allocation endpoints

v277 -> 2024-11-01 : https://github.com/inventree/InvenTree/pull/8278
    - Allow build order list to be filtered by "outstanding" (alias for "active")

v276 -> 2024-10-31 : https://github.com/inventree/InvenTree/pull/8403
    - Adds 'destination' field to the PurchaseOrder model and API endpoints

v275 -> 2024-10-31 : https://github.com/inventree/InvenTree/pull/8396
    - Adds SKU and MPN fields to the StockItem serializer
    - Additional export options for the StockItem serializer

v274 -> 2024-10-29 : https://github.com/inventree/InvenTree/pull/8392
    - Add more detailed information to NotificationEntry API serializer

v273 -> 2024-10-28 : https://github.com/inventree/InvenTree/pull/8376
    - Fixes for the BuildLine API endpoint

v272 -> 2024-10-25 : https://github.com/inventree/InvenTree/pull/8343
    - Adjustments to BuildLine API serializers

v271 -> 2024-10-22 : https://github.com/inventree/InvenTree/pull/8331
    - Fixes for SalesOrderLineItem endpoints

v270 -> 2024-10-19 : https://github.com/inventree/InvenTree/pull/8307
    - Adds missing date fields from order API endpoint(s)

v269 -> 2024-10-16 : https://github.com/inventree/InvenTree/pull/8295
    - Adds "include_variants" filter to the BuildOrder API endpoint
    - Adds "include_variants" filter to the SalesOrder API endpoint
    - Adds "include_variants" filter to the PurchaseOrderLineItem API endpoint
    - Adds "include_variants" filter to the ReturnOrder API endpoint

v268 -> 2024-10-11 : https://github.com/inventree/InvenTree/pull/8274
    - Adds "in_stock" attribute to the StockItem serializer

v267 -> 2024-10-8 : https://github.com/inventree/InvenTree/pull/8250
    - Remove "allocations" field from the SalesOrderShipment API endpoint(s)
    - Add "allocated_items" field to the SalesOrderShipment API endpoint(s)

v266 -> 2024-10-07 : https://github.com/inventree/InvenTree/pull/8249
    - Tweak SalesOrderShipment API for more efficient data retrieval

v265 -> 2024-10-07 : https://github.com/inventree/InvenTree/pull/8228
    - Adds API endpoint for providing custom admin integration details for plugins

v264 -> 2024-10-03 : https://github.com/inventree/InvenTree/pull/8231
    - Adds Sales Order Shipment attachment model type

v263 -> 2024-09-30 : https://github.com/inventree/InvenTree/pull/8194
    - Adds Sales Order Shipment report

v262 -> 2024-09-30 : https://github.com/inventree/InvenTree/pull/8220
    - Tweak permission requirements for uninstalling plugins via API

v261 -> 2024-09-26 : https://github.com/inventree/InvenTree/pull/8184
    - Fixes for BuildOrder API serializers

v260 -> 2024-09-26 : https://github.com/inventree/InvenTree/pull/8190
    - Adds facility for server-side context data to be passed to client-side plugins

v259 -> 2024-09-20 : https://github.com/inventree/InvenTree/pull/8137
    - Implements new API endpoint for enabling custom UI features via plugins

v258 -> 2024-09-24 : https://github.com/inventree/InvenTree/pull/8163
    - Enhances the existing PartScheduling API endpoint
    - Adds a formal DRF serializer to the endpoint

v257 -> 2024-09-22 : https://github.com/inventree/InvenTree/pull/8150
    - Adds API endpoint for reporting barcode scan history

v256 -> 2024-09-19 : https://github.com/inventree/InvenTree/pull/7704
    - Adjustments for "stocktake" (stock history) API endpoints

v255 -> 2024-09-19 : https://github.com/inventree/InvenTree/pull/8145
    - Enables copying line items when duplicating an order

v254 -> 2024-09-14 : https://github.com/inventree/InvenTree/pull/7470
    - Implements new API endpoints for enabling custom UI functionality via plugins

v253 -> 2024-09-14 : https://github.com/inventree/InvenTree/pull/7944
    - Adjustments for user API endpoints

v252 -> 2024-09-13 : https://github.com/inventree/InvenTree/pull/8040
    - Add endpoint for listing all known units

v251 -> 2024-09-06 : https://github.com/inventree/InvenTree/pull/8018
    - Adds "attach_to_model" field to the ReportTemplate model

v250 -> 2024-09-04 : https://github.com/inventree/InvenTree/pull/8069
    - Fixes 'revision' field definition in Part serializer

v249 -> 2024-08-23 : https://github.com/inventree/InvenTree/pull/7978
    - Sort status enums

v248 -> 2024-08-23 : https://github.com/inventree/InvenTree/pull/7965
    - Small adjustments to labels for new custom status fields

v247 -> 2024-08-22 : https://github.com/inventree/InvenTree/pull/7956
    - Adjust "attachment" field on StockItemTestResult serializer
    - Allow null values for attachment

v246 -> 2024-08-21 : https://github.com/inventree/InvenTree/pull/7862
    - Adds custom status fields to various serializers
    - Adds endpoints to admin custom status fields

v245 -> 2024-08-21 : https://github.com/inventree/InvenTree/pull/7520
    - Documented pagination fields (no functional changes)

v244 -> 2024-08-21 : https://github.com/inventree/InvenTree/pull/7941
    - Adds "create_child_builds" field to the Build API
    - Write-only field to create child builds from the API
    - Only available when creating a new build order

v243 -> 2024-08-21 : https://github.com/inventree/InvenTree/pull/7940
    - Expose "ancestor" filter to the BuildOrder API

v242 -> 2024-08-20 : https://github.com/inventree/InvenTree/pull/7932
    - Adds "level" attribute to BuildOrder serializer
    - Allow ordering of BuildOrder API by "level" attribute
    - Allow "parent" filter for BuildOrder API to have "cascade=True" option

v241 -> 2024-08-18 : https://github.com/inventree/InvenTree/pull/7906
    - Adjusts required fields for the MeUserDetail endpoint

v240 -> 2024-08-16 : https://github.com/inventree/InvenTree/pull/7900
    - Adjust "issued_by" filter for the BuildOrder list endpoint
    - Adjust "assigned_to" filter for the BuildOrder list endpoint

v239 -> 2024-08-15 : https://github.com/inventree/InvenTree/pull/7888
    - Adds "testable" field to the Part model
    - Adds associated filters to various API endpoints

v238 -> 2024-08-14 : https://github.com/inventree/InvenTree/pull/7874
    - Add "assembly" filter to BuildLine API endpoint

v237 -> 2024-08-13 : https://github.com/inventree/InvenTree/pull/7863
    - Reimplement "bulk delete" operation for Attachment model
    - Fix permission checks for Attachment API endpoints

v236 -> 2024-08-10 : https://github.com/inventree/InvenTree/pull/7844
    - Adds "supplier_name" to the PurchaseOrder API serializer

v235 -> 2024-08-08 : https://github.com/inventree/InvenTree/pull/7837
    - Adds "on_order" quantity to SalesOrderLineItem serializer
    - Adds "building" quantity to SalesOrderLineItem serializer

v234 -> 2024-08-08 : https://github.com/inventree/InvenTree/pull/7829
    - Fixes bug in the plugin metadata endpoint

v233 -> 2024-08-04 : https://github.com/inventree/InvenTree/pull/7807
    - Adds new endpoints for managing state of build orders
    - Adds new endpoints for managing state of purchase orders
    - Adds new endpoints for managing state of sales orders
    - Adds new endpoints for managing state of return orders

v232 -> 2024-08-03 : https://github.com/inventree/InvenTree/pull/7793
    - Allow ordering of SalesOrderShipment API by 'shipment_date' and 'delivery_date'

v231 -> 2024-08-03 : https://github.com/inventree/InvenTree/pull/7794
    - Optimize BuildItem and BuildLine serializers to improve API efficiency

v230 -> 2024-05-05 : https://github.com/inventree/InvenTree/pull/7164
    - Adds test statistics endpoint

v229 -> 2024-07-31 : https://github.com/inventree/InvenTree/pull/7775
    - Add extra exportable fields to the BomItem serializer

v228 -> 2024-07-18 : https://github.com/inventree/InvenTree/pull/7684
    - Adds "icon" field to the PartCategory.path and StockLocation.path API
    - Adds icon packages API endpoint

v227 -> 2024-07-19 : https://github.com/inventree/InvenTree/pull/7693/
    - Adds endpoints to list and revoke the tokens issued to the current user

v226 -> 2024-07-15 : https://github.com/inventree/InvenTree/pull/7648
    - Adds barcode generation API endpoint

v225 -> 2024-07-17 : https://github.com/inventree/InvenTree/pull/7671
    - Adds "filters" field to DataImportSession API

v224 -> 2024-07-14 : https://github.com/inventree/InvenTree/pull/7667
    - Add notes field to ManufacturerPart and SupplierPart API endpoints

v223 -> 2024-07-14 : https://github.com/inventree/InvenTree/pull/7649
    - Allow adjustment of "packaging" field when receiving items against a purchase order

v222 -> 2024-07-14 : https://github.com/inventree/InvenTree/pull/7635
    - Adjust the BomItem API endpoint to improve data import process

v221 -> 2024-07-13 : https://github.com/inventree/InvenTree/pull/7636
    - Adds missing fields from StockItemBriefSerializer
    - Adds missing fields from PartBriefSerializer
    - Adds extra exportable fields to BuildItemSerializer

v220 -> 2024-07-11 : https://github.com/inventree/InvenTree/pull/7585
    - Adds "revision_of" field to Part serializer
    - Adds new API filters for "revision" status

v219 -> 2024-07-11 : https://github.com/inventree/InvenTree/pull/7611
    - Adds new fields to the BuildItem API endpoints
    - Adds new ordering / filtering options to the BuildItem API endpoints

v218 -> 2024-07-11 : https://github.com/inventree/InvenTree/pull/7619
    - Adds "can_build" field to the BomItem API

v217 -> 2024-07-09 : https://github.com/inventree/InvenTree/pull/7599
    - Fixes bug in "project_code" field for order API endpoints

v216 -> 2024-07-08 : https://github.com/inventree/InvenTree/pull/7595
    - Moves API endpoint for contenttype lookup by model name

v215 -> 2024-07-09 : https://github.com/inventree/InvenTree/pull/7591
    - Adds additional fields to the BuildLine serializer

v214 -> 2024-07-08 : https://github.com/inventree/InvenTree/pull/7587
    - Adds "default_location_detail" field to the Part API

v213 -> 2024-07-06 : https://github.com/inventree/InvenTree/pull/7527
    - Adds 'locked' field to Part API

v212 -> 2024-07-06 : https://github.com/inventree/InvenTree/pull/7562
    - Makes API generation more robust (no functional changes)

v211 -> 2024-06-26 : https://github.com/inventree/InvenTree/pull/6911
    - Adds API endpoints for managing data import and export

v210 -> 2024-06-26 : https://github.com/inventree/InvenTree/pull/7518
    - Adds translatable text to User API fields

v209 -> 2024-06-26 : https://github.com/inventree/InvenTree/pull/7514
    - Add "top_level" filter to PartCategory API endpoint
    - Add "top_level" filter to StockLocation API endpoint

v208 -> 2024-06-19 : https://github.com/inventree/InvenTree/pull/7479
    - Adds documentation for the user roles API endpoint (no functional changes)

v207 -> 2024-06-09 : https://github.com/inventree/InvenTree/pull/7420
    - Moves all "Attachment" models into a single table
    - All "Attachment" operations are now performed at /api/attachment/
    - Add permissions information to /api/user/roles/ endpoint

v206 -> 2024-06-08 : https://github.com/inventree/InvenTree/pull/7417
    - Adds "choices" field to the PartTestTemplate model

v205 -> 2024-06-03 : https://github.com/inventree/InvenTree/pull/7284
    - Added model_type and model_id fields to the "NotesImage" serializer

v204 -> 2024-06-03 : https://github.com/inventree/InvenTree/pull/7393
    - Fixes previous API update which resulted in inconsistent ordering of currency codes

v203 -> 2024-06-03 : https://github.com/inventree/InvenTree/pull/7390
    - Currency codes are now configurable as a run-time setting

v202 -> 2024-05-27 : https://github.com/inventree/InvenTree/pull/7343
    - Adjust "required" attribute of Part.category field to be optional

v201 -> 2024-05-21 : https://github.com/inventree/InvenTree/pull/7074
    - Major refactor of the report template / report printing interface
    - This is a *breaking change* to the report template API

v200 -> 2024-05-20 : https://github.com/inventree/InvenTree/pull/7000
    - Adds API endpoint for generating custom batch codes
    - Adds API endpoint for generating custom serial numbers

v199 -> 2024-05-20 : https://github.com/inventree/InvenTree/pull/7264
    - Expose "bom_valid" filter for the Part API
    - Expose "starred" filter for the Part API

v198 -> 2024-05-19 : https://github.com/inventree/InvenTree/pull/7258
    - Fixed lookup field conflicts in the plugins API

v197 -> 2024-05-14 : https://github.com/inventree/InvenTree/pull/7224
    - Refactor the plugin API endpoints to use the plugin "key" for lookup, rather than the PK value

v196 -> 2024-05-05 : https://github.com/inventree/InvenTree/pull/7160
    - Adds "location" field to BuildOutputComplete API endpoint

v195 -> 2024-05-03 : https://github.com/inventree/InvenTree/pull/7153
    - Fixes bug in BuildOrderCancel API endpoint

v194 -> 2024-05-01 : https://github.com/inventree/InvenTree/pull/7147
    -  Adds field description to the currency_exchange_retrieve API call

v193 -> 2024-04-30 : https://github.com/inventree/InvenTree/pull/7144
    - Adds "assigned_to" filter to PurchaseOrder / SalesOrder / ReturnOrder API endpoints

v192 -> 2024-04-23 : https://github.com/inventree/InvenTree/pull/7106
    - Adds 'trackable' ordering option to BuildLineLabel API endpoint

v191 -> 2024-04-22 : https://github.com/inventree/InvenTree/pull/7079
    - Adds API endpoints for Contenttype model

v190 -> 2024-04-19 : https://github.com/inventree/InvenTree/pull/7024
    - Adds "active" field to the Company API endpoints
    - Allow company list to be filtered by "active" status

v189 -> 2024-04-19 : https://github.com/inventree/InvenTree/pull/7066
    - Adds "currency" field to CompanyBriefSerializer class

v188 -> 2024-04-16 : https://github.com/inventree/InvenTree/pull/6970
    - Adds session authentication support for the API
    - Improvements for login / logout endpoints for better support of React web interface

v187 -> 2024-04-10 : https://github.com/inventree/InvenTree/pull/6985
    - Allow Part list endpoint to be sorted by pricing_min and pricing_max values
    - Allow BomItem list endpoint to be sorted by pricing_min and pricing_max values
    - Allow InternalPrice and SalePrice endpoints to be sorted by quantity
    - Adds total pricing values to BomItem serializer

v186 -> 2024-03-26 : https://github.com/inventree/InvenTree/pull/6855
    - Adds license information to the API

v185 -> 2024-03-24 : https://github.com/inventree/InvenTree/pull/6836
    - Remove /plugin/activate endpoint
    - Update docstrings and typing for various API endpoints (no functional changes)

v184 -> 2024-03-17 : https://github.com/inventree/InvenTree/pull/10464
    - Add additional fields for tests (start/end datetime, test station)

v183 -> 2024-03-14 : https://github.com/inventree/InvenTree/pull/5972
    - Adds "category_default_location" annotated field to part serializer
    - Adds "part_detail.category_default_location" annotated field to stock item serializer
    - Adds "part_detail.category_default_location" annotated field to purchase order line serializer
    - Adds "parent_default_location" annotated field to category serializer

v182 -> 2024-03-13 : https://github.com/inventree/InvenTree/pull/6714
    - Expose ReportSnippet model to the /report/snippet/ API endpoint
    - Expose ReportAsset model to the /report/asset/ API endpoint

v181 -> 2024-02-21 : https://github.com/inventree/InvenTree/pull/6541
    - Adds "width" and "height" fields to the LabelTemplate API endpoint
    - Adds "page_size" and "landscape" fields to the ReportTemplate API endpoint

v180 -> 2024-3-02 : https://github.com/inventree/InvenTree/pull/6463
    - Tweaks to API documentation to allow automatic documentation generation

v179 -> 2024-03-01 : https://github.com/inventree/InvenTree/pull/6605
    - Adds "subcategories" count to PartCategory serializer
    - Adds "sublocations" count to StockLocation serializer
    - Adds "image" field to PartBrief serializer
    - Adds "image" field to CompanyBrief serializer

v178 -> 2024-02-29 : https://github.com/inventree/InvenTree/pull/6604
    - Adds "external_stock" field to the Part API endpoint
    - Adds "external_stock" field to the BomItem API endpoint
    - Adds "external_stock" field to the BuildLine API endpoint
    - Stock quantities represented in the BuildLine API endpoint are now filtered by Build.source_location

v177 -> 2024-02-27 : https://github.com/inventree/InvenTree/pull/6581
    - Adds "subcategories" count to PartCategoryTree serializer
    - Adds "sublocations" count to StockLocationTree serializer

v176 -> 2024-02-26 : https://github.com/inventree/InvenTree/pull/6535
    - Adds the field "plugins_install_disabled" to the Server info API endpoint

v175 -> 2024-02-21 : https://github.com/inventree/InvenTree/pull/6538
    - Adds "parts" count to PartParameterTemplate serializer

v174 -> 2024-02-21 : https://github.com/inventree/InvenTree/pull/6536
    - Expose PartCategory filters to the API documentation
    - Expose StockLocation filters to the API documentation

v173 -> 2024-02-20 : https://github.com/inventree/InvenTree/pull/6483
    - Adds "merge_items" to the PurchaseOrderLine create API endpoint
    - Adds "auto_pricing" to the PurchaseOrderLine create/update API endpoint

v172 -> 2024-02-20 : https://github.com/inventree/InvenTree/pull/6526
    - Adds "enabled" field to the PartTestTemplate API endpoint
    - Adds "enabled" filter to the PartTestTemplate list
    - Adds "enabled" filter to the StockItemTestResult list

v171 -> 2024-02-19 : https://github.com/inventree/InvenTree/pull/6516
    - Adds "key" as a filterable parameter to PartTestTemplate list endpoint

v170 -> 2024-02-19 : https://github.com/inventree/InvenTree/pull/6514
    - Adds "has_results" filter to the PartTestTemplate list endpoint

v169 -> 2024-02-14 : https://github.com/inventree/InvenTree/pull/6430
    - Adds 'key' field to PartTestTemplate API endpoint
    - Adds annotated 'results' field to PartTestTemplate API endpoint
    - Adds 'template' field to StockItemTestResult API endpoint

v168 -> 2024-02-14 : https://github.com/inventree/InvenTree/pull/4824
    - Adds machine CRUD API endpoints
    - Adds machine settings API endpoints
    - Adds machine restart API endpoint
    - Adds machine types/drivers list API endpoints
    - Adds machine registry status API endpoint
    - Adds 'required' field to the global Settings API
    - Discover sub-sub classes of the StatusCode API

v167 -> 2024-02-07: https://github.com/inventree/InvenTree/pull/6440
    - Fixes for OpenAPI schema generation

v166 -> 2024-02-04 : https://github.com/inventree/InvenTree/pull/6400
    - Adds package_name to plugin API
    - Adds mechanism for uninstalling plugins via the API

v165 -> 2024-01-28 : https://github.com/inventree/InvenTree/pull/6040
    - Adds supplier_part.name, part.creation_user, part.required_for_sales_order

v164 -> 2024-01-24 : https://github.com/inventree/InvenTree/pull/6343
    - Adds "building" quantity to BuildLine API serializer

v163 -> 2024-01-22 : https://github.com/inventree/InvenTree/pull/6314
    - Extends API endpoint to expose auth configuration information for signin pages

v162 -> 2024-01-14 : https://github.com/inventree/InvenTree/pull/6230
    - Adds API endpoints to provide information on background tasks

v161 -> 2024-01-13 : https://github.com/inventree/InvenTree/pull/6222
    - Adds API endpoint for system error information

v160 -> 2023-12-11 : https://github.com/inventree/InvenTree/pull/6072
    - Adds API endpoint for allocating stock items against a sales order via barcode scan

v159 -> 2023-12-08 : https://github.com/inventree/InvenTree/pull/6056
    - Adds API endpoint for reloading plugin registry

v158 -> 2023-11-21 : https://github.com/inventree/InvenTree/pull/5953
    - Adds API endpoint for listing all settings of a particular plugin
    - Adds API endpoint for registry status (errors)

v157 -> 2023-12-02 : https://github.com/inventree/InvenTree/pull/6021
    - Add write-only "existing_image" field to Part API serializer

v156 -> 2023-11-26 : https://github.com/inventree/InvenTree/pull/5982
    - Add POST endpoint for report and label creation

v155 -> 2023-11-24 : https://github.com/inventree/InvenTree/pull/5979
    - Add "creation_date" field to Part instance serializer

v154 -> 2023-11-21 : https://github.com/inventree/InvenTree/pull/5944
    - Adds "responsible" field to the ProjectCode table

v153 -> 2023-11-21 : https://github.com/inventree/InvenTree/pull/5956
    - Adds override_min and override_max fields to part pricing API

v152 -> 2023-11-20 : https://github.com/inventree/InvenTree/pull/5949
    - Adds barcode support for ManufacturerPart model
    - Adds API endpoint for adding parts to purchase order using barcode scan

v151 -> 2023-11-13 : https://github.com/inventree/InvenTree/pull/5906
    - Allow user list API to be filtered by user active status
    - Allow owner list API to be filtered by user active status

v150 -> 2023-11-07: https://github.com/inventree/InvenTree/pull/5875
    - Extended user API endpoints to enable ordering
    - Extended user API endpoints to enable user role changes
    - Added endpoint to create a new user

v149 -> 2023-11-07 : https://github.com/inventree/InvenTree/pull/5876
    - Add 'building' quantity to BomItem serializer
    - Add extra ordering options for the BomItem list API

v148 -> 2023-11-06 : https://github.com/inventree/InvenTree/pull/5872
    - Allow "quantity" to be specified when installing an item into another item

v147 -> 2023-11-04: https://github.com/inventree/InvenTree/pull/5860
    - Adds "completed_lines" field to SalesOrder API endpoint
    - Adds "completed_lines" field to PurchaseOrder API endpoint

v146 -> 2023-11-02: https://github.com/inventree/InvenTree/pull/5822
    - Extended SSO Provider endpoint to contain if a provider is configured
    - Adds API endpoints for Email Address model

v145 -> 2023-10-30: https://github.com/inventree/InvenTree/pull/5786
    - Allow printing labels via POST including printing options in the body

v144 -> 2023-10-23: https://github.com/inventree/InvenTree/pull/5811
    - Adds version information API endpoint

v143 -> 2023-10-29: https://github.com/inventree/InvenTree/pull/5810
    - Extends the status endpoint to include information about system status and health

v142 -> 2023-10-20: https://github.com/inventree/InvenTree/pull/5759
    - Adds generic API endpoints for looking up status models

v141 -> 2023-10-23 : https://github.com/inventree/InvenTree/pull/5774
    - Changed 'part.responsible' from User to Owner

v140 -> 2023-10-20 : https://github.com/inventree/InvenTree/pull/5664
    - Expand API token functionality
    - Multiple API tokens can be generated per user

v139 -> 2023-10-11 : https://github.com/inventree/InvenTree/pull/5509
    - Add new BarcodePOReceive endpoint to receive line items by scanning supplier barcodes

v138 -> 2023-10-11 : https://github.com/inventree/InvenTree/pull/5679
    - Settings keys are no longer case sensitive
    - Include settings units in API serializer

v137 -> 2023-10-04 : https://github.com/inventree/InvenTree/pull/5588
    - Adds StockLocationType API endpoints
    - Adds custom_icon, location_type to StockLocation endpoint

v136 -> 2023-09-23 : https://github.com/inventree/InvenTree/pull/5595
    - Adds structural to StockLocation and PartCategory tree endpoints

v135 -> 2023-09-19 : https://github.com/inventree/InvenTree/pull/5569
    - Adds location path detail to StockLocation and StockItem API endpoints
    - Adds category path detail to PartCategory and Part API endpoints

v134 -> 2023-09-11 : https://github.com/inventree/InvenTree/pull/5525
    - Allow "Attachment" list endpoints to be searched by attachment, link and comment fields

v133 -> 2023-09-08 : https://github.com/inventree/InvenTree/pull/5518
    - Add extra optional fields which can be used for StockAdjustment endpoints

v132 -> 2023-09-07 : https://github.com/inventree/InvenTree/pull/5515
    - Add 'issued_by' filter to BuildOrder API list endpoint

v131 -> 2023-08-09 : https://github.com/inventree/InvenTree/pull/5415
    - Annotate 'available_variant_stock' to the SalesOrderLine serializer

v130 -> 2023-07-14 : https://github.com/inventree/InvenTree/pull/5251
    - Refactor label printing interface

v129 -> 2023-07-06 : https://github.com/inventree/InvenTree/pull/5189
    - Changes 'serial_lte' and 'serial_gte' stock filters to point to 'serial_int' field

v128 -> 2023-07-06 : https://github.com/inventree/InvenTree/pull/5186
    - Adds 'available' filter for BuildLine API endpoint

v127 -> 2023-06-24 : https://github.com/inventree/InvenTree/pull/5094
    - Enhancements for the PartParameter API endpoints

v126 -> 2023-06-19 : https://github.com/inventree/InvenTree/pull/5075
    - Adds API endpoint for setting the "category" for multiple parts simultaneously

v125 -> 2023-06-17 : https://github.com/inventree/InvenTree/pull/5064
    - Adds API endpoint for setting the "status" field for multiple stock items simultaneously

v124 -> 2023-06-17 : https://github.com/inventree/InvenTree/pull/5057
    - Add "created_before" and "created_after" filters to the Part API

v123 -> 2023-06-15 : https://github.com/inventree/InvenTree/pull/5019
    - Add Metadata to: Plugin Config

v122 -> 2023-06-14 : https://github.com/inventree/InvenTree/pull/5034
    - Adds new BuildLineLabel label type

v121 -> 2023-06-14 : https://github.com/inventree/InvenTree/pull/4808
    - Adds "ProjectCode" link to Build model

v120 -> 2023-06-07 : https://github.com/inventree/InvenTree/pull/4855
    - Major overhaul of the build order API
    - Adds new BuildLine model

v119 -> 2023-06-01 : https://github.com/inventree/InvenTree/pull/4898
    - Add Metadata to:  Part test templates, Part parameters, Part category parameter templates, BOM item substitute, Related Parts, Stock item test result

v118 -> 2023-06-01 : https://github.com/inventree/InvenTree/pull/4935
    - Adds extra fields for the PartParameterTemplate model

v117 -> 2023-05-22 : https://github.com/inventree/InvenTree/pull/4854
    - Part.units model now supports physical units (e.g. "kg", "m", "mm", etc)
    - Replaces SupplierPart "pack_size" field with "pack_quantity"
    - New field supports physical units, and allows for conversion between compatible units

v116 -> 2023-05-18 : https://github.com/inventree/InvenTree/pull/4823
    - Updates to part parameter implementation, to use physical units

v115 -> 2023-05-18 : https://github.com/inventree/InvenTree/pull/4846
    - Adds ability to partially scrap a build output

v114 -> 2023-05-16 : https://github.com/inventree/InvenTree/pull/4825
    - Adds "delivery_date" to shipments

v113 -> 2023-05-13 : https://github.com/inventree/InvenTree/pull/4800
    - Adds API endpoints for scrapping a build output

v112 -> 2023-05-13: https://github.com/inventree/InvenTree/pull/4741
    - Adds flag use_pack_size to the stock addition API, which allows adding packs

v111 -> 2023-05-02 : https://github.com/inventree/InvenTree/pull/4367
    - Adds tags to the Part serializer
    - Adds tags to the SupplierPart serializer
    - Adds tags to the ManufacturerPart serializer
    - Adds tags to the StockItem serializer
    - Adds tags to the StockLocation serializer

v110 -> 2023-04-26 : https://github.com/inventree/InvenTree/pull/4698
    - Adds 'order_currency' field for PurchaseOrder / SalesOrder endpoints

v109 -> 2023-04-19 : https://github.com/inventree/InvenTree/pull/4636
    - Adds API endpoints for the "ProjectCode" model

v108 -> 2023-04-17 : https://github.com/inventree/InvenTree/pull/4615
    - Adds functionality to upload images for rendering in markdown notes

v107 -> 2023-04-04 : https://github.com/inventree/InvenTree/pull/4575
    - Adds barcode support for PurchaseOrder model
    - Adds barcode support for ReturnOrder model
    - Adds barcode support for SalesOrder model
    - Adds barcode support for BuildOrder model

v106 -> 2023-04-03 : https://github.com/inventree/InvenTree/pull/4566
    - Adds 'search_regex' parameter to all searchable API endpoints

v105 -> 2023-03-31 : https://github.com/inventree/InvenTree/pull/4543
    - Adds API endpoints for status label information on various models

v104 -> 2023-03-23 : https://github.com/inventree/InvenTree/pull/4488
    - Adds various endpoints for new "ReturnOrder" models
    - Adds various endpoints for new "ReturnOrderReport" templates
    - Exposes API endpoints for "Contact" model

v103 -> 2023-03-17 : https://github.com/inventree/InvenTree/pull/4410
    - Add metadata to several more models

v102 -> 2023-03-18 : https://github.com/inventree/InvenTree/pull/4505
- Adds global search API endpoint for consolidated search results

v101 -> 2023-03-07 : https://github.com/inventree/InvenTree/pull/4462
    - Adds 'total_in_stock' to Part serializer, and supports API ordering

v100 -> 2023-03-04 : https://github.com/inventree/InvenTree/pull/4452
     - Adds bulk delete of PurchaseOrderLineItems to API

v99 -> 2023-03-03 : https://github.com/inventree/InvenTree/pull/4445
    - Adds sort by "responsible" to PurchaseOrderAPI

v98 -> 2023-02-24 : https://github.com/inventree/InvenTree/pull/4408
    - Adds "responsible" filter to Build API

v97 -> 2023-02-20 : https://github.com/inventree/InvenTree/pull/4377
    - Adds "external" attribute to StockLocation model

v96 -> 2023-02-16 : https://github.com/inventree/InvenTree/pull/4345
    - Adds stocktake report generation functionality

v95 -> 2023-02-16 : https://github.com/inventree/InvenTree/pull/4346
    - Adds "CompanyAttachment" model (and associated API endpoints)

v94 -> 2023-02-10 : https://github.com/inventree/InvenTree/pull/4327
    - Adds API endpoints for the "Group" auth model

v93 -> 2023-02-03 : https://github.com/inventree/InvenTree/pull/4300
    - Adds extra information to the currency exchange endpoint
    - Adds API endpoint for manually updating exchange rates

v92 -> 2023-02-02 : https://github.com/inventree/InvenTree/pull/4293
    - Adds API endpoint for currency exchange information

v91 -> 2023-01-31 : https://github.com/inventree/InvenTree/pull/4281
    - Improves the API endpoint for creating new Part instances

v90 -> 2023-01-25 : https://github.com/inventree/InvenTree/pull/4186/files
    - Adds a dedicated endpoint to activate a plugin

v89 -> 2023-01-25 : https://github.com/inventree/InvenTree/pull/4214
    - Adds updated field to SupplierPart API
    - Adds API date ordering for supplier part list

v88 -> 2023-01-17: https://github.com/inventree/InvenTree/pull/4225
    - Adds 'priority' field to Build model and api endpoints

v87 -> 2023-01-04 : https://github.com/inventree/InvenTree/pull/4067
    - Add API date filter for stock table on Expiry date

v86 -> 2022-12-22 : https://github.com/inventree/InvenTree/pull/4069
    - Adds API endpoints for part stocktake

v85 -> 2022-12-21 : https://github.com/inventree/InvenTree/pull/3858
    - Add endpoints serving ICS calendars for purchase and sales orders through API

v84 -> 2022-12-21: https://github.com/inventree/InvenTree/pull/4083
    - Add support for listing PO, BO, SO by their reference

v83 -> 2022-11-19 : https://github.com/inventree/InvenTree/pull/3949
    - Add support for structural Stock locations

v82 -> 2022-11-16 : https://github.com/inventree/InvenTree/pull/3931
    - Add support for structural Part categories

v81 -> 2022-11-08 : https://github.com/inventree/InvenTree/pull/3710
    - Adds cached pricing information to Part API
    - Adds cached pricing information to BomItem API
    - Allows Part and BomItem list endpoints to be filtered by 'has_pricing'
    - Remove calculated 'price_string' values from API endpoints
    - Allows PurchaseOrderLineItem API endpoint to be filtered by 'has_pricing'
    - Allows SalesOrderLineItem API endpoint to be filtered by 'has_pricing'
    - Allows SalesOrderLineItem API endpoint to be filtered by 'order_status'
    - Adds more information to SupplierPriceBreak serializer

v80 -> 2022-11-07 : https://github.com/inventree/InvenTree/pull/3906
    - Adds 'barcode_hash' to Part API serializer
    - Adds 'barcode_hash' to StockLocation API serializer
    - Adds 'barcode_hash' to SupplierPart API serializer

v79 -> 2022-11-03 : https://github.com/inventree/InvenTree/pull/3895
    - Add metadata to Company

v78 -> 2022-10-25 : https://github.com/inventree/InvenTree/pull/3854
    - Make PartCategory to be filtered by name and description

v77 -> 2022-10-12 : https://github.com/inventree/InvenTree/pull/3772
    - Adds model permission checks for barcode assignment actions

v76 -> 2022-09-10 : https://github.com/inventree/InvenTree/pull/3640
    - Refactor of barcode data on the API
    - StockItem.uid renamed to StockItem.barcode_hash

v75 -> 2022-09-05 : https://github.com/inventree/InvenTree/pull/3644
    - Adds "pack_size" attribute to SupplierPart API serializer

v74 -> 2022-08-28 : https://github.com/inventree/InvenTree/pull/3615
    - Add confirmation field for completing PurchaseOrder if the order has incomplete lines
    - Add confirmation field for completing SalesOrder if the order has incomplete lines

v73 -> 2022-08-24 : https://github.com/inventree/InvenTree/pull/3605
    - Add 'description' field to PartParameterTemplate model

v72 -> 2022-08-18 : https://github.com/inventree/InvenTree/pull/3567
    - Allow PurchaseOrder to be duplicated via the API

v71 -> 2022-08-18 : https://github.com/inventree/InvenTree/pull/3564
    - Updates to the "part scheduling" API endpoint

v70 -> 2022-08-02 : https://github.com/inventree/InvenTree/pull/3451
    - Adds a 'depth' parameter to the PartCategory list API
    - Adds a 'depth' parameter to the StockLocation list API

v69 -> 2022-08-01 : https://github.com/inventree/InvenTree/pull/3443
    - Updates the PartCategory list API:
        - Improve query efficiency: O(n) becomes O(1)
        - Rename 'parts' field to 'part_count'
    - Updates the StockLocation list API:
        - Improve query efficiency: O(n) becomes O(1)

v68 -> 2022-07-27 : https://github.com/inventree/InvenTree/pull/3417
    - Allows SupplierPart list to be filtered by SKU value
    - Allows SupplierPart list to be filtered by MPN value

v67 -> 2022-07-25 : https://github.com/inventree/InvenTree/pull/3395
    - Adds a 'requirements' endpoint for Part instance
    - Provides information on outstanding order requirements for a given part

v66 -> 2022-07-24 : https://github.com/inventree/InvenTree/pull/3393
    - Part images can now be downloaded from a remote URL via the API
    - Company images can now be downloaded from a remote URL via the API

v65 -> 2022-07-15 : https://github.com/inventree/InvenTree/pull/3335
    - Annotates 'in_stock' quantity to the SupplierPart API

v64 -> 2022-07-08 : https://github.com/inventree/InvenTree/pull/3310
    - Annotate 'on_order' quantity to BOM list API
    - Allow BOM List API endpoint to be filtered by "on_order" parameter

v63 -> 2022-07-06 : https://github.com/inventree/InvenTree/pull/3301
    - Allow BOM List API endpoint to be filtered by "available_stock" parameter

v62 -> 2022-07-05 : https://github.com/inventree/InvenTree/pull/3296
    - Allows search on BOM List API endpoint
    - Allows ordering on BOM List API endpoint

v61 -> 2022-06-12 : https://github.com/inventree/InvenTree/pull/3183
    - Migrate the "Convert Stock Item" form class to use the API
    - There is now an API endpoint for converting a stock item to a valid variant

v60 -> 2022-06-08 : https://github.com/inventree/InvenTree/pull/3148
    - Add availability data fields to the SupplierPart model

v59 -> 2022-06-07 : https://github.com/inventree/InvenTree/pull/3154
    - Adds further improvements to BulkDelete mixin class
    - Fixes multiple bugs in custom OPTIONS metadata implementation
    - Adds 'bulk delete' for Notifications

v58 -> 2022-06-06 : https://github.com/inventree/InvenTree/pull/3146
    - Adds a BulkDelete API mixin class for fast, safe deletion of multiple objects with a single API request

v57 -> 2022-06-05 : https://github.com/inventree/InvenTree/pull/3130
    - Transfer PartCategoryTemplateParameter actions to the API

v56 -> 2022-06-02 : https://github.com/inventree/InvenTree/pull/3123
    - Expose the PartParameterTemplate model to use the API

v55 -> 2022-06-02 : https://github.com/inventree/InvenTree/pull/3120
    - Converts the 'StockItemReturn' functionality to make use of the API

v54 -> 2022-06-02 : https://github.com/inventree/InvenTree/pull/3117
    - Adds 'available_stock' annotation on the SalesOrderLineItem API
    - Adds (well, fixes) 'overdue' annotation on the SalesOrderLineItem API

v53 -> 2022-06-01 : https://github.com/inventree/InvenTree/pull/3110
    - Adds extra search fields to the BuildOrder list API endpoint

v52 -> 2022-05-31 : https://github.com/inventree/InvenTree/pull/3103
    - Allow part list API to be searched by supplier SKU

v51 -> 2022-05-24 : https://github.com/inventree/InvenTree/pull/3058
    - Adds new fields to the SalesOrderShipment model

v50 -> 2022-05-18 : https://github.com/inventree/InvenTree/pull/2912
    - Implement Attachments for manufacturer parts

v49 -> 2022-05-09 : https://github.com/inventree/InvenTree/pull/2957
    - Allows filtering of plugin list by 'active' status
    - Allows filtering of plugin list by 'mixin' support
    - Adds endpoint to "identify" or "locate" stock items and locations (using plugins)

v48 -> 2022-05-12 : https://github.com/inventree/InvenTree/pull/2977
    - Adds "export to file" functionality for PurchaseOrder API endpoint
    - Adds "export to file" functionality for SalesOrder API endpoint
    - Adds "export to file" functionality for BuildOrder API endpoint

v47 -> 2022-05-10 : https://github.com/inventree/InvenTree/pull/2964
    - Fixes barcode API error response when scanning a StockItem which does not exist
    - Fixes barcode API error response when scanning a StockLocation which does not exist

v46 -> 2022-05-09
    - Fixes read permissions on settings API
    - Allows non-staff users to read global settings via the API

v45 -> 2022-05-08 : https://github.com/inventree/InvenTree/pull/2944
    - Settings are now accessed via the API using their unique key, not their PK
    - This allows the settings to be accessed without prior knowledge of the PK

v44 -> 2022-05-04 : https://github.com/inventree/InvenTree/pull/2931
    - Converting more server-side rendered forms to the API
    - Exposes more core functionality to API endpoints

v43 -> 2022-04-26 : https://github.com/inventree/InvenTree/pull/2875
    - Adds API detail endpoint for PartSalePrice model
    - Adds API detail endpoint for PartInternalPrice model

v42 -> 2022-04-26 : https://github.com/inventree/InvenTree/pull/2833
    - Adds variant stock information to the Part and BomItem serializers

v41 -> 2022-04-26
    - Fixes 'variant_of' filter for Part list endpoint

v40 -> 2022-04-19
    - Adds ability to filter StockItem list by "tracked" parameter
        - This checks the serial number or batch code fields

v39 -> 2022-04-18
    - Adds ability to filter StockItem list by "has_batch" parameter

v38 -> 2022-04-14 : https://github.com/inventree/InvenTree/pull/2828
    - Adds the ability to include stock test results for "installed items"

v37 -> 2022-04-07 : https://github.com/inventree/InvenTree/pull/2806
    - Adds extra stock availability information to the BomItem serializer

v36 -> 2022-04-03
    - Adds ability to filter part list endpoint by unallocated_stock argument

v35 -> 2022-04-01 : https://github.com/inventree/InvenTree/pull/2797
    - Adds stock allocation information to the Part API
    - Adds calculated field for "unallocated_quantity"

v34 -> 2022-03-25
    - Change permissions for "plugin list" API endpoint (now allows any authenticated user)

v33 -> 2022-03-24
    - Adds "plugins_enabled" information to root API endpoint

v32 -> 2022-03-19
    - Adds "parameters" detail to Part API endpoint (use &parameters=true)
    - Adds ability to filter PartParameterTemplate API by Part instance
    - Adds ability to filter PartParameterTemplate API by PartCategory instance

v31 -> 2022-03-14
    - Adds "updated" field to SupplierPriceBreakList and SupplierPriceBreakDetail API endpoints

v30 -> 2022-03-09
    - Adds "exclude_location" field to BuildAutoAllocation API endpoint
    - Allows BuildItem API endpoint to be filtered by BomItem relation

v29 -> 2022-03-08
    - Adds "scheduling" endpoint for predicted stock scheduling information

v28 -> 2022-03-04
    - Adds an API endpoint for auto allocation of stock items against a build order
    - Ref: https://github.com/inventree/InvenTree/pull/2713

v27 -> 2022-02-28
    - Adds target_date field to individual line items for purchase orders and sales orders

v26 -> 2022-02-17
    - Adds API endpoint for uploading a BOM file and extracting data

v25 -> 2022-02-17
    - Adds ability to filter "part" list endpoint by "in_bom_for" argument

v24 -> 2022-02-10
    - Adds API endpoint for deleting (cancelling) build order outputs

v23 -> 2022-02-02
    - Adds API endpoints for managing plugin classes
    - Adds API endpoints for managing plugin settings

v22 -> 2021-12-20
    - Adds API endpoint to "merge" multiple stock items

v21 -> 2021-12-04
    - Adds support for multiple "Shipments" against a SalesOrder
    - Refactors process for stock allocation against a SalesOrder

v20 -> 2021-12-03
    - Adds ability to filter POLineItem endpoint by "base_part"
    - Adds optional "order_detail" to POLineItem list endpoint

v19 -> 2021-12-02
    - Adds the ability to filter the StockItem API by "part_tree"
    - Returns only stock items which match a particular part.tree_id field

v18 -> 2021-11-15
    - Adds the ability to filter BomItem API by "uses" field
    - This returns a list of all BomItems which "use" the specified part
    - Includes inherited BomItem objects

v17 -> 2021-11-09
    - Adds API endpoints for GLOBAL and USER settings objects
    - Ref: https://github.com/inventree/InvenTree/pull/2275

v16 -> 2021-10-17
    - Adds API endpoint for completing build order outputs

v15 -> 2021-10-06
    - Adds detail endpoint for SalesOrderAllocation model
    - Allows use of the API forms interface for adjusting SalesOrderAllocation objects

v14 -> 2021-10-05
    - Stock adjustment actions API is improved, using native DRF serializer support
    - However adjustment actions now only support 'pk' as a lookup field

v13 -> 2021-10-05
    - Adds API endpoint to allocate stock items against a BuildOrder
    - Updates StockItem API with improved filtering against BomItem data

v12 -> 2021-09-07
    - Adds API endpoint to receive stock items against a PurchaseOrder

v11 -> 2021-08-26
    - Adds "units" field to PartBriefSerializer
    - This allows units to be introspected from the "part_detail" field in the StockItem serializer

v10 -> 2021-08-23
    - Adds "purchase_price_currency" to StockItem serializer
    - Adds "purchase_price_string" to StockItem serializer
    - Purchase price is now writable for StockItem serializer

v9  -> 2021-08-09
    - Adds "price_string" to part pricing serializers

v8  -> 2021-07-19
    - Refactors the API interface for SupplierPart and ManufacturerPart models
    - ManufacturerPart objects can no longer be created via the SupplierPart API endpoint

v7  -> 2021-07-03
    - Introduced the concept of "API forms" in https://github.com/inventree/InvenTree/pull/1716
    - API OPTIONS endpoints provide comprehensive field metadata
    - Multiple new API endpoints added for database models

v6  -> 2021-06-23
    - Part and Company images can now be directly uploaded via the REST API

v5  -> 2021-06-21
    - Adds API interface for manufacturer part parameters

v4  -> 2021-06-01
    - BOM items can now accept "variant stock" to be assigned against them
    - Many slight API tweaks were needed to get this to work properly!

v3  -> 2021-05-22:
    - The updated StockItem "history tracking" now uses a different interface

"""
