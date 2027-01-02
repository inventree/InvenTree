---
title: Attachments
---

## Attachments

An *attachment* is a file which has been uploaded and linked to a specific object within InvenTree. Attachments can be used to store additional documentation, images, or other relevant files associated with various InvenTree models.

!!! note "Business Logic"
    Attachments are not used for any core business logic within InvenTree. They are intended to provide additional metadata for objects, which can be useful for documentation, reference, or reporting purposes.

Attachments can be associated with various InvenTree models.

### Attachments Tab

Any model which supports attachments will have an "Attachments" tab on its detail page. This tab displays all attachments associated with that object:

{{ image("concepts/attachments-tab.png", "Order Attachments Example") }}

### Details Panel

If an object has any attachments, they are also listed in a read-only *Attachments* table on the details panel for that object. Click on a file name to preview the file (if a preview is available), or on a link to open it in a new browser tab. To add, edit or delete attachments, use the [attachments tab](#attachments-tab).

## Attachments Types

The following types of attachments are supported:

### File Attachments

File attachments allow users to upload files directly to InvenTree. These files are stored on the server and can be downloaded or viewed by users with appropriate permissions.

### File Preview

Some file types can be previewed directly in the user interface, without downloading the file. To preview a file, click on the file name in the attachments table, or select the *View* action for that row. The preview window also provides options to download the file, or open it in a new browser tab.

The following file types can be previewed:

| File Type | Notes |
| --- | --- |
| Images | Common image formats, such as PNG, JPEG, GIF, WEBP and SVG |
| PDF | |
| Text | Plain text formats, such as TXT, LOG, CSV, JSON, MD, XML and YAML. Limited to files of up to 2 MB |

If a preview is not available for a particular file, the *View* action is not displayed.

!!! info "Custom File Viewers"
    Support for additional file types can be provided by [plugins](../plugins/mixins/ui.md#file-viewers).

### Image Thumbnails

When a file attachment is uploaded, InvenTree automatically determines whether the file is a valid image. If it is, a thumbnail is generated and stored alongside the attachment.

- The thumbnail is created with a reduced image size, while preserving the original aspect ratio.
- Thumbnail generation is performed in the background after upload.
- The `is_image` flag on the attachment record is set to `True` for valid images, and `False` for all other file types.
- If the uploaded file has an image extension but contains invalid or corrupt image data, no thumbnail is generated and `is_image` remains `False`.
- Link attachments (external URLs) are never assigned a thumbnail.

!!! info "Supported Formats"
    Any image format recognised by the [Pillow](https://pillow.readthedocs.io/) library (e.g. PNG, JPEG, GIF, BMP, WEBP) will be treated as a valid image and have a thumbnail generated automatically.

### Link Attachments

Link attachments allow users to associate external URLs with an object. This can be useful for linking to external documentation, resources, or other relevant web content.

## Adding Attachments

To add an attachment to an object, navigate to the object's detail page and click on the "Attachments" tab. From there, you can click the "Add attachment" button to upload a file or the "Add external link" button to add a link.

### Copying Attachments

When duplicating an object which supports attachments, enable the *Copy Attachments* option to copy its attachments to the new object. This option is disabled by default.

The uploaded files are not duplicated - the copied attachments share the original files. Each attachment can still be renamed or deleted without affecting the others, and a file is only deleted when there are no references to it.

### Renaming Attachments

Once a file attachment has been uploaded, it can be renamed by clicking the "Edit" action associated with the attachment. This allows you to change the filename without needing to re-upload the file. The system will handle renaming the file on the server and updating the database record accordingly.
