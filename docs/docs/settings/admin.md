---
title: InvenTree Admin Interfaces
---

## InvenTree Admin Interfaces

InvenTree provides multiple administration interfaces with different safety levels and intended use cases.

[**Admin Center**](#admin-center):

- Main administration interface for day-to-day operations
- Uses API-backed flows with validation and safety checks

[**System Settings**](#system-settings):

- Access to global runtime settings
- Available to staff users (or users with equivalent API scope)

[**Database Admin Interface**](./db_admin.md):

- Low-level database administration
- Fewer safeguards than the Admin Center
- Intended for advanced users and troubleshooting scenarios

### Admin Center

The Admin Center is the main interface for managing InvenTree. It provides a user-friendly interface for managing all aspects of the system, including:

- [Users / Groups](../concepts/permissions.md#managing-users-and-groups)
- Data import / export
- Customisation (e.g. project codes, custom states, parameters and units)
- Operational controls (e.g. background tasks, errors, currencies)
- Identity federation ([SSO](./SSO.md), [SCIM](./SCIM.md) and [OAuth2 applications](../api/oidc.md#managing-applications))
- Integration with external services (via machines and plugins)
- Reporting and statistics

#### Access Admin Center

The Admin Center can be accessed in any of the following ways:

- User menu in the top-right corner: *Admin Center*
- Command palette quick action: *Admin Center*
- Direct URL: `/web/settings/admin`

#### Permissions

The Admin Center is only available to users with the *staff* flag. Some panes also require specific [permissions](../concepts/permissions.md). For example, the *Users / Access* pane requires *view* permission for the *Admin* role, and the *Email Settings* pane is only available to superusers.

### System Settings

The System Settings interface provides ordered access to all global settings in InvenTree. Users need to have _staff_ privileges enabled or the _a:staff_ scope.

### Database Admin Interface

For low-level administration tasks, use the [Database Admin Interface](./db_admin.md).
