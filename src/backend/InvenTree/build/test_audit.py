"""Audit log tests for the Build model."""

from django.db.models import F
from django.urls import reverse

from audit.models import AuditLogEntry
from build.models import Build
from build.status_codes import BuildStatus
from build.test_build import BuildTestBase
from InvenTree.unit_test import InvenTreeAPITestCase

ACTION = AuditLogEntry.Action


def build_entries(build_pk, **filters):
    """Return audit entries recorded against a Build (by PK)."""
    return AuditLogEntry.objects.filter(
        content_type=Build.get_content_type(), object_pk=str(build_pk), **filters
    )


class BuildAuditTest(BuildTestBase):
    """Tests for audit history of Build objects."""

    def updates(self):
        """Return UPDATE entries for the test build (oldest first)."""
        return build_entries(self.build.pk, action=ACTION.UPDATE).order_by('pk')

    def test_create(self):
        """Creating a build order is recorded."""
        entry = build_entries(self.build.pk, action=ACTION.CREATE).get()

        self.assertEqual(entry.changes_dict['reference'][1], self.build.reference)
        self.assertEqual(entry.object_repr, self.build.reference)

        # Derived / tree fields are not recorded
        for field in ['reference_int', 'lft', 'rght', 'tree_id', 'level']:
            self.assertNotIn(field, entry.changes_dict)

    def test_status_change(self):
        """Status transitions (e.g. issuing the build) are recorded."""
        self.build.issue_build()

        entry = self.updates().last()

        self.assertEqual(
            entry.changes_dict['status'],
            [BuildStatus.PENDING.value, BuildStatus.PRODUCTION.value],
        )

    def test_complete_output(self):
        """The 'completed' quantity (updated via an F() expression) is recorded as a number."""
        self.build.issue_build()

        completed = self.build.completed

        self.build.complete_build_output(self.output_1, None)
        self.build.refresh_from_db()

        self.assertEqual(self.build.completed, completed + self.output_1.quantity)

        [entry] = [e for e in self.updates() if 'completed' in e.changes_dict]

        self.assertEqual(
            entry.changes_dict['completed'], [completed, self.build.completed]
        )
        self.assertNotIn('F(', str(entry.changes))

    def test_expression_update(self):
        """Saving any field as an F() expression records the resolved value."""
        self.build.priority = 5
        self.build.save()

        self.build.priority = F('priority') + 3
        self.build.save(update_fields=['priority'])

        entry = self.updates().last()
        self.assertEqual(entry.changes_dict, {'priority': [5, 8]})

        # An expression which does not change the value is not recorded
        n = self.updates().count()

        self.build.priority = F('priority') + 0
        self.build.save(update_fields=['priority'])

        self.assertEqual(self.updates().count(), n)

    def test_failed_save_not_recorded(self):
        """A deferred (expression) entry from a failed save is not attached to a later save."""
        from django.core.exceptions import FieldError
        from django.db import transaction

        self.build.priority = F('not_a_field') + 1

        with self.assertRaises(FieldError), transaction.atomic():
            self.build.save(update_fields=['priority'])

        # Subsequent save of an unrelated field
        self.build.refresh_from_db()
        self.build.title = 'New title'
        self.build.save()

        entry = self.updates().last()
        self.assertEqual(list(entry.changes_dict.keys()), ['title'])

    def test_delete_reparents_children(self):
        """Deleting a build re-parents its child builds - and the change is recorded."""
        child = Build.objects.create(
            part=self.assembly, quantity=1, reference='BO-9001', parent=self.build
        )

        grandchild = Build.objects.create(
            part=self.assembly, quantity=1, reference='BO-9002', parent=child
        )

        child_pk = child.pk
        child.delete()

        grandchild.refresh_from_db()
        self.assertEqual(grandchild.parent, self.build)

        entry = build_entries(grandchild.pk, action=ACTION.UPDATE).get()
        self.assertEqual(entry.changes_dict['parent'], [child_pk, self.build.pk])


