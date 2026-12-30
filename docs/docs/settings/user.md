---
title: User Settings
---

## User Settings

The various user settings described below can be configured for an individual user, to provide an InvenTree user experienced customized to their preferences. Your user settings can be accessed by selecting *Settings* from the menu in the top right order of the screen.

### Account Settings

The *Account* screen shows configuration options for your user account, such as your profile details:

{{ image("settings/user_account.png", "User Account Settings") }}

Edit *Profile Details* to set a *Regional Locale*, for example `en-NL`. Leave it blank to inherit the system regional locale. Your UI language continues to control translations independently, so English UI text can be used with Netherlands formatting. There is no automatic/browser locale option.

Number and currency formatting, calendar labels, and report/label helpers use this preference. Currency selection remains a system setting. In *Display Options*, select *Use regional locale* for *Date Format* to use regional date and time presentation. The existing `YYYY-MM-DD` default and saved date formats remain unchanged; API date values stay in ISO format. The system *Week Starts On* setting similarly takes priority unless set to *Use regional locale*.

### Security Settings

The *Security* screen contains the sign-in and access options for your user account. Each section has an info icon in its header, which shows a short description of that section.

| Section | Description |
| --- | --- |
| Email Addresses | Add and remove email addresses, re-send verification emails, and choose the primary address for your account. |
| Single Sign-On | Connect or remove accounts from external [Single Sign-On](./SSO.md) providers, which can then be used to log in. If SSO is not enabled on the server, this section says so. |
| Multi-Factor Authentication | Register and remove [multi-factor authentication](./MFA.md) methods - authenticator app, security key or passkey, and recovery codes. |
| Access Tokens | Create and revoke access tokens (API tokens), used by scripts, integrations and apps to connect to the [API](../api/index.md#tokens) on your behalf. |
| Session Information | Technical details of the current login session. Only shown to superusers. |

!!! warning "Access tokens and MFA"
    Access tokens are not challenged for a second factor when used. Treat them like passwords, and revoke any token which is no longer needed or may have been exposed.

### Display Settings

The *Display Settings* screen shows general display configuration options:

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ usersetting("ICONS_IN_NAVBAR") }}
{{ usersetting("STICKY_HEADER") }}
{{ usersetting("STICKY_TABLE_HEADER") }}
{{ usersetting("ROTATE_TABLE_HEADERS") }}
{{ usersetting("SHOW_SPOTLIGHT") }}
{{ usersetting("BARCODE_IN_FORM_FIELDS") }}
{{ usersetting("DATE_DISPLAY_FORMAT") }}
{{ usersetting("FORMS_CLOSE_USING_ESCAPE") }}
{{ usersetting("ENABLE_PREVIEW_PANEL") }}
{{ usersetting("DISPLAY_STOCKTAKE_TAB") }}
{{ usersetting("SHOW_FULL_CATEGORY_IN_TABLES")}}
{{ usersetting("SHOW_BOM_SUBASSEMBLY_LEVELS")}}
{{ usersetting("ENABLE_LAST_BREADCRUMB") }}
{{ usersetting("NAVIGATION_TREE_PINNED") }}
{{ usersetting("SHOW_EXTRA_MODEL_INFO") }}
{{ usersetting("SHOW_FULL_LOCATION_IN_TABLES") }}
{{ usersetting("DISPLAY_ITEMS_FINAL_LEVEL") }}
{{ usersetting("USE_TABLE_NAVIGATION") }}

### Search Settings

Customize settings for search results:

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ usersetting("SEARCH_WHOLE") }}
{{ usersetting("SEARCH_REGEX") }}
{{ usersetting("SEARCH_NOTES") }}
{{ usersetting("SEARCH_RESULTS_PREVIEW_PANEL") }}
{{ usersetting("SEARCH_PREVIEW_RESULTS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_PARTS") }}
{{ usersetting("SEARCH_HIDE_INACTIVE_PARTS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_SUPPLIER_PARTS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_MANUFACTURER_PARTS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_CATEGORIES") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_STOCK") }}
{{ usersetting("SEARCH_PREVIEW_HIDE_UNAVAILABLE_STOCK") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_LOCATIONS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_COMPANIES") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_BUILD_ORDERS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_PURCHASE_ORDERS") }}
{{ usersetting("SEARCH_PREVIEW_EXCLUDE_INACTIVE_PURCHASE_ORDERS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_SALES_ORDERS") }}
{{ usersetting("SEARCH_PREVIEW_EXCLUDE_INACTIVE_SALES_ORDERS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_SALES_ORDER_SHIPMENTS") }}
{{ usersetting("SEARCH_PREVIEW_SHOW_RETURN_ORDERS") }}
{{ usersetting("SEARCH_PREVIEW_EXCLUDE_INACTIVE_RETURN_ORDERS") }}

### Notifications

Settings related to notification messages:

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ usersetting("NOTIFICATION_ERROR_REPORT") }}

### Reporting

Settings for label printing and report generation:

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ usersetting("LABEL_DEFAULT_PRINTER") }}
