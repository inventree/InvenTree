---
title: User Permissions
---

## Permissions

InvenTree controls access to features and data by assigning each *user* to one (or more) *groups*. Each group is granted a set of permissions against a fixed list of *roles*.

!!! info "Superuser"
    The superuser account is afforded *all* permissions across an InvenTree installation. This includes the [Database Admin interface](../settings/db_admin.md), web interface, and API.

### User

A *user* is a single unique account with login credentials. A new user does not have any role permissions - these are only provided by the groups to which the user belongs.

### Group

A *group* is a named set of zero or more users. Each group has its own set of permissions against every available role. A new group does not have any role permissions, until they are [assigned](#group-roles).

### Role

A *role* represents a particular area of InvenTree functionality, such as *Parts* or *Purchase Orders*. The list of [available roles](#roles) is defined by InvenTree, and custom roles cannot be added.

### Ruleset

A *ruleset* records the permissions which one group has for one role. For example, the ruleset for the *Purchasing* group and the *Parts* role might allow *view* and *change*, but not *add* or *delete*.

Every group automatically has one ruleset for each role. In the web interface, the rulesets of a group are displayed as the rows of the [Group Roles](#group-roles) table.

## How Permissions Are Applied

The following diagram shows how a user obtains permission to access a particular type of data:

``` mermaid
flowchart TD
    User -->|is a member of| Group
    Group -->|has one ruleset per role| Ruleset
    Ruleset -->|allows view / change / add / delete for| Role
    Role -->|covers a set of| Models[Database Models]
```

For example, consider a user who belongs to a group named *Purchasing*:

1. The *Purchasing* group has a ruleset for the *Purchase Orders* role, which allows *view*, *change* and *add*
2. The *Purchase Orders* role covers a number of database models, including purchase orders, line items, companies and supplier parts
3. The user can therefore view, edit and create (but not delete) each of these items

### Multiple Groups

If a user belongs to multiple groups, the permissions of those groups are combined. An action is allowed if *any* of the groups allow it - a group cannot be used to remove permissions which are provided by another group.

### Overlapping Roles

Some data is covered by more than one role. In this case, access is allowed if the user has the required permission for *any* of those roles. For example:

- The *Build Orders* role also covers parts, part categories, bills of material, stock items and stock locations
- Companies are covered by the *Purchase Orders*, *Sales Orders* and *Return Orders* roles
- Supplier parts and manufacturer parts are covered by the *Parts* and *Purchase Orders* roles
- Permissions for the *Parts* role are also applied to BOM line items (but not to BOM substitutes)

!!! warning "Check Overlapping Roles"
    Removing a permission from one role does not necessarily prevent access to the associated data. For example, a group with the *add* permission for the *Build Orders* role can create parts and stock items via the API, even without any permissions for the *Parts* or *Stock Items* roles.

### Django Permissions

InvenTree is built on the Django framework, which has its own permission system with separate permissions for each database model. InvenTree generates these *Django permissions* for each group, based on the rulesets of that group.

This only works in one direction. The rulesets are the source of truth, and the Django permissions are updated to match them every time that:

- The group (or any of its rulesets) is saved
- The InvenTree server is started - which includes a restart after an update

!!! warning "Do Not Edit Django Permissions Manually"
    The [Database Admin interface](../settings/db_admin.md) allows Django permissions to be assigned directly to a group. For any model which is covered by a role, manual changes are **overwritten** the next time that the permissions are updated. Edit the [group roles](#group-roles) instead.

Django permissions for models which are *not* covered by any role (such as [models defined by plugins](../plugins/mixins/app.md#model-permissions)) are not modified by this process.

### Data Without Roles

Not all data is controlled by a role:

- Some general data, such as [project codes](./project_codes.md) and custom units, can be viewed by any user who is logged in. Making changes to this data may require the *staff* flag.
- Access to [attachments](./attachments.md), [parameters](./parameters.md) and [notes](./notes.md) is determined by the item to which they are linked.
- Each user can manage their own account, including creating and revoking their own [API tokens](../api/index.md). This does not require any role.
- Models defined by plugins have [separate permission checks](../plugins/mixins/app.md#model-permissions).

### Record Level Access

Roles apply to *all* records of a given type. It is not possible to use roles to restrict access to individual records, such as a particular part or stock location.

## Roles

InvenTree functionality is split into a number of distinct roles. A group will have a set of permissions assigned to each of the following roles:

{{ roles() }}

!!! info "Pricing Role"
    Access to pricing and cost data is controlled separately from general part and stock data, via the *Pricing* role. Refer to the [part pricing permissions](../part/pricing.md#pricing-permissions) and [stock item cost permissions](../stock/costs.md#permissions) documentation for more information.

!!! info "New Roles"
    A new version of InvenTree may introduce new roles. Check the group roles after updating, as existing groups may need to be granted permissions for a new role.

### Role Permissions

Within each role, there are four levels of available permissions:

| Permission | Description | Also Enables |
| ---------- | ----------- | ------------ |
| **View** | The *view* permission allows viewing of content related to the particular role | - |
| **Change** | The *change* permission allows the user to edit / alter / change data associated with the particular role | *View* |
| **Add** | The *add* permission allows the user to add / create database records associated with the particular role | *View*, *Change* |
| **Delete** | The *delete* permission allows the user to delete / remove database records associated with the particular role | *View*, *Change* |

The permissions listed under *Also Enables* are turned on automatically when the group roles are saved. For example, it is not possible to grant the *add* permission without also granting *view* and *change*.

## Dangerous User Flags

In addition to the above permissions, there are two special flags that can be assigned to a user:

- **Staff** - Displayed as *Administrator* in the web interface. A user with the *staff* flag is able to access the [Admin Center](../settings/admin.md#admin-center) and the [Database Admin interface](../settings/db_admin.md), and can trigger dangerous actions that might have a security impact, such as changing global settings or uploading report and label templates. Some actions, such as managing users and groups, also require permissions for the *Admin* role.
- **Superuser** - A user with the *superuser* flag is able to access and change all data and functions of InvenTree, regardless of any roles. Some actions, such as installing or activating plugins, are only available to a superuser. A superuser can modify and access all data that the InvenTree installation / server has access to - including shell access on the server OS itself. This is a very powerful flag, and should be used with caution.

The *staff* flag and the *Admin* role are separate. The *staff* flag does not provide any role permissions, and the *Admin* role does not provide access to functions which require the *staff* flag.

It is strongly recommended to register any users with staff / superuser flags with strong MFA methods to reduce the risk of unauthorized access. These accounts should be used with caution, and should not be used for day-to-day operations.

Practicing account tiering is strongly recommended.

## Managing Users and Groups

Users and groups are managed from the *Users / Access* panel of the [Admin Center](../settings/admin.md#admin-center).

!!! info "Required Permissions"
    Creating and editing users and groups requires the *staff* flag **and** the relevant permissions for the *Admin* role. Users without these permissions can view users and groups via the API, but cannot make any changes. The *Users / Access* panel is only displayed to staff users with *view* permission for the *Admin* role.

    Superuser accounts can only be edited or deleted by another superuser.

    This also applies to credentials and identity records which belong to a superuser account (such as API tokens, OAuth2 tokens, email addresses, MFA devices and linked social accounts). In the [Database Admin interface](../settings/db_admin.md), a user without the *superuser* flag cannot view, create, change or delete these records for a superuser account.

    Email logs, mailboxes and received webhook messages can contain credentials for any user account (such as password reset links), and are only available to superusers.

### Users

The *Users* table lists all user accounts, along with the number of groups each user belongs to and their *Administrator*, *Superuser* and *Active* flags. Use the {{ icon("plus", color="green") }} button to create a new user.

{{ image("settings/admin_users_table.png", "Users table") }}

Click on a user to open the *Edit User* drawer.

#### User Details

The *User Details* section allows the user's name and account flags to be edited.

{{ image("settings/admin_edit_user.png", "Edit user details") }}

!!! tip "Deactivate Users"
    Rather than deleting a user account, consider unchecking the *Is Active* flag. This prevents the user from logging in, while retaining the history of their actions.

#### User Groups

The *User Groups* section shows which groups the user belongs to. Move groups between the *Available* and *Selected* lists, then press *Save* to update the user's group memberships.

{{ image("settings/admin_user_groups.png", "Edit user groups") }}

### Groups

The *Groups* table lists all user groups. Use the {{ icon("plus", color="green") }} button to create a new group.

{{ image("settings/admin_groups_table.png", "Groups table") }}

Click on a group to open the *Edit Group* drawer.

#### Group Details

The *Group Details* section allows the name of the group to be changed.

{{ image("settings/admin_edit_group.png", "Edit group details") }}

#### Group Roles

The *Group Roles* section sets the [role permissions](#role-permissions) for every user in the group. Check the required *View*, *Change*, *Add* and *Delete* permissions for each role, then press *Save*. Note that some permissions are [enabled automatically](#role-permissions) when saving.

{{ image("settings/admin_group_roles.png", "Edit group roles") }}

#### Group Users

The *Group Users* section lists the users who belong to the group. From here, users can be quickly added to or removed from the group:

- **Add a user** - search for the user in the *Add User* field and select them. The user is added to the group immediately.
- **Remove a user** - press the {{ icon("user-minus", color="red") }} button next to the user.

These changes only affect membership of this group - the user's other group memberships are not changed.

{{ image("settings/admin_group_users.png", "Edit group users") }}

!!! info "Permissions"
    Adding or removing users from a group edits the *user* account, so it requires *change* permission for the *Admin* role (as well as the *staff* flag). If you do not have this permission, the list of users is displayed in read-only mode.


## Database Admin Permissions

If a user does not have the required permissions to perform a certain action in the [Database Admin interface](../settings/db_admin.md), those options will not be displayed.

If a user is expecting a certain option to be available in the Database Admin interface, but it is not present, it is most likely the case that the user does not have those permissions assigned.

## Web Interface Permissions

When using the InvenTree web interface, certain functions may not be available for a given user, depending on their permissions. In this case, user-interface elements may be disabled, or may be removed.

The web interface often checks for a specific role. Where data is covered by [multiple roles](#overlapping-roles), some elements may be hidden even though the user is able to access the same data via the API.

## API Permissions

When using the InvenTree API, certain endpoints or actions may be inaccessible for a given user, depending on their permissions. Refer to the [API documentation](../api/index.md#user-roles) for more information.

As the API is used extensively within the web interface, this means that many data tables may also be impacted by user permissions.
