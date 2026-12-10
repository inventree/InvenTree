---
title: Project Codes
---

## Project Codes

A project code is a unique identifier assigned to a specific  project, which helps in tracking and organizing project-related activities and resources. It enables easy retrieval of project-related data and facilitates project management and reporting.

### Assigning a Project Code

Project codes can be assigned to various items within the system:

- [Build Orders](../manufacturing/build.md)
- [Purchase Orders](../purchasing/purchase_order.md)
- [Sales Orders](../sales/sales_order.md)
- [Return Orders](../sales/return_order.md)
- [Transfer Orders](../stock/transfer_order.md)
- [Stock Items](../stock/index.md)

By assigning a project code, users can easily track and manage orders and inventory associated with specific projects, enhancing project oversight and resource allocation.

A project code on a stock item can help determine inventory ownership independent of the stock location.

For orders with external companies, which support individual line items, project codes can be assigned at the line item level, allowing for granular tracking of project-related activities. In such cases, the project code assigned to the order itself serves as a default for all line items, unless explicitly overridden at the line item level.

### Managing Project Codes

Management of project codes (such as creating or editing codes) is accessed via the [settings page](../settings/global.md). Select the *Project Codes* tab to access project code configuration options:

{{ image("settings/project_codes.png", "Project Codes") }}

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ globalsetting("PROJECT_CODES_ENABLED") }}

#### Enable Project Code Support

By default, project code support is disabled. Select the *Enable Project Codes* option to enable support for this feature

## Assigning Project Codes

Project codes can be assigned to an order or stock item when it is created, or at any later stage by editing it. If project code support is enabled, a *Project Code* field is available in the create and edit forms:

{{ image("purchasing/assign_project_code.png", "Assign Project Code") }}

On the stock item details page, the assigned project code is displayed only when a project code has been set on the item.

### Propagating Project Codes to Stock Items

When stock items are created from orders, project codes are automatically propagated:

- **Purchase Orders**: Stock items received against a purchase order line item inherit the line item's project code if assigned, otherwise the purchase order's project code, or remains unassigned if neither are set. The project code can be adjusted or cleared in the *Receive Line Items* form at the order level or per line item.
- **Build Orders**: Build outputs created for a build order inherit the build order's assigned project code.

## Filtering by Project Codes

The order and stock item tables can be easily filtered or sorted by project code:

{{ image("purchasing/filter_by_project.png", "Filter by Project Code") }}
