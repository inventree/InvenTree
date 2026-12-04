"""Tests for the (informational) owner field of StockItem and StockLocation models."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

import stock.filters
from InvenTree.unit_test import InvenTreeAPITestCase
from stock.models import StockItem, StockLocation
from users.models import Owner


class StockOwnerTest(InvenTreeAPITestCase):
    """Tests for the owner and effective_owner fields, and the owner API filters.

    Location tree (from fixtures):
    - Home (1) -> Bathroom (2), Dining Room (3)
    - Office (4) -> Drawer_1 (5), Drawer_2 (6), Drawer_3 (7)
    """

    fixtures = ['category', 'part', 'company', 'location', 'supplier_part', 'stock']

    roles = ['stock.view', 'stock.change', 'stock_location.view']

    @classmethod
    def setUpTestData(cls):
        """Assign owners to some locations and items."""
        super().setUpTestData()

        cls.other_group = Group.objects.create(name='other_group')

        cls.user_owner = Owner.get_owner(cls.user)
        cls.group_owner = Owner.get_owner(cls.group)
        cls.other_owner = Owner.get_owner(cls.other_group)

        # Office (and therefore Drawer_1 / Drawer_3) is owned by the user's group
        StockLocation.objects.filter(pk=4).update(owner=cls.group_owner)

        # Drawer_2 is owned by a different group
        StockLocation.objects.filter(pk=6).update(owner=cls.other_owner)

        # Item in Bathroom (no location owner) owned directly by the user
        StockItem.objects.filter(pk=2).update(owner=cls.user_owner)

        # Item in Drawer_1 owned directly by the other group (overrides location)
        StockItem.objects.filter(pk=1234).update(owner=cls.other_owner)

    def effective_item_owners(self) -> dict:
        """Return a map of StockItem pk -> effective owner pk, calculated in Python."""
        result = {}

        for item in StockItem.objects.all():
            owner = item.get_item_owner()
            result[item.pk] = owner.pk if owner else None

        return result

    def test_model_helpers(self):
        """Test the get_location_owner and get_item_owner methods."""
        self.assertIsNone(StockLocation.objects.get(pk=1).get_location_owner())
        self.assertIsNone(StockLocation.objects.get(pk=3).get_location_owner())
        self.assertEqual(
            StockLocation.objects.get(pk=5).get_location_owner(), self.group_owner
        )
        self.assertEqual(
            StockLocation.objects.get(pk=6).get_location_owner(), self.other_owner
        )

        owners = self.effective_item_owners()

        self.assertIsNone(owners[1])  # Dining Room, no owner
        self.assertEqual(owners[2], self.user_owner.pk)  # Direct owner
        self.assertEqual(owners[11], self.group_owner.pk)  # Inherited from Office
        self.assertEqual(owners[100], self.group_owner.pk)  # Inherited (Drawer_3)
        self.assertEqual(owners[1234], self.other_owner.pk)  # Direct owner wins

        # Items which are not "in stock" still inherit from their location
        self.assertEqual(owners[102], self.group_owner.pk)  # quantity = 0

        # Items with no location have no inherited owner
        item = StockItem.objects.get(pk=100)
        item.location = None
        item.save()
        self.assertIsNone(item.get_item_owner())

    def test_annotations_match_model(self):
        """The database annotations must match the Python implementation."""
        items = StockItem.objects.annotate(
            effective_owner=stock.filters.annotate_item_owner()
        )

        expected = self.effective_item_owners()

        for item in items:
            self.assertEqual(item.effective_owner, expected[item.pk], f'item {item.pk}')

        locations = StockLocation.objects.annotate(
            effective_owner=stock.filters.annotate_location_owner()
        )

        for loc in locations:
            owner = loc.get_location_owner()
            self.assertEqual(loc.effective_owner, owner.pk if owner else None)

    def test_api_fields(self):
        """Test the effective_owner field in the API."""
        data = self.get(reverse('api-stock-detail', kwargs={'pk': 11})).data
        self.assertIsNone(data['owner'])
        self.assertEqual(data['effective_owner'], self.group_owner.pk)

        data = self.get(reverse('api-stock-detail', kwargs={'pk': 1234})).data
        self.assertEqual(data['owner'], self.other_owner.pk)
        self.assertEqual(data['effective_owner'], self.other_owner.pk)

        data = self.get(reverse('api-location-detail', kwargs={'pk': 7})).data
        self.assertIsNone(data['owner'])
        self.assertEqual(data['effective_owner'], self.group_owner.pk)

        data = self.get(reverse('api-location-detail', kwargs={'pk': 2})).data
        self.assertIsNone(data['effective_owner'])

        # The list endpoint also provides the field
        data = self.get(reverse('api-stock-list'), {'limit': 5}).data['results']
        for row in data:
            self.assertIn('effective_owner', row)

    def stock_pks(self, **params) -> set:
        """Return the set of StockItem pks returned by the list API."""
        data = self.get(reverse('api-stock-list'), params).data
        return {row['pk'] for row in data}

    def location_pks(self, **params) -> set:
        """Return the set of StockLocation pks returned by the list API."""
        data = self.get(reverse('api-location-list'), params).data
        return {row['pk'] for row in data}

    def test_owner_filter(self):
        """Test the 'owner' filter, which matches the effective owner."""
        expected = self.effective_item_owners()

        for owner in [self.user_owner, self.group_owner, self.other_owner]:
            pks = self.stock_pks(owner=owner.pk)
            self.assertEqual(
                pks, {pk for pk, o in expected.items() if o == owner.pk}, str(owner)
            )

        # Direct owner OR (no direct owner AND inherited from location)
        pks = self.stock_pks(owner=self.group_owner.pk)
        self.assertIn(11, pks)
        self.assertIn(100, pks)
        self.assertNotIn(1234, pks)  # In an owned location, but has its own owner
        self.assertNotIn(2, pks)

        self.assertEqual(self.location_pks(owner=self.group_owner.pk), {4, 5, 7})
        self.assertEqual(self.location_pks(owner=self.other_owner.pk), {6})
        self.assertEqual(self.location_pks(owner=self.user_owner.pk), set())

    def test_owned_by_me_filter(self):
        """Test the 'owned_by_me' filter, which matches the user and their groups."""
        expected = self.effective_item_owners()
        mine = {self.user_owner.pk, self.group_owner.pk}

        owned = self.stock_pks(owned_by_me=True)
        not_owned = self.stock_pks(owned_by_me=False)

        self.assertEqual(owned, {pk for pk, o in expected.items() if o in mine})
        self.assertEqual(not_owned, set(expected.keys()) - owned)
        self.assertIn(2, owned)  # Owned by the user directly
        self.assertIn(11, owned)  # Owned by the user's group (via location)
        self.assertNotIn(1234, owned)

        # Items without any owner are "not mine"
        self.assertIn(1, not_owned)

        self.assertEqual(self.location_pks(owned_by_me=True), {4, 5, 7})
        self.assertEqual(self.location_pks(owned_by_me=False), {1, 2, 3, 6})

    def test_owner_is_informational(self):
        """Ownership does not restrict access to stock items.

        A user with the required role can edit an item owned by another group.
        """
        url = reverse('api-stock-detail', kwargs={'pk': 1234})
        self.assertEqual(StockItem.objects.get(pk=1234).owner, self.other_owner)

        self.patch(url, {'batch': 'NOT-MY-BATCH'}, expected_code=200)
        self.assertEqual(StockItem.objects.get(pk=1234).batch, 'NOT-MY-BATCH')

        # The owner can be changed by any user with the "change" role
        self.patch(url, {'owner': self.user_owner.pk}, expected_code=200)
        self.assertEqual(StockItem.objects.get(pk=1234).owner, self.user_owner)


class OwnerDeleteTest(InvenTreeAPITestCase):
    """Tests for the Owner delete signal handler."""

    def test_delete_without_owner(self):
        """Deleting a user or group without a matching Owner must not fail."""
        user = get_user_model().objects.create_user(username='no_owner')
        group = Group.objects.create(name='no_owner_group')

        for obj in [user, group]:
            Owner.get_owner(obj).delete()
            self.assertIsNone(Owner.get_owner(obj))

            # Previously raised AttributeError
            obj.delete()

        # Deleting a user with an Owner removes the Owner too
        user = get_user_model().objects.create_user(username='with_owner')
        owner_pk = Owner.get_owner(user).pk
        user.delete()
        self.assertFalse(Owner.objects.filter(pk=owner_pk).exists())
