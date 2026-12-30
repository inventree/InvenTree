# Changelog

All major notable changes to this project will be documented in this file (starting with 1.0.0).

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## UNRELEASED - xxxx-xx-xx

### Breaking Changes

- [#13294](https://github.com/inventree/InvenTree/pull/13294) removes the "purchase_price" and "purchase_price_currency" fields from the StockItem API, along with the "has_purchase_price" filter and "purchase_price" ordering option. API clients which read these fields must be updated; values provided for these fields when creating or updating a stock item are now silently ignored. Stock item costs are now managed via cost entries (`/api/pricing/stock-cost-entry/`), and the unit cost of a stock item is available via the optional "pricing_detail" field.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) a cost can no longer be specified when creating a new stock item (via the API or the "Add Stock Item" form). Add a cost entry to the new stock item instead.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) stock item CSV import and export no longer include the purchase price. Stock item costs are imported separately, as cost entries (see below), once the stock items have been created.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) data exported (e.g. `invoke export-records`) from an earlier version includes the removed "purchase_price" field: importing it into this version fails, or silently discards the purchase prices if `--ignore-nonexistent` is used. To migrate such a backup, import it into the version it was exported from, then upgrade (the database migration converts existing purchase prices into "legacy" cost entries).
- [#13294](https://github.com/inventree/InvenTree/pull/13294) removes the "purchase_price" field from the StockItem model. Existing values are migrated to "legacy" cost entries - except for a purchase price of zero, which is not migrated (a zero cost is never recorded, so these stock items have no recorded cost). Any plugin or report template which still references `purchase_price` (or `purchase_price_currency`) on a stock item will raise an error (`StockItemPurchasePriceRemovedError`), and must be updated to use the stock item cost data (`item.cost` / `item.cost_entries`).
- [#13294](https://github.com/inventree/InvenTree/pull/13294) removes the "Convert Currency" purchase order setting (`PURCHASEORDER_CONVERT_CURRENCY`). Costs recorded when receiving stock always store both the original (line item) value and the value converted to the default currency.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) the per-line "purchase_price" / "purchase_price_currency" fields of the stock item disassembly API are renamed to "unit_cost" / "unit_cost_currency". Explicit unit costs are now recorded as "material" cost entries (in the default currency, unless specified), rather than as the purchase price of the component items.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) changes how costs are allocated when disassembling a stock item. Components without an explicit unit cost share the remaining cost of the disassembled item (less explicit unit costs, and the cost of any installed items, which keep their own costs), weighted by part pricing - but only if pricing data is available for every such component. Otherwise no cost is recorded for them (previously, the cost was split evenly per unit). The disassembly form explains which case applies.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) receiving a purchase order line item with **no price, or a price of zero**, does not record any cost against the received stock items - they have no unit cost (rather than a zero cost). Such items are excluded from the stock-based purchase cost of the part, and are valued using part pricing (in stocktake and the "Stock Value" column). If the items were genuinely free, add a zero-value cost entry to them manually.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) changes the "Stock Value" column of the stock item table. The value is now calculated from the unit cost of the stock item (in the default currency, shown as a range for estimated costs), rather than from the purchase price (in the purchase currency). Part pricing is used for stock items with no cost entries, or with an **incomplete** unit cost (one or more costs could not be converted to the default currency - the unit cost and stock value are then marked as "Incomplete"). Stocktake values stock items in the same way.

### Added

- [#13294](https://github.com/inventree/InvenTree/pull/13294) adds stock item cost tracking. Each stock item can carry any number of per-unit cost entries (purchase, landed, fees, material, manufacturing, adjustment, other), with an optional min/max range (for estimated costs), which are summed into a cached unit cost for the stock item. Costs are recorded automatically when receiving purchase orders, and carried across when stock is split, serialized, duplicated, consumed, shipped, merged or disassembled. Existing stock item purchase prices are migrated to "legacy" cost entries. An "Item Costs" panel and a "Unit Cost" overview are shown on the stock item page for users with the "pricing" role.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) adds the "has_unit_cost" and "incomplete_cost" filters, and the "unit_cost" ordering option, to the StockItem API (available to users with the "pricing" view role).
- [#13294](https://github.com/inventree/InvenTree/pull/13294) adds import and export of stock item cost entries. Costs can be imported from a file via the "Item Costs" panel of a stock item (against that stock item), or via the Admin Center (for any stock items). Imported costs are recorded as "manual" entries, attributed to the importing user. Importing requires the "pricing" add permission (or "pricing" change, to update existing entries) and the "stock" change permission.

### Changed

- [#13294](https://github.com/inventree/InvenTree/pull/13294) when stock item pricing is enabled, the purchase cost of a part is now calculated from the "purchase" cost entries of its stock items. The "Stock Item Pricing Age" setting now applies to the date the cost was recorded, rather than the date the stock item was last updated.
- [#13294](https://github.com/inventree/InvenTree/pull/13294) stocktake now values stock items using their recorded unit cost.

### Removed

## 1.8.0 - 2026-12-29

### Breaking Changes

- [#13718](https://github.com/inventree/InvenTree/pull/13718) Calls made by plugins to external APIs (using the `APICallMixin`) are now rate limited by default: each plugin can make at most 120 calls per minute, and 1000 calls per day. Calls over the limit raise `ApiThrottledError`, without sending a request. Plugins which need to make more calls require an administrator to raise (or clear) the new *API Call Rate Limit* global setting.
- [#13640](https://github.com/inventree/InvenTree/pull/13640) The `APICallMixin` plugin class refuses calls to private, loopback and link-local network addresses (raising `ApiBlockedError`, a subclass of `requests.ConnectionError`). Plugins which call an API on the local network must set `API_ALLOW_PRIVATE_NETWORK = True`, or pass `allow_private=True` to `api_call`. Values passed via `url_args` are now URL-encoded (commas and `%` are kept as-is).
- [#13594](https://github.com/inventree/InvenTree/pull/13594) Removes the `NavigationMixin` plugin class (and the `navigation` mixin type), which has had no effect since the legacy user interface was removed. Plugins which import `NavigationMixin` will fail to load - remove the mixin (and the `NAVIGATION`, `NAVIGATION_TAB_NAME` and `NAVIGATION_TAB_ICON` attributes) from the plugin class. To add custom navigation items to the user interface, use the `get_ui_navigation_items` method of the `UserInterfaceMixin` instead.
- [#13271](https://github.com/inventree/InvenTree/pull/13271) makes a number of API fields read-only, as they are managed by dedicated endpoints and must not be edited directly: `consumed` (BuildLine), `received_date` (ReturnOrderLineItem), `barcode_hash` (ManufacturerPart, SalesOrderShipment), `issue_date` (SalesOrder, ReturnOrder, TransferOrder) and `complete_date` (ReturnOrder, TransferOrder). Values provided for these fields are now ignored.
- [#13485](https://github.com/inventree/InvenTree/pull/13485) The `model_type` and `model_id` fields of attachments, notes and parameters (and the `template` field of notes) are now read-only after creation, so these objects can no longer be moved to a different linked item via the API. Values provided for these fields on update are now ignored.
- [#13293](https://github.com/inventree/InvenTree/pull/13293) moves various (internal) model base classes, if your plugin uses InvenTree base classes update your imports from InvenTree.models to generic.models before the next major release.
- [#13248](https://github.com/inventree/InvenTree/pull/13248) The internal modules `plugin.registry`, `plugin.helpers`, `plugin.plugin`, `plugin.installer` and `plugin.lease` have been moved, and can no longer be imported from their previous location. Plugins which import from these modules will fail to load. Import the supported names directly from the `plugin` package instead: `InvenTreePlugin`, `registry`, `call_plugin_function`, `PluginMixinEnum`, `MixinImplementationError` and `MixinNotImplementedError` (e.g. replace `from plugin.registry import registry` with `from plugin import registry`). Any other names in these modules are internal, and are not supported for use by plugins.
- [#13416](https://github.com/inventree/InvenTree/pull/13416) The configuration file template no longer sets `allowed_hosts` to `*`. Allowed hosts now default to the host of `INVENTREE_SITE_URL`, and a production server with neither `INVENTREE_SITE_URL` nor `INVENTREE_ALLOWED_HOSTS` set will not start. Existing configuration files are not changed - remove `*` from `allowed_hosts` and set `INVENTREE_SITE_URL` instead. A warning (INVE-W23) is now shown in the admin center if `*` is present.
- [#13435](https://github.com/inventree/InvenTree/pull/13435) API endpoints which use role-based permissions now fail closed: if the required role cannot be determined for an endpoint (e.g. its serializer is not a `ModelSerializer`), access is denied for all users except superusers. Previously, such endpoints skipped the role check entirely. Plugins which expose API views without a model-backed serializer must now declare the required role with the `role_required` attribute (e.g. `role_required = 'part'`), otherwise those views will return `403 Forbidden` for non-superusers.
- [#13562](https://github.com/inventree/InvenTree/pull/13562) The `get_settings_dict` method of the `SettingsMixin` plugin class no longer includes protected settings by default, as the result is commonly passed to the user interface. Plugins which require these values must specify `include_protected=True`. Values are now returned as native types (e.g. `False` rather than `"False"`), and respect any plugin settings overridden by the server configuration.
- [#13631](https://github.com/inventree/InvenTree/pull/13631) All installation methods (docker, package and bare metal) now use a single shared gunicorn configuration file, located at `src/backend/InvenTree/gunicorn.conf.py`. The `contrib/container/gunicorn.conf.py` file has been removed - custom images, Dockerfiles or other distribution methods which copy or reference this file must be updated to use the new location. Local edits to a copy of the old file are no longer applied: use the new `INVENTREE_GUNICORN_WORKERS`, `INVENTREE_GUNICORN_TIMEOUT`, `INVENTREE_GUNICORN_ACCESS_LOG` and `INVENTREE_GUNICORN_ERROR_LOG` environment variables instead (see the "Web Server Options" section of the configuration documentation).
- [#13675](https://github.com/inventree/InvenTree/pull/13675) The package installation now only accepts local connections on port 6000, so the web server can no longer be reached from other machines without going through nginx. This also applies when an existing installation is updated. If a proxy on another machine connects directly to port 6000, run `inventree config:set INVENTREE_WEB_ADDR=0.0.0.0` and restart InvenTree.
- [#13532](https://github.com/inventree/InvenTree/pull/13532) Login via magic link (a link sent by email) is now disabled by default, including for existing installations. To keep using it, set `magic_link: true` under `auth_methods` in the configuration file, or set the environment variable `INVENTREE_AUTH_METHODS='{"magic_link": true}'`.
- [#13169](https://github.com/inventree/InvenTree/pull/13169) Basic (username and password) authentication against the API can now be disabled, using the `basic` key of the `auth_methods` configuration option. It remains enabled for existing installations, but is disabled in the configuration file template used for new installations. While it is disabled, scripts and applications cannot request an API token with a username and password.
- [#13616](https://github.com/inventree/InvenTree/pull/13616) OAuth2 password grants are refused for users who have MFA configured, and for all users while MFA is enforced. While MFA is enforced, existing OAuth2 credentials (including refresh tokens) of users without MFA are also refused, until the user sets up MFA.
- [#13599](https://github.com/inventree/InvenTree/pull/13599) The API endpoints for managing SSO providers and OAuth2 applications now require both staff status and the *admin* role, including for read access.
- [#13410](https://github.com/inventree/InvenTree/pull/13410) API "action" endpoints for stock, build orders, sales orders, return orders and transfer orders (e.g. counting stock, or issuing an order) now require the *change* permission for the matching role. Creating build outputs requires `build.add`, and deleting build outputs requires `build.delete`.
- [#13573](https://github.com/inventree/InvenTree/pull/13573) Nested detail fields in API responses (e.g. `part_detail`) are now omitted at every level if the user does not have permission to view the nested model. API clients must not assume that these fields are always present.
- [#13265](https://github.com/inventree/InvenTree/pull/13265) The `is_building` and `build` fields of the stock item API are now read-only. Use the build order API endpoints to create and complete build outputs.
- [#13212](https://github.com/inventree/InvenTree/pull/13212) The `username` and `email` fields of the `/api/user/me/` endpoint are now read-only.

### Added

- [#13640](https://github.com/inventree/InvenTree/pull/13640) The `APICallMixin` plugin class supports authentication strategies (`API_AUTH`: token, header, query parameter, basic, OAuth2 client credentials, or a custom function), hooks to override authentication and request preparation (`get_api_auth`, `prepare_api_request`, `check_api_response`), specific exceptions for each kind of failure (`raise_for_status=True`), and records the outcome of every call (`record_api_call`). `API_URL_SETTING` and `API_TOKEN_SETTING` are no longer required, so plugins can provide the URL and credentials dynamically.
- [#13621](https://github.com/inventree/InvenTree/pull/13621) Adds preview for attachments; new plugin ui type `file_viewer`
- [#13666](https://github.com/inventree/InvenTree/pull/13666) Adds a `require_serial` option to the Part model. If enabled for a trackable part, new stock items cannot be created, received or built without a serial number. The option is disabled by default, and existing stock items are not affected.
- [#13664](https://github.com/inventree/InvenTree/pull/13664) The builtin *InvenTree Currency Exchange* plugin uses the current frankfurter API (`api.frankfurter.dev/v2`) and adds a *Rate Provider* setting, to select the central bank (or a blend of providers) which publishes the exchange rates. Currencies which are not available from the provider are skipped (and logged) rather than failing the update. The default provider (European Central Bank) matches the previous behaviour.
- [#13562](https://github.com/inventree/InvenTree/pull/13562) Adds a read-only `protected` field to the settings API endpoints. The edit dialog for a protected setting is now empty, rather than displaying the masked value.
- [#13455](https://github.com/inventree/InvenTree/pull/13455) Adds a `get_current_user` method to the `ValidationMixin` plugin class, allowing validation plugins to determine which user initiated the change being validated.
- [#13456](https://github.com/inventree/InvenTree/pull/13456) Adds an `effective_owner` field to the stock item and stock location API (the owner, or the owner inherited from the location), and `owner` and `owned_by_me` filters to the stock item and stock location list endpoints.
- [#13339](https://github.com/inventree/InvenTree/pull/13339) adds support for custom parameters on stock location types.
- [#13266](https://github.com/inventree/InvenTree/pull/13266) Adds a "Manufacturer Barcode" plugin, which provides fallback barcode matching against manufacturer part numbers, and a `BARCODE_PRIORITY` attribute which controls the order in which barcode plugins are queried.
- [#13208](https://github.com/inventree/InvenTree/pull/13208) Shows the consuming build order in the stock item Child Items table, which includes consumed children by default for users without saved filters.
- [#13166](https://github.com/inventree/InvenTree/pull/13166) Adds an "exclude_from_stock" attribute to the StockLocation model, allowing stock items in specified locations to be excluded from stock availability calculations.
- [#13494](https://github.com/inventree/InvenTree/pull/13494) Plugin events now include an `event_id` keyword argument - a unique identifier (UUID) for each triggered event, which is shared by all plugins processing the event and does not change if processing is retried, allowing plugins to avoid processing the same event more than once.
- [#13487](https://github.com/inventree/InvenTree/pull/13487), [#13494](https://github.com/inventree/InvenTree/pull/13494) Plugin events triggered by an authenticated user now include a `user_id` keyword argument identifying that user. This covers user actions (e.g. receiving purchase order items, moving, splitting or counting stock, completing builds and shipments) as well as the generic `created`, `saved` and `deleted` database events. For events generated by a user action, the value is `None` if no user is associated.
- [#13494](https://github.com/inventree/InvenTree/pull/13494) Plugin events now include a `timestamp` keyword argument, recording the time (ISO-8601, UTC) at which the event was triggered, so that plugins can account for any delay before the background worker processes the event.
- [#13420](https://github.com/inventree/InvenTree/pull/13420) Anymail backends from other packages (subclasses of `AnymailBaseBackend`) now get the same handling as the built-in ones, and the `ANYMAIL` settings are read for every backend.
- [#13509](https://github.com/inventree/InvenTree/pull/13509) Adds an optional "build quantity" to build order auto-allocation (`quantity` field of the auto-allocate API endpoint), to allocate untracked stock for a number of additional build outputs rather than the entire build. Leaving it blank fully allocates the build, as before. When a build quantity is specified, the BOM setup quantity is ignored.
- [#13509](https://github.com/inventree/InvenTree/pull/13509) Adds an option to automatically allocate untracked stock when completing build outputs (`auto_allocate_stock` and nested `allocation_options` fields of the build output complete API endpoint). Stock is allocated for the completed quantity, in addition to any existing allocations. Disabled by default. The `allow_over_allocation` option allows the allocated stock to exceed the quantity required for the build order.
- [#13535](https://github.com/inventree/InvenTree/pull/13535) enables plugins to validate receipt of purchase order line items, and optionally prevent receipt with an error message.
- [#13647](https://github.com/inventree/InvenTree/pull/13647) Adds an optional `lead_time_days` field to the SupplierPart model and API, recording the supplier lead time as a whole number of days. The field is displayed on the supplier part detail page, and is available as a sortable column in the supplier part table.
- [#13484](https://github.com/inventree/InvenTree/pull/13484) Adds project codes to stock items, with matching API fields and filters (`project_code`, `has_project_code`). A project code can also be assigned to stock when receiving items against a purchase order.
- [#13346](https://github.com/inventree/InvenTree/pull/13346) Adds the ability to select which fields are searched in each table, and a matching `search_fields` query parameter for API list endpoints.
- [#13438](https://github.com/inventree/InvenTree/pull/13438) Adds a *Regional Locale* setting, which controls the format of numbers, currencies and dates independently of the user interface language. It can be overridden in each user profile, and is supported by the report formatting helpers.
- [#13451](https://github.com/inventree/InvenTree/pull/13451) The audit log now records status transitions as a single change with display labels, and stores a snapshot of relevant fields (such as stock quantity) with each entry, available as the `context` API field.
- [#13520](https://github.com/inventree/InvenTree/pull/13520) The audit log now records when stock is allocated to, edited within, or deallocated from build orders, sales orders and transfer orders.
- [#13538](https://github.com/inventree/InvenTree/pull/13538) Displays available BOM substitutes in the build order line items table, and adds an optional `substitutes` field and a `has_substitutes` filter to the build line API.
- [#13511](https://github.com/inventree/InvenTree/pull/13511) Adds the `ModelFeatureToggleMixin` class, which allows plugin models to declare the role (`FEATURE_ROLE`) or global setting (`FEATURE_SETTING`) which controls whether the associated features are displayed in the user interface. This does not restrict access to the API.
- [#13646](https://github.com/inventree/InvenTree/pull/13646) Adds the `invoke setup` command, which performs the first-time setup of a bare metal installation.
- [#13199](https://github.com/inventree/InvenTree/pull/13199) Adds selection-aware plugin actions to table headers through `UserInterfaceMixin.get_ui_table_actions`.
- [#13711](https://github.com/inventree/InvenTree/pull/13711) Adds the `SupplierDataMixin` plugin class, which allows a plugin to fetch the latest data for a supplier part (available quantity, lead time and price breaks) from the supplier. A supplier part can be updated on request with the *Update from Supplier* action, which runs in the background worker.
- [#13718](https://github.com/inventree/InvenTree/pull/13718) The `APICallMixin` plugin class supports rate limits (`API_RATE_LIMITS`, e.g. `['120/minute', '1000/day']`, or the `get_api_rate_limits` method), enforced across all server processes. The new *API Call Rate Limit* global setting sets a maximum rate, applied to each plugin separately: a plugin can set a lower rate, but not a higher one. Calls over a limit raise `ApiThrottledError` without sending a request, and are recorded with the new `throttled` status. A plugin with rate limits also pauses its calls when the API responds with `429 Too Many Requests` and a `Retry-After` header.

### Changed

- [#13489](https://github.com/inventree/InvenTree/pull/13489) Generic plugin events (`.created`, `.saved`, `.deleted`) are no longer generated for audit log entries by default. A new global setting `AUDIT_LOG_ENABLE_EVENTS` re-enables them.
- [#13466](https://github.com/inventree/InvenTree/pull/13466) A `ValidationMixin` plugin which returns `True` from `validate_serial_number` no longer bypasses the builtin serial number uniqueness check. Returning `True` still prevents any further validation plugins from being run, but duplicate serial numbers are now always rejected.
- [#13274](https://github.com/inventree/InvenTree/pull/13274) API requests which modify an existing object (updates, and "action" endpoints such as issuing or completing an order) now lock the database row before reading it, and run within a single database transaction. This prevents a concurrent edit from silently overwriting changes made by a background task (e.g. the "completed" quantity of a build order being reset while its outputs were being completed). If the object is locked by another long-running process, the request now returns a `409 Conflict` response and can be retried. A failed action no longer leaves partial changes behind.
- [#13241](https://github.com/inventree/InvenTree/pull/13241)  completing a password reset now verifies the user's email address (when the account has a single address matching the account email), allowing users created by an administrator to set up MFA while it is enforced.
- [#13369](https://github.com/inventree/InvenTree/pull/13369) The `STOCK_ALLOW_EXPIRED_BUILD` and `STOCK_ALLOW_EXPIRED_SALE` settings are enforced again (they had no effect since the legacy user interface was removed). When stock expiry is enabled, expired stock can no longer be allocated to build orders or sales orders (manually, by serial number, or by auto-allocation) unless the corresponding setting is enabled. Existing allocations are not affected.
- [#13369](https://github.com/inventree/InvenTree/pull/13369) The `PART_ALLOW_EDIT_IPN` setting is enforced again: when disabled, the IPN of an existing part cannot be changed.
- [#13369](https://github.com/inventree/InvenTree/pull/13369) The `PART_COPY_TESTS`, `PART_CATEGORY_PARAMETERS` and `PART_CREATE_SUPPLIER` settings control the defaults of the part creation and duplication forms again.
- [#13663](https://github.com/inventree/InvenTree/pull/13663) Models provided by plugins are now identified as `app_label.model` (e.g. `my_plugin.mymodel` rather than `mymodel`) in the `permissions` data returned by the user and group API endpoints, so that they cannot be confused with internal models of the same name. Internal models are still identified by model name only (e.g. `partcategory`). Plugins which check permissions for their own models in the user interface must use the full name.
- [#13401](https://github.com/inventree/InvenTree/pull/13401) The `INVENTREE_UPLOAD_MAX_SIZE` limit now applies to all uploaded files (including images, data import files and report templates), rather than only to attachments. Files which are already stored are not affected.
- [#13298](https://github.com/inventree/InvenTree/pull/13298) Stock which is allocated to an order can no longer be removed: only the unallocated quantity of a stock item is available for removal. Completing a sales order shipment no longer ships more than the quantity which is actually in stock.
- [#13646](https://github.com/inventree/InvenTree/pull/13646) The bare metal installation guide now uses systemd rather than supervisor to manage the InvenTree processes, and the example `contrib/deploy/supervisord.conf` file has been removed. Existing installations can continue to use supervisor - refer to the "Migrating from Supervisor" section of the update documentation to switch.
- [#13664](https://github.com/inventree/InvenTree/pull/13664) The *Refresh currency exchange rates* action in the Admin Center now runs as a background task: the `/api/currency/refresh/` endpoint returns the details of the task, and the exchange rates are reloaded once it has completed.

### Removed

- [#13456](https://github.com/inventree/InvenTree/pull/13456) Removes the `STOCK_OWNERSHIP_CONTROL` setting. Stock ownership was never enforced by the API (and has had no effect at all since the legacy user interface was removed), so the setting gave a false impression of access control. The `owner` field on stock items and locations is retained as informational only, like the `responsible` field on orders: it does not restrict which users can view or edit stock. Use roles to control access. The `check_ownership()` methods on the `StockItem` and `StockLocation` models have also been removed.
- [#13404](https://github.com/inventree/InvenTree/pull/13404) Removes the `ENABLE_PLUGINS_NAVIGATION` setting, which had no effect since the legacy user interface was removed.
- [#13369](https://github.com/inventree/InvenTree/pull/13369) Removes settings which have had no effect since the legacy user interface was removed (or were never implemented): `STOCK_SHOW_INSTALLED_ITEMS`, `PART_SHOW_RELATED`, `BARCODE_INPUT_DELAY` and `PLUGIN_UPDATE_CHECK` (global), and `REPORT_INLINE` and `LABEL_INLINE` (user).

## 1.7.0 - 2026-11-03

### Breaking Changes

- [#13034](https://github.com/inventree/InvenTree/pull/13034) moves pricing models into a new dedicated "pricing" model, and provides new API endpoints for managing pricing separately from other models.
- [#13101](https://github.com/inventree/InvenTree/pull/13101) removes the StockTracking model and its associated API endpoints. Stock history tracking is now handled by the global audit log.

### Added

- [#13141](https://github.com/inventree/InvenTree/pull/13141) Adds a notification when a token is issued and warns if that notification can not be send
- [#13069](https://github.com/inventree/InvenTree/pull/13069) Adds an audit log which tracks changes made to internal data and exposes read-only API endpoints (/api/audit/) for accessing the audit log.

### Changed

- [#13172](https://github.com/inventree/InvenTree/pull/13172) passes the `target_model` and `target_id` of the current page to plugin primary actions, via the `context` argument of `get_ui_primary_actions`.

## 1.6.0 - 2026-10-18

### Breaking Changes

- [#12830](https://github.com/inventree/InvenTree/pull/12830) squashes all database migrations prior to the 1.0.0 release. This means that any users who are updating from a version older than 1.0.0 must first update to the 1.0.0 release before updating to the current release.
- [#11971](https://github.com/inventree/InvenTree/pull/11971) is a major refactor of how notes are handled. Notes are now stored in a separate database table (in line with how attachments are handled), and each model instance can have multiple notes associated with it. The `notes` field has been removed from the individual models (and their associated API endpoints), and notes are now accessed via the new `/api/note/` endpoint. Existing notes data (and any embedded images) are automatically migrated to the new notes table, with the markdown content converted to HTML. Any external client applications which read or write the `notes` field via the API will need to be updated to use the new endpoint.
- [#12507](https://github.com/inventree/InvenTree/pull/12507) calling an invalid or repeated state transition now raises a ValidationError. Plugins implementing state transitions should evaluate the PR and adapt their usage of transitions to gain the new safeguards.
- [#12672](https://github.com/inventree/InvenTree/pull/12672) renames the newly added `tags` filter from 1.4.0 (https://github.com/inventree/InvenTree/pull/12077) to `tag_name` to remove a nameclash.
- [#12850](https://github.com/inventree/InvenTree/pull/12850) Tokens are now issued in the v2 format and might be longer. Old tokens continue to work but should be considered for rotation

### Added

- [#12713](https://github.com/inventree/InvenTree/pull/12713) adds SCIM 2 provisioning support, allowing InvenTree to be integrated with external identity providers for user management.
- [#12731](https://github.com/inventree/InvenTree/pull/12731) adds OIDC provider settings to the Admin Center - making all Identity Federation settings now available in one place without the need to use the database admin interface.
- [#12837](https://github.com/inventree/InvenTree/pull/12837) adds a user setting `ROTATE_TABLE_HEADERS` which rotates table headers by 90 degrees, improving readability for tables with long column titles.
- [#12900](https://github.com/Inventree/InvenTree/pull/12900) adds a UI feature `route` to the `UIMixin`, giving plugins the ability to register custom pages.
- [#12911](https://github.com/inventree/InvenTree/pull/12911) adds global setting for default receive location against purchase orders
- [#12914](https://github.com/inventree/InvenTree/pull/12914) adds the AllocateMixin, allowing plugins to customize automatic stock allocation for build orders and sales orders.
- [#9768](https://github.com/inventree/InvenTree/pull/9768) adds receiving company and delivery address fields to purchase orders. The receiving company must be an [internal company](https://docs.inventree.org/en/latest/concepts/company/#internal-companies), and defaults to the default internal company.
- [#13017](https://github.com/inventree/InvenTree/pull/13017) adds "internal" companies, which represent your own organization, along with a `INVENTREE_DEFAULT_INTERNAL_COMPANY` setting. The default internal company is available to all report templates as `internal_company`.
- [#13016](https://github.com/inventree/InvenTree/pull/13016) adds a "contact" field to the SalesOrderShipment model and API endpoint.
- [#13016](https://github.com/inventree/InvenTree/pull/13016) adds "phone" and "email" fields to the Address model and API endpoint.

## 1.5.0 - 2026-08-11

### Breaking Changes

- [#12529](https://github.com/inventree/InvenTree/pull/12529) removes related detail fields on API endpoints for which the user does not have view permissions.
- [#12360](https://github.com/inventree/InvenTree/pull/12360) removes the MPTT mixin from the StockItem model, and removes the self-referential tree structure from the database. This change was made to simplify the StockItem model and improve performance, as the MPTT tree structure was causing significant overhead in certain operations. Any external client applications which made use of the MPTT functionality will need to be updated to account for this change.
- [#12320](https://github.com/inventree/InvenTree/pull/12320) changes the default behavior of the `invoke migrate` command. Now, it no longer generates new migrations by default. Instead, it will only apply existing migrations to the database. If you want to detect and generate new migrations, you must now explicitly use the `--detect` flag. This change was made to prevent accidental generation of migrations when running the command, which could lead to unexpected changes in the database schema. Additionally, `invoke update` will no longer result in new migrations being generated, and will only apply existing migrations to the database. This change was made to ensure that the update process is predictable and does not introduce unexpected changes to the database schema.
- [#12223](https://github.com/inventree/InvenTree/pull/12223) removes support for python 3.11 and stops providing packages for Debian 11 and Ubuntu 20.04.

### Added

- [#12422](https://github.com/inventree/InvenTree/pull/12422) adds a "piece_count" field to the BomItem model, for representing cut-to-length parts. The total material required is calculated as `quantity x piece_count`.
- Adds configurable default for merging purchase order line items via the `PURCHASEORDER_MERGE_LINE_ITEMS` global setting
- [#12393](https://github.com/inventree/InvenTree/pull/12393) adds "discount" attribute to order line items, allowing users to specify a discount for each line item on an order. The discount can be specified as either a percentage or a fixed amount, and is applied to the line item total when calculating the order total.
- [#12391](https://github.com/inventree/InvenTree/pull/12391) adds facility for bulk deleting line items against orders
- [#12388](https://github.com/inventree/InvenTree/pull/12388) adds uniqueness requirements options for the Parameter and ParameterTemplate models. This allows users to specify whether a parameter value should be unique for a given model type, or globally unique across all models.
- [#12310](https://github.com/inventree/InvenTree/pull/12310) adds the ability to disassemble (or break apart) assembled stock items into their component parts, based on the Bill of Materials (BOM) associated with the stock item. This allows users to easily break down assembled items into their constituent parts, which can be useful for inventory management and tracking purposes.
- [#12117](https://github.com/inventree/InvenTree/pull/12117) adds a "preview" drawer to the InvenTree table component, allowing users to preview the details of a selected row without navigating away from the table view. This feature is optional and can be enabled or disabled via the `PREVIEW_DRAWER_ENABLED` system setting.
- [#12341](https://github.com/inventree/InvenTree/pull/12341) adds support for importing internal part prices.
- [#12295](https://github.com/inventree/InvenTree/pull/12295) adds "consumable" field to the Part model and API endpoints
- [#12250](https://github.com/inventree/InvenTree/pull/12250) adds "active" field to the ProjectCode model and API endpoints

### Changed

- [#12274](https://github.com/inventree/InvenTree/pull/12274) fixes a bug in rendering the "table field" component in frontend forms. Any plugins which make use of the "table field" component in their forms may be affected by this change, and will need to update their form definitions accordingly.

### Removed

## 1.4.0 - 2026-06-24

### Breaking Changes

- [#12160](https://github.com/inventree/InvenTree/pull/12160) changes the way that remote URIs are loaded into the PDF report generator. Remote URIs (e.g. `http://` and `https://`) are now blocked by default, and can be enabled via the `REPORT_FETCH_URLS` system setting. This change was made to improve the security of the report generation process, as allowing remote URL fetching can potentially expose internal network services to SSRF attacks. Additionally, file URIs (e.g. `file://`) are now always blocked, and assets must be embedded as `data:` URIs before reaching the PDF generator.
- [#12107](https://github.com/inventree/InvenTree/pull/12107) makes a breaking change to the `SalesOrderStatusGroups` enum, fixing a bug where the "shipped" status was not included in the "active" group. This change may affect any external client applications which make use of the `SalesOrderStatusGroups` enum, as the "shipped" status will now be included in the "active" group instead of the "complete" group. If you are using this enum in an external client application, you will need to update your application to account for this change.
- [#9604](https://github.com/inventree/InvenTree/pull/9604) refactors user API endpoint to be less ambiguous
- [#11893](https://github.com/inventree/InvenTree/pull/11893) bumps Node environment to version 24 LTS - this is only relevant if you build the frontend assets yourself
- [#11951](https://github.com/inventree/InvenTree/pull/11951) adds API throtteling by default to make DoS attacks more difficult. This can be disabled by setting the `INVENTREE_THROTTLE_ANON` and `INVENTREE_THROTTLE_USER` settings to `None` (either via environment variable or config file). The default throttling rates are 20 requests per minute for anonymous users, and 20 requests per second for authenticated users.

### Added

- [#12208](https://github.com/inventree/InvenTree/pull/12208) adds custom locale support for rendering currencies, dates and numbers within reports. This allows users to specify a custom locale for report rendering, which can be used to control the formatting of dates, numbers and currency values in the generated reports.
- [#12204](https://github.com/inventree/InvenTree/pull/12204) adds new filtering options to PartCategoryTree and StockLocationTree API endpoints, allowing tree data to be fetched dynamically
- [#12165](https://github.com/inventree/InvenTree/pull/12165) adds support for parameters against the PartCategory model
- [#12103](https://github.com/inventree/InvenTree/pull/12103) adds column-based filtering to table views in the user interface. This extends the existing table filtering functionality by allowing users to apply filters directly to individual columns.
- [#12093](https://github.com/inventree/InvenTree/pull/12093) adds "read_only" attribute to PluginSetting API endpoint, which indicates whether a particular plugin setting is read-only (i.e. cannot be modified via the API)
- [#12079](https://github.com/inventree/InvenTree/pull/12079) adds the ability to save filter groups for table and calendar views in the user interface. This allows users to save and reuse commonly used filter configurations, improving the usability and efficiency of the interface.
- [#12077](https://github.com/inventree/InvenTree/pull/12077) adds "tags" fields to multiple new model types and a /api/tag/ endpoint for fetching tags. Also adds the ability to filter various model types by tags.
- [#12019](https://github.com/inventree/InvenTree/pull/12019) adds a "location" field to the StockCount API endpoint, allowing users to specify a location when performing a stock count. This field is optional, and if not provided, the stock count will be performed without changing the location of the stock item. If a location is provided, the stock item(s) will be moved to the specified location as part of the stock count operation.
- [#12011](https://github.com/inventree/InvenTree/pull/12011) adds a "creation_date" field to the StockItem API endpoint, allowing users to track when each stock item was created. This field is read-only and is automatically set to the current date and time when a new stock item is created.
- [#12000](https://github.com/inventree/InvenTree/pull/12000) adds support for auto-allocation of stock items against sales orders. This includes both backend and frontend changes, allowing users to trigger auto-allocation via the API or through the UI. The auto-allocation process will attempt to allocate available stock items to the sales order line items, based on the specified stock sorting and allocation rules.
- [#11920](https://github.com/inventree/InvenTree/pull/11920) adds support for renaming attachments after they have been uploaded. This includes both backend and frontend changes, allowing users to rename attachments via the API or through the UI.
- [#11914](https://github.com/inventree/InvenTree/pull/11914) adds a "maximum_stock" field to the Part model, allowing users to specify a maximum preferred stock level for each part. This is used in conjunction with the existing "minimum_stock" field to allow users to define a preferred stock range for each part. The "high_stock" filter has also been added to the Part API endpoint, allowing users to filter parts which are above their maximum stock level.
- [#11631](https://github.com/inventree/InvenTree/pull/11631) adds "raw_amount" field to the BomItem model, allowing BOM quantities to account for the units of measure of the underlying part.
- [#11872](https://github.com/inventree/InvenTree/pull/11872) adds a global setting to allow or disallow the deletion of serialized stock items.
- [#11861](https://github.com/inventree/InvenTree/pull/11861) adds support for bulk-replacing a component in multiple BOMs simultaneously
- [#11853](https://github.com/inventree/InvenTree/pull/11853) adds BOM comparison functionality, allowing users to compare the BOM of one assembly with another assembly.
- [#11809](https://github.com/inventree/InvenTree/pull/11809) adds multi-level subassembly display mode to the BOM table, allowing users to view multiple levels of subassemblies in a single table view. This is an optional display mode which can be toggled on or off by the user.
- [#11778](https://github.com/inventree/InvenTree/pull/11778) adds inline supplier part creation to po line item addition dialog.
- [#11772](https://github.com/inventree/InvenTree/pull/11772) the UI now warns if you navigate away from a note panel with unsaved changes
- [#11788](https://github.com/inventree/InvenTree/pull/11788) adds support for custom permissions checks on database models defined in plugins. If a model defines a `check_user_permission` classmethod, this will be called to determine if a user has permission to view the model. This is required for plugin models which do not have the required ruleset definitions for the standard permission system.
- [#9570](https://github.com/inventree/InvenTree/pull/9570) adds support for defining primary actions via plugins

### Changed

- [#12197](https://github.com/inventree/InvenTree/pull/12197) requires staff permissions to restart machines via the API.
- [#12142](https://github.com/inventree/InvenTree/pull/12142) prevents users from printing reports or labels against models for which they do not have adequate permissions. This change improves the security of the system by ensuring that users cannot access or print reports or labels for models they do not have permission to view.
- [#11990](https://github.com/inventree/InvenTree/pull/11990) build output operations performed via the API now offload the work to a background task, and now return a task ID which can be used to monitor the progress of the task. This allows for better performance and responsiveness when performing build output operations, as the work is performed asynchronously in the background.
- [#11825](https://github.com/inventree/InvenTree/pull/11825) adds a new "bom" ruleset and associated permissions for BOM management, separate from the "part" ruleset which remains focused on part management. This allows for more granular control over user permissions, allowing users to have different levels of access to part management and BOM management functionality.
- [#11816](https://github.com/inventree/InvenTree/pull/11816) makes the `issued_by` field on the `Build` API read only, and instead sets the `issued_by` field to the current user when a build is created. This change was made to ensure that the `issued_by` field accurately reflects the user who created the build, and to prevent users from setting this field to an arbitrary value when creating or updating a build.

### Removed

- [#12071](https://github.com/inventree/InvenTree/pull/12071) removes the "review_needed" field on the StockItem model. Note that this field was never exposed to the API or any business logic, and is essentially a no-op field which is not used for anything. This field was removed to simplify the StockItem model and reduce confusion around its purpose.
- [#11962](https://github.com/inventree/InvenTree/pull/11962) removes the "remote_image" field from the Part API endpoint, which (previously) allowed the user to specify a remote URL for an image to be downloaded and associated with the part. This field was removed due to security concerns around downloading images from arbitrary URLs. If you were using this field in an external client application, you will need to update your application to use the new "download_image_from_url" API endpoint instead.

## 1.3.0 - 2026-04-11

### Breaking Changes

- [#11303](https://github.com/inventree/InvenTree/pull/11303) removes the `default_supplier` field from the `Part` model. Instead, the `SupplierPart` model now has a `primary` field which is used to indicate which supplier is the default for a given part. Any external client applications which made use of the old `default_supplier` field will need to be updated.
- [#11500](https://github.com/inventree/InvenTree/pull/11500) fixes a spelling mistake in the database configuration values, which may affect some users running the PostgreSQL database backend. The `tcp_keepalives_internal` option has been renamed to `tcp_keepalives_interval` to reflect the correct PostgreSQL configuration option name. If you are using PostgreSQL, and have set a custom value for the `tcp_keepalives_internal` option, you will need to update this to `tcp_keepalives_interval` in your configuration (either via environment variable or config file).

### Added

- [#11702](https://github.com/inventree/InvenTree/pull/11702) adds "last updated" and "updated by" fields for label and report templates, allowing users to track when a template was last modified and by whom.
- [#11685](https://github.com/inventree/InvenTree/pull/11685) exposes the data importer wizard to the plugin interface, allowing plugins to trigger the data importer wizard and perform custom data imports from the UI.
- [#11692](https://github.com/inventree/InvenTree/pull/11692) adds line item numbering for external orders (purchase, sales and return orders). This allows users to specify a line number for each line item on the order, which can be used for reference purposes. The line number is optional, and can be left blank if not required. The line number is stored as a string, to allow for more flexible formatting (e.g. "1", "1.1", "A", etc).
- [#11641](https://github.com/inventree/InvenTree/pull/11641) adds support for custom parameters against the SalesOrderShipment model.
- [#11527](https://github.com/inventree/InvenTree/pull/11527) adds a new API endpoint for monitoring the status of a particular background task. This endpoint allows clients to check the status of a background task and receive updates when the task is complete. This is useful for long-running tasks that may take some time to complete, allowing clients to provide feedback to users about the progress of the task.
- [#11405](https://github.com/inventree/InvenTree/pull/11405) adds default table filters, which hide inactive items by default. The default table filters are overridden by user filter selection, and only apply to the table view initially presented to the user. This means that users can still view inactive items if they choose to, but they will not be shown by default.
- [#11222](https://github.com/inventree/InvenTree/pull/11222) adds support for data import using natural keys, allowing for easier association of related objects without needing to know their internal database IDs.
- [#11383](https://github.com/inventree/InvenTree/pull/11383) adds "exists_for_model_id", "exists_for_related_model", and "exists_for_related_model_id" filters to the ParameterTemplate API endpoint. These filters allow users to check for the existence of parameters associated with specific models or related models, improving the flexibility and usability of the API.
- [#10887](https://github.com/inventree/InvenTree/pull/10887) adds the ability to auto-allocate tracked items against specific build outputs. Currently, this will only allocate items where the serial number of the tracked item matches the serial number of the build output, but in future this may be extended to allow for more flexible allocation rules.
- [#11372](https://github.com/inventree/InvenTree/pull/11372) adds backup metadata setter and restore metadata validator functions to ensure common footguns are harder to trigger when using the backup and restore functionality.
- [#11374](https://github.com/inventree/InvenTree/pull/11374) adds `updated_at` field on purchase, sales and return orders.
- [#11074](https://github.com/inventree/InvenTree/pull/11074) adds "Keep form open" option on create form which leaves dialog with form opened after form submitting.

### Changed

- [#11648](https://github.com/inventree/InvenTree/pull/11648) improves the import/export process, allowing data records defined by plugins to be loaded when importing a database from a file.
- [#11630](https://github.com/inventree/InvenTree/pull/11630) enhances the `import_records` and `export_records` system commands, by adding a metadata entry to the exported data file to allow for compatibility checks during data import.

### Removed

- [#11581](https://github.com/inventree/InvenTree/pull/11581) removes the ability to specify arbitrary filters when performing bulk operations via the API. This functionality represented a significant security risk, and was not required for any existing use cases. Bulk operations now only work with a provided list of primary keys.

## 1.2.0 - 2026-02-12

### Breaking Changes

- [#10699](https://github.com/inventree/InvenTree/pull/10699) removes the `PartParameter` and `PartParameterTemplate` models (and associated API endpoints). These have been replaced with generic `Parameter` and `ParameterTemplate` models (and API endpoints). Any external client applications which made use of the old endpoints will need to be updated.
- [#11035](https://github.com/inventree/InvenTree/pull/11035) moves to a single endpoint for all metadata operations. The previous endpoints for PartMetadata, SupplierPartMetadata, etc have been removed. Any external client applications which made use of the old endpoints will need to be updated.

### Added

- Adds "Category" columns to BOM and Build Item tables and APIs in [#10722](https://github.com/inventree/InvenTree/pull/10772)
- Adds generic "Parameter" and "ParameterTemplate" models (and associated API endpoints) in [#10699](https://github.com/inventree/InvenTree/pull/10699)
- Adds parameter support for multiple new model types in [#10699](https://github.com/inventree/InvenTree/pull/10699)
- Allows report generator to produce PDF input controls in [#10969](https://github.com/inventree/InvenTree/pull/10969)
- UI overhaul of parameter management in [#10699](https://github.com/inventree/InvenTree/pull/10699)

### Changed

- Improved stocktake functionality in [#11257](https://github.com/inventree/InvenTree/pull/11257)

### Removed
- Removed python 3.9 / 3.10 support as part of Django 5.2 upgrade in [#10730](https://github.com/inventree/InvenTree/pull/10730)
- Removed the "PartParameter" and "PartParameterTemplate" models (and associated API endpoints) in [#10699](https://github.com/inventree/InvenTree/pull/10699)
- Removed the "ManufacturerPartParameter" model (and associated API endpoints) [#10699](https://github.com/inventree/InvenTree/pull/10699)
- Removed individual metadata endpoints for all models ([#11035](https://github.com/inventree/InvenTree/pull/11035))

## 1.1.0 - 2025-11-02

### Added

- Added `order_queryset` report helper function in [#10439](https://github.com/inventree/InvenTree/pull/10439)
- Added `SupplierMixin` to import data from suppliers in [#9761](https://github.com/inventree/InvenTree/pull/9761)
- Added much more detailed status information for machines to the API endpoint (including backend and frontend changes) in [#10381](https://github.com/inventree/InvenTree/pull/10381)
- Added ability to partially complete and partially scrap build outputs in [#10499](https://github.com/inventree/InvenTree/pull/10499)
- Added support for Redis ACL user-based authentication in [#10551](https://github.com/inventree/InvenTree/pull/10551)
- Expose stock adjustment forms to the UI plugin context in [#10584](https://github.com/inventree/InvenTree/pull/10584)
- Allow stock adjustments for "in production" items in [#10600](https://github.com/inventree/InvenTree/pull/10600)
- Adds optional shipping address against individual sales order shipments in [#10650](https://github.com/inventree/InvenTree/pull/10650)
- Adds UI elements to "check" and "uncheck" sales order shipments in [#10654](https://github.com/inventree/InvenTree/pull/10654)
- Allow assigning project codes to order line items in [#10657](https://github.com/inventree/InvenTree/pull/10657)
- Added support for webauthn login for the frontend in [#9729](https://github.com/inventree/InvenTree/pull/9729)
- Added support for Debian 12, Ubuntu 22.04 and Ubuntu 24.04 in the installer and package in [#10705](https://github.com/inventree/InvenTree/pull/10705)
- Support for S3 and SFTP storage backends for media and static files ([#10140](https://github.com/inventree/InvenTree/pull/10140))
- Adds hooks for custom UI spotlight actions in [#10720](https://github.com/inventree/InvenTree/pull/10720)
- Support uploading attachments against SupplierPart in [#10724](https://github.com/inventree/InvenTree/pull/10724)

### Changed

- Changed site URL check to allow protocol mismatches if `INVENTREE_SITE_LAX_PROTOCOL` is set to `True` (default) in [#10454](https://github.com/inventree/InvenTree/pull/10454)
- Changed call signature of `get_global_setting` to use `environment_key` instead of `enviroment_key` in [#10557](https://github.com/inventree/InvenTree/pull/10557)


## 1.0.0 - 2025-09-15

The first "stable" release following semver but not extensively other than the previous releases. The use of 1.0 indicates the stability that users already expect from InvenTree.

An overarching theme of this release is the complete switch to a new UI framework and paradigm (PUI). The old templating based UI (CUI) is now removed. This makes major improvements in the security and portability of InvenTree possible.

Our blog holds [a few articles](https://inventree.org/blog/2024/09/23/ui-roadmap) on the topic. This journey started in [March 2022](https://github.com/inventree/InvenTree/issues/2789) and was announced [in 2023](https://inventree.org/blog/2023/08/28/react).


Specific entries to the changelog will be kept for all stable channel minor releases, for changes in 1.0 please refer to the [blog posts](https://inventree.org/blog/2025/09/15/1.0.0) and the [milestone](https://github.com/inventree/InvenTree/milestone/17)
