"""Plugin to automatically create build orders for assemblies."""

import functools
import math
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import transaction
from django.utils.translation import gettext_lazy as _

import structlog

import part.models
from build.events import BuildEvents
from build.models import Build
from build.status_codes import BuildStatus, BuildStatusGroups
from InvenTree.tasks import offload_task
from plugin import InvenTreePlugin, call_plugin_function
from plugin.mixins import EventMixin, SettingsMixin

logger = structlog.get_logger('inventree')


class AutoCreateBuildsPlugin(EventMixin, SettingsMixin, InvenTreePlugin):
    """Plugin which automatically creates build orders for assemblies.

    This plugin can be used to automatically create new build orders based on certain events:

    - When a build order is issued, automatically generate child build orders for sub-assemblies

    Build orders are only created for parts which are have insufficient stock to fulfill the order.

    Child build orders can be cascaded further down the BOM tree (see the CASCADE_DEPTH setting).
    Each additional level is processed as a separate background task.

    Optionally, the required quantity can be merged into an existing pending build order
    for the sub-assembly (see the MERGE_BUILDS setting), rather than creating a new one.
    """

    NAME = _('Auto Create Builds')
    SLUG = 'autocreatebuilds'
    AUTHOR = _('InvenTree contributors')
    DESCRIPTION = _('Automatically create build orders for assemblies')
    VERSION = '1.5.0'

    SETTINGS = {
        'CASCADE_DEPTH': {
            'name': _('Cascade Depth'),
            'description': _(
                'How many levels of the sub-assembly tree to generate child build orders for'
            ),
            'validator': [int, MinValueValidator(1)],
            'default': 1,
        },
        'CAP_BUILD_QUANTITY': {
            'name': _('Cap Build Quantity'),
            'description': _(
                'Limit the quantity of each generated build order to the quantity required by the parent build order. '
                'If disabled, the quantity is increased to cover requirements from other open orders'
            ),
            'validator': bool,
            'default': True,
        },
        'MERGE_BUILDS': {
            'name': _('Merge Build Orders'),
            'description': _(
                'Instead of creating a new child build order, increase the quantity of the most recent pending build order for the sub-assembly (if one exists)'
            ),
            'validator': bool,
            'default': False,
        },
    }

    def get_cascade_depth(self) -> int:
        """Return the configured cascade depth (minimum 1)."""
        try:
            depth = int(self.get_setting('CASCADE_DEPTH', backup_value=1))
        except (TypeError, ValueError):
            depth = 1

        return max(depth, 1)

    def get_cap_quantity(self) -> bool:
        """Return whether generated build quantities are capped to the parent build requirement."""
        return bool(self.get_setting('CAP_BUILD_QUANTITY', backup_value=True))

    def get_merge_builds(self) -> bool:
        """Return whether required quantities are merged into existing pending build orders."""
        return bool(self.get_setting('MERGE_BUILDS', backup_value=False))

    def wants_process_event(self, event) -> bool:
        """Return whether given event should be processed or not."""
        return event in [BuildEvents.ISSUED]

    def process_event(self, event, *args, **kwargs):
        """Process the triggered event."""
        build_id = kwargs.get('id')

        if not build_id:
            logger.error('No build ID provided for event', event=event)
            return

        if event == BuildEvents.ISSUED:
            self.create_child_builds(build_id, self.get_cascade_depth())

    def create_child_builds(
        self, build_id: int, depth: int = 1, added_quantity: str | None = None
    ):
        """Generate child build orders for the specified build order.

        This method is idempotent - it can safely be run multiple times
        (or concurrently by multiple workers) for the same build order.

        Arguments:
            build_id: Primary key of the parent build order
            depth: Number of levels of the sub-assembly tree (including this one) to process
            added_quantity: If provided, only process this quantity, which was merged into the build order

        Note: When added_quantity is provided, the processing is *not* idempotent.
        """
        if depth < 1:
            return

        quantity = None

        if added_quantity is not None:
            try:
                quantity = Decimal(added_quantity)
            except (TypeError, ValueError, ArithmeticError):
                logger.error(
                    'Invalid quantity provided',
                    build_id=build_id,
                    quantity=added_quantity,
                )
                return

        with transaction.atomic():
            # Lock the parent build, so that concurrent workers processing
            # the same build order are serialized against each other
            try:
                build = Build.objects.select_for_update().get(pk=build_id)
            except (ValueError, Build.DoesNotExist):
                logger.error('Invalid build ID provided', build_id=build_id)
                return

            if build.status not in BuildStatusGroups.ACTIVE_CODES:
                # Do not generate child builds for a cancelled or completed build
                return

            # Builds which have been created or merged into by this step
            targets = self.process_build(build, quantity)

            if depth <= 1:
                return

            if quantity is None:
                # Also process any existing child builds of this build
                for child_id in build.children.filter(
                    status__in=BuildStatusGroups.ACTIVE_CODES
                ).values_list('pk', flat=True):
                    targets.setdefault(child_id, None)

            # Cascade down to the next level of the sub-assembly tree
            # The tasks are only registered once the changes are committed
            for target_id, target_quantity in targets.items():
                transaction.on_commit(
                    functools.partial(
                        offload_task,
                        call_plugin_function,
                        self.slug,
                        'create_child_builds',
                        target_id,
                        depth - 1,
                        target_quantity,
                        group='plugin',
                        raise_error=False,
                    )
                )

    def get_merged_items(self, build: Build) -> list:
        """Return the BOM items (by PK) for which a quantity has been merged into another build."""
        data = build.get_metadata(self.slug, None)

        if isinstance(data, dict) and isinstance(data.get('merged'), list):
            return data['merged']

        return []

    def set_merged_items(self, build: Build, items: list):
        """Record the BOM items (by PK) for which a quantity has been merged into another build.

        Note: Only the metadata field is updated, to avoid triggering any other save side effects.
        """
        data = build.get_metadata(self.slug, None)

        if not isinstance(data, dict):
            data = {}

        data['merged'] = items
        build.set_metadata(self.slug, data, commit=False)

        Build.objects.filter(pk=build.pk).update(metadata=build.metadata)

    def process_build(
        self, build: Build, added_quantity: Decimal | None = None
    ) -> dict[int, str | None]:
        """Create child build orders for any sub-assemblies which have insufficient stock.

        Arguments:
            build: The build order to process
            added_quantity: If provided, only process this (merged) quantity of the build order

        Returns:
            A dict of the build orders which have been created or merged into,
            mapped to the quantity which needs to be processed further down the tree
            (or None if the entire build order needs to be processed)

        Note: The caller is expected to hold a lock on the provided build order.
        """
        cap_quantity = self.get_cap_quantity()
        merge_builds = self.get_merge_builds()

        merged_items = self.get_merged_items(build)
        targets = {}

        # Iterate through all sub-assemblies for the build order
        for bom_item in build.part.get_bom_items().filter(
            part.models.BomItem.consumable_filter(consumable=False),
            sub_part__assembly=True,
        ):
            subassembly = bom_item.sub_part

            with_variants = bom_item.allow_variants

            if added_quantity is None:
                # Skip if this sub-assembly has already been handled for this build
                # (e.g. the build was previously issued, or this task is being re-run)
                if bom_item.pk in merged_items:
                    continue

                if with_variants:
                    children = build.children.filter(
                        part__in=subassembly.get_descendants(include_self=True)
                    )
                else:
                    children = build.children.filter(part=subassembly)

                if children.exists():
                    continue

            # Total outstanding demand for the sub-assembly, across all open orders:
            # - Unconsumed quantity required by active build orders (including this one)
            # - Unshipped quantity required by open sales orders
            # Note: Allocated stock is still counted in the stock on hand,
            # and also forms part of this demand - so it is not added separately
            demand_quantity = Decimal(
                subassembly.required_order_quantity(include_variants=with_variants)
            )

            # Quantity required for this particular build order
            build_quantity = Decimal(bom_item.get_required_quantity(build.quantity))

            if not build.build_lines.filter(bom_item=bom_item).exists():
                # This build has no line item for the BOM item
                # (e.g. the BOM was modified after the build was created)
                # so its requirement is not included in the total demand
                demand_quantity += build_quantity

            if added_quantity is not None:
                # Only the additional quantity (merged into this build) is being processed
                previous_quantity = Decimal(
                    bom_item.get_required_quantity(
                        max(build.quantity - added_quantity, 0)
                    )
                )
                build_quantity = max(build_quantity - previous_quantity, Decimal(0))

            # Total existing stock for the sub-assembly
            stock_quantity = subassembly.get_stock_count(include_variants=with_variants)

            # Quantity of item already scheduled for production?
            in_production_quantity = subassembly.quantity_being_built

            # Determine if there is sufficient stock for the sub-assembly
            required_quantity = (
                demand_quantity
                + Decimal(subassembly.minimum_stock)
                - Decimal(stock_quantity)
                - Decimal(in_production_quantity)
            )

            if cap_quantity:
                # Do not build more than is required for this particular build order
                # (any shortfall from other orders is not covered by this build)
                required_quantity = min(required_quantity, build_quantity)

            if required_quantity <= 0:
                # No need to build this sub-assembly
                continue

            # Build quantity is an integer field, so round up to avoid under-production
            quantity = math.ceil(required_quantity)

            if merge_builds:
                # Add the required quantity to an existing pending build order
                target = self.merge_into_existing(build, subassembly, quantity)

                if target is not None:
                    target_id, target_quantity = target

                    if target_id in targets:
                        # The same build was merged into more than once (e.g. duplicate BOM lines)
                        previous = targets[target_id]

                        if previous is None or target_quantity is None:
                            target_quantity = None
                        else:
                            target_quantity = str(
                                Decimal(previous) + Decimal(target_quantity)
                            )

                    targets[target_id] = target_quantity

                    if added_quantity is None:
                        merged_items.append(bom_item.pk)
                        self.set_merged_items(build, merged_items)

                    continue

            if child_id := self.create_build(build, subassembly, quantity):
                targets[child_id] = None

        return targets

    def merge_into_existing(
        self, build: Build, subassembly, quantity: int
    ) -> tuple[int, str | None] | None:
        """Increase the quantity of an existing pending build order for the sub-assembly.

        Arguments:
            build: The build order which requires the sub-assembly
            subassembly: The sub-assembly part
            quantity: The quantity to add to the existing build order

        Returns:
            A tuple of the merged build order (PK), and the quantity which needs to be processed
            further down the tree (or None for the entire build order).
            Returns None if no build order could be merged into
        """
        # Find the most recent pending build order for the sub-assembly
        # Lock it, so that concurrent workers do not clobber the quantity
        target = (
            Build.objects
            .select_for_update()
            .filter(part=subassembly, status=BuildStatus.PENDING, external=False)
            .order_by('-pk')
            .first()
        )

        if target is None:
            return None

        # If the target build already has child builds, only the added quantity
        # needs to be processed further down the tree. Otherwise, process the entire build.
        processed = target.children.exists()

        try:
            with transaction.atomic():
                target.quantity += quantity
                target.save()
        except ValidationError as e:
            logger.warning(
                'Could not merge into existing build order',
                build=build.reference,
                target=target.reference,
                error=str(e),
            )
            return None

        logger.info(
            'Merged required quantity into existing build order',
            build=build.reference,
            target=target.reference,
            quantity=quantity,
        )

        return target.pk, str(quantity) if processed else None

    def create_build(self, build: Build, subassembly, quantity: int) -> int | None:
        """Generate a new child build order for the sub-assembly.

        Returns:
            The primary key of the new build order, or None if it could not be created
        """
        try:
            with transaction.atomic():
                child = Build.objects.create(
                    part=subassembly,
                    parent=build,
                    title=f'Generated child build for {build.reference}',
                    project_code=build.project_code,
                    quantity=quantity,
                    responsible=build.responsible,
                    sales_order=build.sales_order,
                    start_date=build.start_date,
                    status=BuildStatus.PENDING,
                    target_date=build.target_date,
                )
        except ValidationError as e:
            # e.g. the sub-assembly is inactive, or has an unvalidated BOM
            logger.warning(
                'Could not create child build order',
                build=build.reference,
                part=subassembly.pk,
                error=str(e),
            )
            return None

        return child.pk
