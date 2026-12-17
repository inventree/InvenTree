---
title: External references
---

## External references (experimental)

Use an external reference to remember an identifier from another system. A reference source defines a namespace, for example an engineering library. A reference associates one value in that namespace with a record in this installation.

### Enable in a test installation

Apply migrations and enable the feature in config.yaml. Merge this entry with any existing flags, then restart the application.

```yaml
flags:
  REFERENCE_SOURCES:
    - condition: boolean
      value: true
```

The default is off. Removing the override hides the normal application panels and disables the reference API. Stored records remain. The Django administration registrations are read-only and separate from this switch.

### Try it

1. Sign in as a staff user. Open Admin Center, Data Management, Reference Sources.
2. Add a source named Example CAD. Keep unique identifiers enabled to reserve each value once within that source.
3. Open a test part and choose External References. Choose Example CAD, enter CAP-001 and add the reference.
4. Add CAP-001-ALT to the same part. The two identifiers may represent alternative drawings. The external application decides what those drawings mean.
5. Try the original CAP-001 on another part using the same source. Expect a duplicate error. An unrelated source may reuse CAP-001.

Use a staff account with view and change permission on the target model. Reference reads are filtered by model permissions. Source names are visible to authenticated users. Use synthetic data until object-level visibility has been reviewed.

Locked links resist editing and deletion. The API rejects deletion of a locked source or one with links. Inactive sources cannot accept new links. If enabling uniqueness fails, review existing duplicates before retrying. Identifier comparison follows database collation, so check case variants before moving between databases. Preserve leading zeroes.

Back up the database before upgrading. Apply migrations before enabling the flag. To roll back visibility remove the override and restart. Reversing the schema migration drops the reference tables, so restore from backup if the data needs recovering.

### API example

Read sources with GET /api/reference/source/. For a local test part numbered 42, list its references with GET /api/reference/?target_model=part.part&target_id=42. Use the actual local IDs for the source and part. Submit the following example to POST /api/reference/ with the usual InvenTree authentication.

```json
{"source": 1, "value": "CAP-001", "target_content_type": "part.part", "target_object_id": 42}
```

An external key identifies a relationship. Importers remain responsible for revision evidence, approvals and merging changes. When moving to another installation, verify the destination record before reusing a link.
