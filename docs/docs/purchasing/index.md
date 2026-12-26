---
title: Purchasing
---

## Purchasing

InvenTree provides a comprehensive purchasing system designed to streamline the procurement process, manage suppliers, and track purchase orders. The purchasing system is designed to seamlessly control the ingestion of stock items into the InvenTree database, ensuring that all parts are properly accounted for and tracked throughout their lifecycle.

### Purchase Orders

The core of the InvenTree purchasing system is the purchase order (PO). A purchase order is a formal request to a supplier to provide specific parts or materials. Each purchase order is linked to one or more supplier parts, allowing users to easily track the procurement process and manage supplier relationships.

Read more about purchase orders in the [Purchase Order documentation](./purchase_order.md).

### Supplier Parts

InvenTree allows users to define supplier parts, which represent individual pieces or units that are procured from an external vendor. Supplier parts can be linked to specific parts in the InvenTree database, enabling users to easily track the procurement process and manage supplier relationships.

Read more about supplier parts in the [Supplier Parts documentation](./supplier.md#supplier-parts).

### Manufacturer Parts

InvenTree also supports manufacturer parts, which represent parts that are manufactured by a specific vendor. Manufacturer parts may be available from multiple suppliers, and users can easily manage these relationships within the InvenTree system.

Read more about manufacturer parts in the [Manufacturer Parts documentation](./manufacturer.md#manufacturer-parts).

## Manage Suppliers and Manufacturers

[Suppliers](./supplier.md) and [manufacturers](./manufacturer.md) are both types of [company](../concepts/company.md), and are managed in the same way.

!!! info "Permissions"
    **Viewing**, **adding**, **editing** and **deleting** suppliers, manufacturers, supplier parts and manufacturer parts requires the corresponding [Purchase Orders user permissions](../concepts/permissions.md)

### Add Supplier or Manufacturer

From the list of suppliers (or manufacturers), click on the <span class="badge inventree add">{{ icon("plus-circle") }} New Supplier</span> (or <span class="badge inventree add">{{ icon("plus-circle") }} New Manufacturer</span>) button. Fill in the company information (`Company name` and `Company description` are required) then click on <span class="badge inventree confirm">Submit</span>

!!! info "Supplier vs Manufacturer"
    If a manufacturer sells directly to customers, enable both the `is supplier` and `is manufacturer` options. Purchase orders rely exclusively on [supplier parts](./supplier.md#supplier-parts), so parts can only be ordered from a company which is marked as a supplier. These options can also be changed later on.

## Manage Supplier and Manufacturer Parts

Supplier parts and manufacturer parts are managed in the same way, from the following locations:

| Location | Supplier Parts | Manufacturer Parts |
| --- | --- | --- |
| Part detail page | <span class="badge inventree nav side">{{ icon("building") }} Suppliers</span> tab, *Part Suppliers* table | <span class="badge inventree nav side">{{ icon("building") }} Suppliers</span> tab, *Part Manufacturers* table |
| Supplier detail page | <span class="badge inventree nav side">{{ icon("building") }} Supplied Parts</span> tab | - |
| Manufacturer detail page | <span class="badge inventree nav side">{{ icon("building") }} Supplied Parts</span> tab | <span class="badge inventree nav side">{{ icon("building-factory-2") }} Manufactured Parts</span> tab |

### Add Part

From any of the locations above, click on the <span class="badge inventree add">{{ icon("plus-circle") }} New Supplier Part</span> or <span class="badge inventree add">{{ icon("plus-circle") }} New Manufacturer Part</span> button. Fill out the form with the part information then click on <span class="badge inventree confirm">Submit</span>

### Edit Part

From any of the locations above, click on the supplier part or manufacturer part in the table to open the detail page. Click on the {{ icon("edit", color="blue", title="Edit") }} icon next to the image, edit the information, then click on <span class="badge inventree confirm">Submit</span>

### Delete Part

Open the detail page of the supplier part or manufacturer part, then click on the {{ icon("trash", color="red", title="Delete") }} icon next to the image. Review the information for the part to be deleted, confirm the deletion using the checkbox, then click on <span class="badge inventree confirm">Submit</span>

!!! tip "Disable Instead"
    We recommend that you [disable a supplier part](./supplier.md#disable-supplier-part) rather than deleting it.