class BuildAuditAPITest(InvenTreeAPITestCase):
    """Tests for build audit history via the API."""

    fixtures = ['category', 'part', 'location', 'bom', 'build', 'build_line', 'stock']

    roles = ['build.view', 'build.add', 'build.change']

    def test_edit_via_api(self):
        """Edits made via the API are recorded against the user, and shown in the history."""
        build = Build.objects.get(pk=1)

        self.patch(
            reverse('api-build-detail', kwargs={'pk': build.pk}),
            {'title': 'Updated title', 'priority': 7},
        )

        entry = build_entries(build.pk, action=ACTION.UPDATE).get()

        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.changes_dict['title'][1], 'Updated title')
        self.assertEqual(entry.changes_dict['priority'][1], 7)

        history = self.get(
            reverse('api-audit-log-list'),
            {'model_type': 'build.build', 'model_id': build.pk},
        ).data

        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['model_label'], 'Build Order')

    def test_edit_allocation_to_zero(self):
        """Editing a BuildItem to zero quantity deletes it and records a single STOCK_DEALLOCATED event."""
        from build.models import BuildItem
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        build = Build.objects.get(pk=1)
        line = build.build_lines.filter(bom_item__sub_part__trackable=False).first()
        stock_item = StockItem.objects.create(part=line.bom_item.sub_part, quantity=50)

        # Creating a new allocation with quantity=0 is still rejected
        self.post(
            reverse('api-build-item-list'),
            {'build_line': line.pk, 'stock_item': stock_item.pk, 'quantity': 0},
            expected_code=400,
        )

        allocation = BuildItem.objects.create(
            build_line=line, stock_item=stock_item, quantity=10
        )
        detail_url = reverse('api-build-item-detail', kwargs={'pk': allocation.pk})

        # Negative quantities are still rejected
        self.patch(detail_url, {'quantity': -1}, expected_code=400)
        self.assertTrue(BuildItem.objects.filter(pk=allocation.pk).exists())

        n = AuditLogEntry.objects.filter(
            content_type=StockItem.get_content_type(), object_pk=str(stock_item.pk)
        ).count()

        # Editing quantity to 0 deletes the allocation
        self.patch(detail_url, {'quantity': 0}, expected_code=200)
        self.assertFalse(BuildItem.objects.filter(pk=allocation.pk).exists())

        # Records a single STOCK_DEALLOCATED event with the pre-edit quantity
        [entry] = list(
            AuditLogEntry.objects.filter(
                content_type=StockItem.get_content_type(), object_pk=str(stock_item.pk)
            ).order_by('pk')[n:]
        )
        self.assertEqual(entry.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.additional_data['deltas']['buildorder']['pk'], build.pk)
        self.assertEqual(entry.additional_data['deltas']['quantity'], 10.0)


