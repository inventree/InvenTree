---
title: Part Templates
---

## Part Templates

A *template* part is a part which can have *variants* underneath it. Each variant is a separate part, which references the template part via its *Variant Of* field. This creates an explicit relationship between the template and its variants.

There are various purposes for using part templates, among them:

* Template parts can hold information that can be reused across variants. For example, a template part could be used to define the "base" version of an assembly, with each variant adding (or replacing) particular BOM items.
* Variants can be used as "manufacturing variants" where the variant dictates a particular configuration which a customer can order: a variant might determine the particular options that come with a part, like harnesses, enclosure, color, specs, etc.

!!! tip "Variants vs Revisions"
    Variants and [revisions](./revision.md) are different concepts. Variants represent *different configurations* of the same product, which exist side-by-side. Revisions represent *changes to the same product over time*. Refer to the [comparison table](#variants-vs-revisions) below.

### Variant Tree

The template / variant relationship forms a *tree* of parts:

* Only a part which is marked as a *template* can be selected as the *Variant Of* parent for another part.
* A variant part can itself be marked as a template, allowing variants to be nested to any depth (e.g. *Widget* → *Widget-Blue* → *Widget-Blue-Large*).
* The relationship is subtly different to the category / part relationship. A category groups otherwise unrelated parts, whereas a template groups parts which are interchangeable versions of the same thing.

If a template part is deleted, any variants underneath it are retained, but are no longer linked to a template.

### Template / Variant Functionality

Linking parts in a template / variant relationship enables the following functionality:

| Feature | Description |
| --- | --- |
| **Stock Reporting** | The stock quantity for a template part includes the stock for all variants underneath it. When filtering stock items by part via the API, stock for variant parts is included by default (this can be disabled with the `include_variants=false` query parameter). |
| **Order Requirements** | The quantity required for build orders and sales orders, and the quantity in production, are calculated across the template part and all of its variants. |
| **Serial Numbers** | Serial numbers must be unique across the variant tree. For example, if you have a template part *Widget*, and two variants *Widget-01* and *Widget-02*, any assigned serial numbers must be unique across all of these parts. Refer to the [serial number documentation](../stock/traceability.md#uniqueness-requirements) for more information. |
| **BOM Inheritance** | BOM line items marked as [inherited](../manufacturing/bom.md#inherited-bom-line-items) are automatically included in the BOM of any variant parts. |
| **Variant Stock in BOMs** | A BOM line item can be configured to [allow variants](../manufacturing/bom.md#allow-variants), so that stock of any variant of the specified component can be allocated to a build order. |
| **Sales Order Allocation** | Stock items for any variant of a part can be [allocated](../sales/sales_order.md#allocate-stock-items) against a sales order line item for that part. |
| **Test Templates** | [Test templates](./test.md) defined for a template part also apply to its variants. |
| **Pricing** | [Pricing data](./pricing.md#variant-pricing) for a template part can take into account the pricing of its variants. |
| **Stock Conversion** | A stock item can be [converted](../stock/adjust.md#convert-stock-item) to a different part within the same variant tree. |

### Enable Template Part

Any part can be marked as a *template* part, by setting the *Template* attribute when creating or editing the part.

New parts are created as template parts by default if the `PART_TEMPLATE` [global setting](../settings/global.md#parts) is enabled.

### Create Variant

When a part is marked as a template, the *Variants* panel is displayed on the part detail page. This panel lists all of the variants which exist underneath the template part (including nested variants).

To create a new variant, navigate to the *Variants* panel, open the *Add Parts* menu, and select *Create Part*. This opens the part creation form, with the *Variant Of* field set to the template part, and other fields pre-filled from the template part. Fill out the form and click <span class="badge inventree confirm">Submit</span> to create the variant.

An existing part can also be made a variant by editing the part and setting the *Variant Of* field.

## Variants vs Revisions

InvenTree supports two different ways of relating parts which are "versions" of each other: *variants* and [revisions](./revision.md). They serve different purposes, and behave differently:

| | Variants | Revisions |
| --- | --- | --- |
| **Purpose** | Different configurations of a product, which exist at the same time | Changes to a product over time |
| **Link field** | *Variant Of* (must point to a template part) | *Revision Of* (cannot point to a template part) |
| **Stock** | Template stock includes variant stock | Each revision has separate, independent stock |
| **Order requirements** | Calculated across the variant tree | Calculated separately for each revision |
| **Bill of Materials** | Variants can inherit BOM items from the template | Revisions do not share BOM items with each other |
| **Allocation** | Variant stock can be allocated in place of the template (if allowed) | Stock for one revision cannot be allocated in place of another |
| **Serial numbers** | Unique across the variant tree | Revisions are separate parts, so serial numbers are not shared between them (unless the revisions belong to the same variant tree, or globally unique serial numbers are enabled) |
| **Test templates** | Inherited from the template | Not shared between revisions |

As a rule of thumb:

* Use **variants** when a customer (or a build order) could reasonably accept any one of several options - e.g. the same widget in different colors.
* Use **revisions** when a newer design *replaces* an older one - e.g. revision B of a circuit board, which fixes an issue present in revision A.

The two concepts can be combined. A variant part can have revisions, but a template part cannot. A revision of a variant part must belong to the same template as the original variant, so it is itself a variant of that template. This means it receives all of the variant functionality described above with respect to the template (inherited BOM items, test templates, serial number uniqueness, etc) - but it still does not share stock or BOM items with the other revisions. Refer to the [revision restrictions](./revision.md#revision-restrictions) for more information.
