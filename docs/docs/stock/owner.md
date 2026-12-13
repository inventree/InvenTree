---
title: Stock Owner
---

## Stock Owner

Stock locations and stock items can be assigned an *owner*: a user or group that is responsible for that stock. For example, a storage area might be owned by the team that manages it, or a batch of components might be owned by the engineer who requested it.

!!! warning "Owner is not access control"
	The owner is informational only, in the same way as the *Responsible* field on orders. It does **not** restrict which users can view, edit, move or delete stock. Any user with the required [role permissions](../settings/permissions.md#roles) can manage any stock item or location, and can change its owner.

	To control which users can manage stock, use [roles](../settings/permissions.md#roles).

### Owner: Group vs User

An owner can be either a [group](../settings/permissions.md#group) or a [user](../settings/permissions.md#user). When selecting an owner, groups are annotated with the {{ icon("users", title="Users") }} icon and users are annotated with the {{ icon("user", title="User") }} icon:

{{ image("stock/stock_owner_type.png", title="Select stock owner") }}

### Inherited Ownership

An owner does not need to be set on every location and stock item. The *effective* owner is determined as follows:

- **Stock location:** the owner of the location itself, or (if no owner is set) the owner of the closest parent location which has an owner.
- **Stock item:** the owner of the item itself, or (if no owner is set) the effective owner of the item's location.

Inherited ownership is not copied to the child locations or stock items: it is worked out from the location tree each time. This means that:

- Changing the owner of a location changes the effective owner of all sublocations and stock items below it which do not have their own owner.
- Moving a stock item to a different location changes its inherited owner. An owner set directly on the stock item stays with the item when it is moved.

Where the owner is inherited, this is shown on the detail page. For example, a sublocation which inherits its owner from a parent location:

{{ image("stock/stock_location_owner_detail.png", title="Owner inherited from a parent location") }}

And a stock item which inherits its owner from its location:

{{ image("stock/stock_item_owner.png", title="Owner inherited from the stock location") }}

### Set Stock Location Owner

To set the owner of a stock location, open the *Edit Stock Location* form from the location's action menu, select the owner and click *Submit*:

{{ image("stock/stock_location_owner.png", title="Set stock location owner") }}

To remove the owner, clear the *Owner* field. The location then inherits the owner of its parent location (if any).

### Set Stock Item Owner

To set the owner of a stock item, open the *Edit Stock Item* form from the stock item's action menu, and select the owner. Leave the *Owner* field empty for the item to inherit the owner of its location.

### View and Filter by Owner

The stock location and stock item tables include an *Owner* column, which displays the effective owner. Inherited owners are shown in a lighter color, with a tooltip explaining where the owner was inherited from. (The column is hidden by default in the stock item table, and can be shown using the table column selector.)

{{ image("stock/stock_owner_table.png", title="Owner column in the stock location table") }}

The following table filters are available:

| Filter | Description |
| --- | --- |
| Owner | Show locations or stock items with the selected effective owner. A stock item matches if it is owned by the selected owner directly, or if it has no owner and its location is owned by the selected owner. |
| Owned By Me | Show locations or stock items whose effective owner is the current user, or any group the current user belongs to. |

### API Access

The following fields are available via the stock item and stock location API endpoints:

| Field | Description |
| --- | --- |
| `owner` | The owner set directly on the item or location (may be empty). This field can be edited. |
| `effective_owner` | The effective owner (read only), including any inherited owner. |

The stock item and stock location list endpoints also support the `owner` and `owned_by_me` filters described above.

### Plugins

Because the owner is informational, any rules about what the owner *means* for your organization can be implemented by a [plugin](../plugins/index.md). A plugin can:

- Read the owner of a location or stock item, including inherited owners, using the `get_location_owner()` and `get_item_owner()` methods.
- Use the [ValidationMixin](../plugins/mixins/validation.md#model-validation) to reject changes based on ownership, where the rule does not depend on which user makes the change. For example, a plugin could prevent stock owned by one group from being moved into a location owned by a different group.
- Send [notifications](../plugins/mixins/notification.md) to the owner, or include the owner in [reports](../report/index.md).