class BuildStockAuditTest(BuildTestBase):
    """Stock operations performed by a build order record a single audit entry per stock item."""

    def stock_entries(self, item, n=0):
        """Return the audit entries for a stock item (after the first n entries)."""
        from stock.models import StockItem

        return list(
            AuditLogEntry.objects.filter(
                content_type=StockItem.get_content_type(), object_pk=str(item.pk)
            ).order_by('pk')[n:]
        )

    def test_create_output(self):
        """Creating build outputs records a single CREATE entry for each output."""
        from part.models import Part
        from stock.status_codes import StockHistoryCode

        # An assembly without any trackable components
        assembly = Part.objects.create(
            name='Simple Assembly', description='An assembly', assembly=True
        )
        build = Build.objects.create(part=assembly, quantity=5, reference='BO-9876')

        outputs = build.create_build_output(5, user=self.user)

        for output in outputs:
            [entry] = self.stock_entries(output)

            self.assertEqual(entry.action, ACTION.CREATE)
            self.assertEqual(entry.event_type, StockHistoryCode.BUILD_OUTPUT_CREATED)
            self.assertEqual(entry.actor, self.user)
            self.assertEqual(
                entry.additional_data['deltas']['buildorder']['pk'], build.pk
            )

    def test_create_serialized_outputs(self):
        """Creating serialized build outputs records a single CREATE entry for each output."""
        from stock.status_codes import StockHistoryCode

        self.build.part.trackable = True
        self.build.part.save()

        outputs = self.build.create_build_output(
            3, serials=['1001', '1002', '1003'], user=self.user
        )

        self.assertEqual(outputs.count(), 3)

        for output in outputs:
            [entry] = self.stock_entries(output)

            self.assertEqual(entry.event_type, StockHistoryCode.BUILD_OUTPUT_CREATED)
            self.assertEqual(entry.changes_dict['serial'][1], output.serial)

    def test_consume(self):
        """Consuming allocated stock records a single entry for each affected item."""
        from build.models import BuildItem
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        BuildItem.objects.create(
            build_line=self.line_1, stock_item=self.stock_1_1, quantity=3
        )
        BuildItem.objects.create(
            build_line=self.line_1, stock_item=self.stock_1_2, quantity=10
        )

        n_1 = len(self.stock_entries(self.stock_1_1))
        n_2 = len(self.stock_entries(self.stock_1_2))

        self.build.complete_allocations(
            BuildItem.objects.filter(build_line__build=self.build), user=self.user
        )

        # Fully consumed item
        [entry] = self.stock_entries(self.stock_1_1, n_1)

        self.assertEqual(entry.event_type, StockHistoryCode.BUILD_CONSUMED)
        self.assertEqual(entry.changes_dict['consumed_by'], [None, self.build.pk])
        self.assertEqual(entry.actor, self.user)

        # Partially consumed item (split)
        [entry] = self.stock_entries(self.stock_1_2, n_2)

        self.assertEqual(entry.event_type, StockHistoryCode.SPLIT_CHILD_ITEM)
        self.assertEqual(entry.changes_dict['quantity'], ['100.00000', '90.00000'])

        # The split item is created (and consumed)
        split = StockItem.objects.get(parent=self.stock_1_2)

        [entry] = self.stock_entries(split)

        self.assertEqual(entry.action, ACTION.CREATE)
        self.assertEqual(entry.event_type, StockHistoryCode.BUILD_CONSUMED)
        self.assertEqual(entry.changes_dict['consumed_by'][1], self.build.pk)

    def test_complete_output(self):
        """Completing a build output records a single entry."""
        from stock.status_codes import StockHistoryCode

        self.build.issue_build()

        n = len(self.stock_entries(self.output_1))

        self.build.complete_build_output(self.output_1, self.user)

        [entry] = self.stock_entries(self.output_1, n)

        self.assertEqual(entry.event_type, StockHistoryCode.BUILD_OUTPUT_COMPLETED)
        self.assertEqual(entry.changes_dict['is_building'], [True, False])

    def test_scrap_output(self):
        """Scrapping a build output records a single entry."""
        from stock.models import StockLocation
        from stock.status_codes import StockHistoryCode, StockStatus

        self.build.issue_build()

        location = StockLocation.objects.create(name='Scrap')

        n = len(self.stock_entries(self.output_1))

        self.build.scrap_build_output(
            self.output_1,
            self.output_1.quantity,
            location,
            user=self.user,
            notes='Scrapped',
            discard_allocations=True,
        )

        [entry] = self.stock_entries(self.output_1, n)

        self.assertEqual(entry.event_type, StockHistoryCode.BUILD_OUTPUT_REJECTED)
        self.assertEqual(entry.notes, 'Scrapped')
        self.assertEqual(
            entry.changes_dict['status'],
            [StockStatus.OK.value, StockStatus.REJECTED.value],
        )

    def test_consume_install(self):
        """Consuming trackable stock (installed into an output) records an entry for both items."""
        from build.models import BuildItem
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        component = StockItem.objects.create(
            part=self.sub_part_3, quantity=1, serial='SN-1'
        )

        BuildItem.objects.create(
            build_line=self.line_3,
            stock_item=component,
            quantity=1,
            install_into=self.output_1,
        )

        n_component = len(self.stock_entries(component))
        n_output = len(self.stock_entries(self.output_1))

        self.build.complete_allocations(
            BuildItem.objects.filter(stock_item=component), user=self.user
        )

        [entry] = self.stock_entries(component, n_component)

        self.assertEqual(entry.event_type, StockHistoryCode.INSTALLED_INTO_ASSEMBLY)
        self.assertEqual(entry.changes_dict['belongs_to'], [None, self.output_1.pk])
        self.assertEqual(
            entry.additional_data['deltas']['buildorder']['pk'], self.build.pk
        )

        # Nothing changed for the output itself - the event is recorded regardless
        [entry] = self.stock_entries(self.output_1, n_output)

        self.assertEqual(entry.event_type, StockHistoryCode.INSTALLED_CHILD_ITEM)
        self.assertEqual(entry.changes_dict, {})
        self.assertEqual(
            entry.additional_data['deltas']['stockitem']['pk'], component.pk
        )

    def test_consume_install_multiple(self):
        """Installing multiple components into one output records an entry for each."""
        from build.models import BuildItem
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        components = [
            StockItem.objects.create(part=self.sub_part_3, quantity=1, serial=serial)
            for serial in ['SN-1', 'SN-2']
        ]

        for component in components:
            BuildItem.objects.create(
                build_line=self.line_3,
                stock_item=component,
                quantity=1,
                install_into=self.output_1,
            )

        n_output = len(self.stock_entries(self.output_1))

        self.build.complete_allocations(
            BuildItem.objects.filter(stock_item__in=components), user=self.user
        )

        entries = self.stock_entries(self.output_1, n_output)

        self.assertEqual(len(entries), 2)

        for entry in entries:
            self.assertEqual(entry.event_type, StockHistoryCode.INSTALLED_CHILD_ITEM)

        self.assertEqual(
            sorted(
                entry.additional_data['deltas']['stockitem']['pk'] for entry in entries
            ),
            sorted(component.pk for component in components),
        )

    def test_allocate_edit_deallocate_untracked(self):
        """Creating, editing and deleting an untracked BuildItem records audit events on the StockItem."""
        from build.models import BuildItem
        from stock.status_codes import StockHistoryCode

        n = len(self.stock_entries(self.stock_1_2))

        allocation = BuildItem.objects.create(
            build_line=self.line_1, stock_item=self.stock_1_2, quantity=10
        )

        # No-op save should not record an extra entry
        allocation.save()

        # Edit allocated quantity
        allocation.quantity = 25
        allocation.save()

        # Deallocate
        allocation.delete()

        allocated, edited, deallocated = self.stock_entries(self.stock_1_2, n)

        self.assertEqual(allocated.event_type, StockHistoryCode.STOCK_ALLOCATED)
        self.assertEqual(allocated.event_label, 'Stock allocated')
        self.assertEqual(
            allocated.additional_data['deltas']['buildorder']['pk'], self.build.pk
        )
        self.assertEqual(allocated.additional_data['deltas']['quantity'], 10.0)
        self.assertNotIn('build_output', allocated.additional_data['deltas'])

        self.assertEqual(edited.event_type, StockHistoryCode.STOCK_ALLOCATION_EDITED)
        self.assertEqual(edited.event_label, 'Stock allocation edited')
        self.assertEqual(
            edited.additional_data['deltas']['buildorder']['pk'], self.build.pk
        )
        self.assertEqual(edited.additional_data['deltas']['previous_quantity'], 10.0)
        self.assertEqual(edited.additional_data['deltas']['new_quantity'], 25.0)

        self.assertEqual(deallocated.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(deallocated.event_label, 'Stock deallocated')
        self.assertEqual(
            deallocated.additional_data['deltas']['buildorder']['pk'], self.build.pk
        )
        self.assertEqual(deallocated.additional_data['deltas']['quantity'], 25.0)

    def test_allocate_edit_deallocate_tracked(self):
        """Tracked BuildItem allocations include the build output in audit deltas."""
        from build.models import BuildItem
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        component = StockItem.objects.create(
            part=self.sub_part_3, quantity=1, serial='TRK-1'
        )
        n = len(self.stock_entries(component))

        allocation = BuildItem.objects.create(
            build_line=self.line_3,
            stock_item=component,
            quantity=1,
            install_into=self.output_1,
        )

        # Reassign to a different build output
        allocation.install_into = self.output_2
        allocation.save()

        allocation.delete()

        allocated, edited, deallocated = self.stock_entries(component, n)

        self.assertEqual(allocated.event_type, StockHistoryCode.STOCK_ALLOCATED)
        self.assertEqual(
            allocated.additional_data['deltas']['buildorder']['pk'], self.build.pk
        )
        self.assertEqual(
            allocated.additional_data['deltas']['build_output']['pk'], self.output_1.pk
        )
        self.assertEqual(allocated.additional_data['deltas']['quantity'], 1.0)

        self.assertEqual(edited.event_type, StockHistoryCode.STOCK_ALLOCATION_EDITED)
        self.assertEqual(
            edited.additional_data['deltas']['previous_build_output']['pk'],
            self.output_1.pk,
        )
        self.assertEqual(
            edited.additional_data['deltas']['build_output']['pk'], self.output_2.pk
        )
        self.assertEqual(edited.additional_data['deltas']['quantity'], 1.0)

        self.assertEqual(deallocated.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(
            deallocated.additional_data['deltas']['build_output']['pk'],
            self.output_2.pk,
        )

    def test_allocate_stock_bulk_and_deallocate(self):
        """Bulk allocate_stock (create & increment) and deallocate_stock record audit events."""
        from stock.status_codes import StockHistoryCode

        n = len(self.stock_entries(self.stock_1_2))

        # Initial bulk allocation (creates BuildItem)
        self.build.allocate_stock([
            {'build_line': self.line_1, 'stock_item': self.stock_1_2, 'quantity': 10}
        ])

        # Second bulk allocation against the same line & item (increments existing BuildItem)
        self.build.allocate_stock([
            {'build_line': self.line_1, 'stock_item': self.stock_1_2, 'quantity': 15}
        ])

        # Bulk deallocate
        self.build.deallocate_stock(build_line=self.line_1)

        allocated, edited, deallocated = self.stock_entries(self.stock_1_2, n)

        self.assertEqual(allocated.event_type, StockHistoryCode.STOCK_ALLOCATED)
        self.assertEqual(allocated.additional_data['deltas']['quantity'], 10.0)

        self.assertEqual(edited.event_type, StockHistoryCode.STOCK_ALLOCATION_EDITED)
        self.assertEqual(edited.additional_data['deltas']['previous_quantity'], 10.0)
        self.assertEqual(edited.additional_data['deltas']['new_quantity'], 25.0)

        self.assertEqual(deallocated.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(deallocated.additional_data['deltas']['quantity'], 25.0)

    def test_trim_allocated_stock(self):
        """Trimming over-allocated stock records edited and deallocated events."""
        from build.models import BuildItem
        from stock.status_codes import StockHistoryCode

        # line_1 requires 50 (10 * 5); allocate 3 + 60 = 63 across two stock items
        BuildItem.objects.create(
            build_line=self.line_1, stock_item=self.stock_1_1, quantity=3
        )
        BuildItem.objects.create(
            build_line=self.line_1, stock_item=self.stock_1_2, quantity=60
        )

        n_1 = len(self.stock_entries(self.stock_1_1))
        n_2 = len(self.stock_entries(self.stock_1_2))

        self.build.trim_allocated_stock()

        # First item (qty 3) is fully deallocated; second item (qty 60) is trimmed by 10 -> 50
        [entry_1] = self.stock_entries(self.stock_1_1, n_1)
        self.assertEqual(entry_1.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(entry_1.additional_data['deltas']['quantity'], 3.0)

        [entry_2] = self.stock_entries(self.stock_1_2, n_2)
        self.assertEqual(entry_2.event_type, StockHistoryCode.STOCK_ALLOCATION_EDITED)
        self.assertEqual(entry_2.additional_data['deltas']['previous_quantity'], 60.0)
        self.assertEqual(entry_2.additional_data['deltas']['new_quantity'], 50.0)

    def test_scrap_output_discard_allocations(self):
        """Scrapping a build output with discard_allocations records STOCK_DEALLOCATED."""
        from build.models import BuildItem
        from stock.models import StockItem, StockLocation
        from stock.status_codes import StockHistoryCode

        self.build.issue_build()
        component = StockItem.objects.create(
            part=self.sub_part_3, quantity=1, serial='SCRAP-1'
        )
        BuildItem.objects.create(
            build_line=self.line_3,
            stock_item=component,
            quantity=1,
            install_into=self.output_1,
        )

        n = len(self.stock_entries(component))
        location = StockLocation.objects.create(name='Scrap Bin')

        self.build.scrap_build_output(
            self.output_1,
            self.output_1.quantity,
            location,
            user=self.user,
            discard_allocations=True,
        )

        [entry] = self.stock_entries(component, n)
        self.assertEqual(entry.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(
            entry.additional_data['deltas']['build_output']['pk'], self.output_1.pk
        )

    def test_cascade_deletes(self):
        """Deleting a Build logs deallocation on surviving stock, but deleting a StockItem does not."""
        from build.models import BuildItem
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        # Deleting a StockItem with an allocation must not log STOCK_DEALLOCATED
        temp_stock = StockItem.objects.create(part=self.sub_part_1, quantity=5)
        BuildItem.objects.create(
            build_line=self.line_1, stock_item=temp_stock, quantity=2
        )
        temp_pk = temp_stock.pk
        temp_stock.delete()

        dealloc_entries = AuditLogEntry.objects.filter(
            content_type=StockItem.get_content_type(),
            object_pk=str(temp_pk),
            event_type=StockHistoryCode.STOCK_DEALLOCATED,
        )
        self.assertFalse(dealloc_entries.exists())

        # Deleting a Build must log STOCK_DEALLOCATED on the surviving StockItem
        other_build = Build.objects.create(
            part=self.assembly, quantity=1, reference='BO-9999'
        )
        other_line = other_build.build_lines.get(bom_item=self.bom_item_1)
        BuildItem.objects.create(
            build_line=other_line, stock_item=self.stock_1_2, quantity=4
        )
        n = len(self.stock_entries(self.stock_1_2))

        other_build_pk = other_build.pk
        other_build.delete()

        [entry] = self.stock_entries(self.stock_1_2, n)
        self.assertEqual(entry.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(
            entry.additional_data['deltas']['buildorder']['pk'], other_build_pk
        )
        self.assertEqual(
            entry.additional_data['deltas']['buildorder']['str'], 'BO-9999'
        )
        self.assertEqual(entry.additional_data['deltas']['quantity'], 4.0)

    def test_auto_allocate_and_cancel(self):
        """Auto-allocating and cancelling a build order record allocation events."""
        from stock.status_codes import StockHistoryCode

        n = len(self.stock_entries(self.stock_1_2))

        self.build.auto_allocate_untracked_stock(interchangeable=True)
        self.build.cancel_build(user=self.user, remove_allocated_stock=False)

        entries = self.stock_entries(self.stock_1_2, n)
        self.assertEqual(
            [e.event_type for e in entries],
            [StockHistoryCode.STOCK_ALLOCATED, StockHistoryCode.STOCK_DEALLOCATED],
        )
        self.assertEqual(entries[1].actor, self.user)

    def test_reassign_stock_item(self):
        """Reassigning a BuildItem to a different StockItem logs deallocated on old and allocated on new."""
        from build.models import BuildItem
        from stock.status_codes import StockHistoryCode

        allocation = BuildItem.objects.create(
            build_line=self.line_1, stock_item=self.stock_1_1, quantity=2
        )

        n_old = len(self.stock_entries(self.stock_1_1))
        n_new = len(self.stock_entries(self.stock_1_2))

        allocation.stock_item = self.stock_1_2
        allocation.save()

        [dealloc] = self.stock_entries(self.stock_1_1, n_old)
        self.assertEqual(dealloc.event_type, StockHistoryCode.STOCK_DEALLOCATED)
        self.assertEqual(dealloc.additional_data['deltas']['quantity'], 2.0)

        [alloc] = self.stock_entries(self.stock_1_2, n_new)
        self.assertEqual(alloc.event_type, StockHistoryCode.STOCK_ALLOCATED)
        self.assertEqual(alloc.additional_data['deltas']['quantity'], 2.0)

    def test_allocation_audit_disabled_and_edge_cases(self):
        """Allocation audit helpers handle disabled auditlog and edge cases cleanly."""
        from django.db.models.signals import post_save

        from auditlog.context import disable_auditlog

        from build.models import BuildItem, BuildLine
        from stock.allocations import (
            record_allocations_created,
            record_allocations_edited,
        )
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        n = len(self.stock_entries(self.stock_1_2))

        with disable_auditlog():
            allocation = BuildItem.objects.create(
                build_line=self.line_1, stock_item=self.stock_1_2, quantity=5
            )
            record_allocations_created([allocation])
            record_allocations_edited([(allocation, 3)])
            allocation.quantity = 8
            allocation.save()
            allocation.delete()

        self.assertEqual(self.stock_entries(self.stock_1_2, n), [])

        # Editing helper skips unchanged quantities
        allocation = BuildItem.objects.create(
            build_line=self.line_1, stock_item=self.stock_1_2, quantity=5
        )
        n = len(self.stock_entries(self.stock_1_2))
        record_allocations_edited([(allocation, 5)])
        self.assertEqual(self.stock_entries(self.stock_1_2, n), [])

        # Missing stock_item on bulk creation is safely ignored
        record_allocations_created([
            BuildItem(build_line=self.line_1, stock_item=None, quantity=1)
        ])

        # post_save with created=False and no pre_save snapshot is a no-op
        post_save.send(sender=BuildItem, instance=allocation, created=False)
        self.assertEqual(self.stock_entries(self.stock_1_2, n), [])

        # Missing previous DB row on update re-inserts cleanly without an edit entry
        allocation.quantity = 6
        BuildItem.objects.filter(pk=allocation.pk).delete()
        allocation.save()
        self.assertEqual(
            [
                e
                for e in self.stock_entries(self.stock_1_2, n)
                if e.event_type == StockHistoryCode.STOCK_ALLOCATION_EDITED
            ],
            [],
        )

        # Stale BuildItem whose StockItem was deleted in DB is safely ignored on delete
        temp_stock = StockItem.objects.create(part=self.sub_part_1, quantity=5)
        temp_alloc = BuildItem.objects.create(
            build_line=self.line_1, stock_item=temp_stock, quantity=2
        )
        stale_alloc = BuildItem.objects.get(pk=temp_alloc.pk)
        StockItem.objects.filter(pk=temp_stock.pk).delete()
        stale_alloc.delete()

        # Stale BuildItem whose BuildLine was deleted in DB still records against StockItem
        temp_build = Build.objects.create(
            part=self.assembly, quantity=1, reference='BO-9998'
        )
        temp_line = temp_build.build_lines.get(bom_item=self.bom_item_1)
        line_alloc = BuildItem.objects.create(
            build_line=temp_line, stock_item=self.stock_1_2, quantity=3
        )
        stale_line_alloc = BuildItem.objects.get(pk=line_alloc.pk)
        BuildLine.objects.filter(pk=temp_line.pk).delete()
        n = len(self.stock_entries(self.stock_1_2))
        record_allocations_created([stale_line_alloc])
        [entry] = self.stock_entries(self.stock_1_2, n)
        self.assertEqual(entry.event_type, StockHistoryCode.STOCK_ALLOCATED)
        self.assertNotIn('buildorder', entry.additional_data['deltas'])

        # Clearing and re-setting install_into records previous / new build_output deltas
        tracked_alloc = BuildItem.objects.create(
            build_line=self.line_1,
            stock_item=self.stock_1_2,
            quantity=1,
            install_into=self.output_1,
        )
        n_comp = len(self.stock_entries(self.stock_1_2))
        tracked_alloc.install_into = None
        tracked_alloc.save()
        tracked_alloc.install_into = self.output_2
        tracked_alloc.save()

        cleared, reassigned = self.stock_entries(self.stock_1_2, n_comp)
        self.assertEqual(
            cleared.additional_data['deltas']['previous_build_output']['pk'],
            self.output_1.pk,
        )
        self.assertNotIn('build_output', cleared.additional_data['deltas'])
        self.assertNotIn('previous_build_output', reassigned.additional_data['deltas'])
        self.assertEqual(
            reassigned.additional_data['deltas']['build_output']['pk'], self.output_2.pk
        )

    def test_create_serialized_outputs_auto_allocate(self):
        """Creating serialized outputs with auto_allocate=True records STOCK_ALLOCATED events."""
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        self.build.part.trackable = True
        self.build.part.save()

        component = StockItem.objects.create(
            part=self.sub_part_3, quantity=1, serial='AUTO-TRK-1'
        )
        n = len(self.stock_entries(component))

        outputs = self.build.create_build_output(
            1, serials=['AUTO-TRK-1'], auto_allocate=True, user=self.user
        )
        output = outputs.get()

        [entry] = self.stock_entries(component, n)
        self.assertEqual(entry.event_type, StockHistoryCode.STOCK_ALLOCATED)
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(
            entry.additional_data['deltas']['buildorder']['pk'], self.build.pk
        )
        self.assertEqual(
            entry.additional_data['deltas']['build_output']['pk'], output.pk
        )
        self.assertEqual(entry.additional_data['deltas']['quantity'], 1.0)

    def test_auto_allocate_tracked_stock(self):
        """Auto-allocating tracked stock against existing serialized outputs records STOCK_ALLOCATED."""
        from stock.models import StockItem
        from stock.status_codes import StockHistoryCode

        self.build.part.trackable = True
        self.build.part.save()

        output = self.build.create_build_output(
            1, serials=['AUTO-TRK-2'], auto_allocate=False, user=self.user
        ).get()
        component = StockItem.objects.create(
            part=self.sub_part_3, quantity=1, serial='AUTO-TRK-2'
        )
        n = len(self.stock_entries(component))

        self.build.auto_allocate_stock(item_type=Build.BuildItemTypes.TRACKED)

        [entry] = self.stock_entries(component, n)
        self.assertEqual(entry.event_type, StockHistoryCode.STOCK_ALLOCATED)
        self.assertEqual(
            entry.additional_data['deltas']['buildorder']['pk'], self.build.pk
        )
        self.assertEqual(
            entry.additional_data['deltas']['build_output']['pk'], output.pk
        )
        self.assertEqual(entry.additional_data['deltas']['quantity'], 1.0)
