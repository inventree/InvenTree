---
title: Stock Test Result
---

## Stock Test Result

Stock items which are associated with a [testable part](../part/index.md#testable) can have associated test data - this is particularly useful for tracking unit testing / commissioning / acceptance data against a serialized stock item.

The master "Part" record for the stock item can define multiple [test templates](../part/test.md), against which test data can be uploaded. Every test result must be linked to a test template, defined either for the part itself or for one of its [template parts](../part/template.md). A test result cannot be recorded for a test which does not have a matching template.

{{ image("stock/test_results.png", title="Stock Item Test Results") }}

### Test Result Fields

#### Test Template

The *template* field links to a [Part Test Template](../part/test.md#part-test-templates) object. Each test result instance must link to a test template.

When uploading test results via the API, the name of the test can be provided (in the `test` field) instead of the template ID. The name is matched against the [test key](../part/test.md#test-key) of the templates available for the part, and an error is returned if no matching template is found.

#### Result

Boolean pass/fail status of the test.

#### Value

Optional value uploaded as part of the test data. For example if the test is to record the firmware version of a programmed device, the version number can be added here.

#### Notes

Optional field available for extra notes.

#### Attachment

A given test result may require an attached file which contains extra test information.

#### User and Date

The user who uploaded the test result, and the date and time it was uploaded, are recorded automatically. These fields cannot be edited (except when [importing data](../concepts/data_import.md)).

### Test Station Data

If the {{ globalsetting("TEST_STATION_DATA", short=True) }} setting is enabled, the following additional fields are available for each test result:

| Field | Description |
| --- | --- |
| Test Station | The identifier of the test station (or machine) where the test was performed |
| Started | The date and time at which the test was started |
| Finished | The date and time at which the test was finished |

The *Finished* time cannot be earlier than the *Started* time. These fields are hidden in the test result table and form when the setting is disabled.

### Test Result Validation

When a test result is uploaded, it is checked against the requirements of the linked [test template](../part/test.md#test-template-parameters):

- If the template is marked as *Requires Value*, a *Value* must be provided
- If the template is marked as *Requires Attachment*, an *Attachment* must be uploaded
- If the template defines a list of *Choices*, the *Value* must be one of the specified choices

A test result which does not meet these requirements is rejected.

### Multiple Test Results

Multiple results can be uploaded against the same test name. In cases where multiple test results are uploaded, the most recent value is used to determine the pass/fail status of the test. It is useful to keep all test records as a given test might be required to run multiple times, if (for example) it fails the first time and then something must be fixed before running the test again.

### Test Results Across Stock Items

- When a stock item is split (for example, when part of the quantity is moved to a new location), or serialized into individual items, any existing test results are copied to the new stock items.
- When stock items are [merged](./adjust.md#merge-stock), only the test results of the item which the others are merged *into* are kept. By default, stock items cannot be merged if the test results of the other items [would be lost](./adjust.md#merging-test-results).
- Test results for any stock items [installed](./tracking.md#installed-stock-items) inside a stock item can be displayed in its test result table, using the *Include Installed* filter. In [test reports](../report/report.md), results from installed items can also be included - a result recorded against the stock item itself always takes priority over a result (for the same test) from an installed item.

### Recording a Passing Result

For a test which does not have a passing result, and which does not require a value or attachment (or have a list of choices), the *Pass Test* action in the test result table can be used to quickly record a passing result for that test.

### Reporting

For any information regarding the reporting architecture, please refer to the [Report Generation](../report/report.md) page.

### Automated Test Integration

The stock item testing framework is especially useful when integrating with an automated acceptance testing framework. Test results can be uploaded using the [InvenTree API](../api/index.md) or the [InvenTree Python Interface](../api/python/index.md).

!!! info "Example"
	You design and sell a temperature sensor which needs to be calibrated before it can be sold. An automated calibration tool sets the offset in the device, and uploads a test result to the InvenTree database.
