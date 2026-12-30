"""Unit testing for the company app API functions."""

from datetime import timedelta
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.test import override_settings
from django.urls import reverse

from common.models import Note
from company.models import (
    Address,
    Company,
    Contact,
    ManufacturerPart,
    SupplierPart,
    SupplierPriceBreak,
)
from InvenTree.unit_test import InvenTreeAPITestCase
from part.models import Part
from users.permissions import check_user_permission


def create_note(instance, content='<p>Some notes</p>'):
    """Helper: attach a Note to a model instance for duplication tests."""
    return Note.objects.create(
        model_type=ContentType.objects.get_for_model(type(instance)),
        model_id=instance.pk,
        title='Original Note',
        content=content,
    )


class CompanyTest(InvenTreeAPITestCase):
    """Series of tests for the Company DRF API."""

    roles = ['purchase_order.add', 'purchase_order.change']

    @classmethod
    def setUpTestData(cls):
        """Perform initialization for the unit test class."""
        super().setUpTestData()

        # Create some company objects to work with
        cls.acme = Company.objects.create(
            name='ACME', description='Supplier', is_customer=False, is_supplier=True
        )
        Company.objects.create(
            name='Drippy Cup Co.',
            description='Customer',
            is_customer=True,
            is_supplier=False,
        )
        Company.objects.create(
            name='Sippy Cup Emporium', description='Another supplier'
        )

    def test_company_list(self):
        """Test the list API endpoint for the Company model."""
        url = reverse('api-company-list')

        # There should be three companies
        response = self.get(url)
        self.assertEqual(len(response.data), 3)

        data = {'is_customer': True}

        # There should only be one customer
        response = self.get(url, data)
        self.assertEqual(len(response.data), 1)

        data = {'is_supplier': True}

        # There should be two suppliers
        response = self.get(url, data)
        self.assertEqual(len(response.data), 2)

    def test_company_internal(self):
        """Test the 'is_internal' field and filter."""
        url = reverse('api-company-list')

        self.assertEqual(len(self.get(url, {'is_internal': True}).data), 0)

        response = self.post(
            url,
            {'name': 'Our Company', 'is_internal': True, 'is_supplier': False},
            expected_code=201,
        )
        self.assertTrue(response.data['is_internal'])
        pk = response.data['pk']

        response = self.get(url, {'is_internal': True})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], pk)

        self.assertEqual(len(self.get(url, {'is_internal': False}).data), 3)

        # Only an internal company can be selected as the default
        setting_url = reverse(
            'api-global-setting-detail',
            kwargs={'key': 'INVENTREE_DEFAULT_INTERNAL_COMPANY'},
        )

        self.patch(setting_url, {'value': self.acme.pk}, expected_code=400)
        self.patch(setting_url, {'value': pk}, expected_code=200)

    def test_company_detail(self):
        """Tests for the Company detail endpoint."""
        url = reverse('api-company-detail', kwargs={'pk': self.acme.pk})
        response = self.get(url, expected_code=200)

        self.assertIn('name', response.data.keys())
        self.assertEqual(response.data['name'], 'ACME')

        # Change the name of the company
        # Note we should not have the correct permissions (yet)
        data = response.data

        # Update the name and set the currency to a valid value
        data['name'] = 'ACMOO'
        data['currency'] = 'NZD'

        response = self.patch(url, data, expected_code=200)

        self.assertEqual(response.data['name'], 'ACMOO')
        self.assertEqual(response.data['currency'], 'NZD')

    def test_company_search(self):
        """Test search functionality in company list."""
        url = reverse('api-company-list')
        data = {'search': 'cup'}
        response = self.get(url, data)
        self.assertEqual(len(response.data), 2)

    def test_company_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a Company via the API.

        CompanySerializer declares its 'duplicate' options with copy_notes=True,
        so notes should be copied by default (i.e. without explicitly requesting it).
        """
        url = reverse('api-company-list')

        create_note(self.acme)

        response = self.post(
            url,
            {
                'name': 'ACME Duplicate',
                'description': 'Duplicate of ACME',
                'duplicate': {'original': self.acme.pk},
            },
            expected_code=201,
        )

        duplicate = Company.objects.get(pk=response.data['pk'])
        assert duplicate is not None
        self.assertEqual(duplicate.notes.count(), 1)
        note = duplicate.notes.first()
        assert note is not None
        self.assertEqual(note.content, '<p>Some notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            url,
            {
                'name': 'ACME Duplicate No Notes',
                'description': 'Duplicate of ACME without notes',
                'duplicate': {'original': self.acme.pk, 'copy_notes': False},
            },
            expected_code=201,
        )
        no_notes_duplicate = Company.objects.get(pk=response.data['pk'])
        self.assertEqual(no_notes_duplicate.notes.count(), 0)

    def test_company_create(self):
        """Test that we can create a company via the API!"""
        url = reverse('api-company-list')

        # Name is required
        response = self.post(url, {'description': 'A description!'}, expected_code=400)

        # Minimal example, checking default values
        response = self.post(
            url,
            {'name': 'My API Company', 'description': 'A company created via the API'},
            expected_code=201,
        )

        self.assertTrue(response.data['is_supplier'])
        self.assertFalse(response.data['is_customer'])
        self.assertFalse(response.data['is_manufacturer'])

        self.assertEqual(response.data['currency'], 'USD')

        # Maximal example, specify values
        response = self.post(
            url,
            {
                'name': 'Another Company',
                'description': 'Also created via the API!',
                'currency': 'AUD',
                'is_supplier': False,
                'is_manufacturer': True,
                'is_customer': True,
            },
            expected_code=201,
        )

        self.assertEqual(response.data['currency'], 'AUD')
        self.assertFalse(response.data['is_supplier'])
        self.assertTrue(response.data['is_customer'])
        self.assertTrue(response.data['is_manufacturer'])

        # Attempt to create with invalid currency
        response = self.post(
            url,
            {'name': 'A name', 'description': 'A description', 'currency': 'POQD'},
            expected_code=400,
        )

        self.assertIn('currency', response.data)

    def test_company_active(self):
        """Test that the 'active' value and filter works."""
        Company.objects.filter(active=False).update(active=True)
        n = Company.objects.count()

        url = reverse('api-company-list')

        self.assertEqual(
            len(self.get(url, data={'active': True}, expected_code=200).data), n
        )
        self.assertEqual(
            len(self.get(url, data={'active': False}, expected_code=200).data), 0
        )

        # Set one company to inactive
        c = Company.objects.first()
        c.active = False
        assert c is not None
        c.save()

        self.assertEqual(
            len(self.get(url, data={'active': True}, expected_code=200).data), n - 1
        )
        self.assertEqual(
            len(self.get(url, data={'active': False}, expected_code=200).data), 1
        )

    def test_company_parameters(self):
        """Test for annotation of 'parameters' field in Company API."""
        url = reverse('api-company-list')

        response = self.get(url, expected_code=200)

        self.assertGreater(len(response.data), 0)

        # Default = not included
        for result in response.data:
            self.assertNotIn('parameters', result)

        # Exclude parameters
        response = self.get(url, {'parameters': 'false'}, expected_code=200)

        self.assertGreater(len(response.data), 0)

        for result in response.data:
            self.assertNotIn('parameters', result)

        # Include parameters
        response = self.get(url, {'parameters': 'true'}, expected_code=200)

        self.assertGreater(len(response.data), 0)

        for result in response.data:
            self.assertIn('parameters', result)


class ContactTest(InvenTreeAPITestCase):
    """Tests for the Contact models."""

    roles = ['purchase_order.view']

    @classmethod
    def setUpTestData(cls):
        """Perform init for this test class."""
        super().setUpTestData()

        # Create some companies
        companies = [
            Company(name=f'Company {idx}', description='Some company')
            for idx in range(3)
        ]

        Company.objects.bulk_create(companies)

        contacts = []

        # Create some contacts
        for cmp in Company.objects.all():
            contacts += [
                Contact(company=cmp, name=f'My name {idx}') for idx in range(3)
            ]

        Contact.objects.bulk_create(contacts)

        cls.url = reverse('api-contact-list')

    def test_list(self):
        """Test company list API endpoint."""
        # List all results
        response = self.get(self.url, {}, expected_code=200)

        self.assertEqual(len(response.data), 9)

        for result in response.data:
            for key in ['name', 'email', 'pk', 'company']:
                self.assertIn(key, result)

        # Filter by particular company
        for cmp in Company.objects.all():
            response = self.get(self.url, {'company': cmp.pk}, expected_code=200)

            self.assertEqual(len(response.data), 3)

    def test_create(self):
        """Test that we can create a new Contact object via the API."""
        n = Contact.objects.count()

        company = Company.objects.first()
        assert company

        # Without required permissions, creation should fail
        self.post(
            self.url, {'company': company.pk, 'name': 'Joe Bloggs'}, expected_code=403
        )

        self.assignRole('return_order.add')

        self.post(
            self.url, {'company': company.pk, 'name': 'Joe Bloggs'}, expected_code=201
        )

        self.assertEqual(Contact.objects.count(), n + 1)

    def test_edit(self):
        """Test that we can edit a Contact via the API."""
        # Get the first contact
        contact = Contact.objects.first()
        assert contact

        # Use this contact in the tests
        url = reverse('api-contact-detail', kwargs={'pk': contact.pk})

        # Retrieve detail view
        data = self.get(url, expected_code=200).data

        for key in ['pk', 'name', 'role']:
            self.assertIn(key, data)

        self.patch(url, {'role': 'model'}, expected_code=403)

        self.assignRole('purchase_order.change')

        self.patch(url, {'role': 'x'}, expected_code=200)

        # Get the contact again
        contact = Contact.objects.first()
        assert contact is not None
        self.assertEqual(contact.role, 'x')

    def test_delete(self):
        """Tests that we can delete a Contact via the API."""
        # Get the last contact
        contact = Contact.objects.first()
        assert contact

        url = reverse('api-contact-detail', kwargs={'pk': contact.pk})

        # Delete (without required permissions)
        self.delete(url, expected_code=403)

        self.assignRole('sales_order.delete')

        self.delete(url, expected_code=204)

        # Try to access again (gone!)
        self.get(url, expected_code=404)


class AddressTest(InvenTreeAPITestCase):
    """Test cases for Address API endpoints."""

    roles = ['purchase_order.view']

    @classmethod
    def setUpTestData(cls):
        """Perform initialization for this test class."""
        super().setUpTestData()
        cls.num_companies = 3
        cls.num_addr = 3
        # Create some companies
        companies = [
            Company(name=f'Company {idx}', description='Some company')
            for idx in range(cls.num_companies)
        ]

        Company.objects.bulk_create(companies)

        addresses = []

        # Create some contacts
        for cmp in Company.objects.all():
            addresses += [
                Address(company=cmp, title=f'Address no. {idx}')
                for idx in range(cls.num_addr)
            ]

        cls.url = reverse('api-address-list')

        Address.objects.bulk_create(addresses)

    def test_list(self):
        """Test listing all addresses without filtering."""
        response = self.get(self.url, expected_code=200)

        self.assertEqual(len(response.data), self.num_companies * self.num_addr)

    def test_filter_list(self):
        """Test listing addresses filtered on company."""
        company = Company.objects.first()
        assert company

        response = self.get(self.url, {'company': company.pk}, expected_code=200)

        self.assertEqual(len(response.data), self.num_addr)

    def test_create(self):
        """Test creating a new address."""
        company = Company.objects.first()
        assert company

        self.post(self.url, {'company': company.pk, 'title': 'HQ'}, expected_code=403)

        self.assignRole('purchase_order.add')

        self.post(self.url, {'company': company.pk, 'title': 'HQ'}, expected_code=201)

    def test_get(self):
        """Test that objects are properly returned from a get."""
        addr = Address.objects.first()
        assert addr

        url = reverse('api-address-detail', kwargs={'pk': addr.pk})
        response = self.get(url, expected_code=200)

        self.assertEqual(response.data['pk'], addr.pk)

        for key in [
            'title',
            'line1',
            'line2',
            'postal_code',
            'postal_city',
            'province',
            'country',
            'phone',
            'email',
        ]:
            self.assertIn(key, response.data)

    def test_edit(self):
        """Test editing an Address object."""
        addr = Address.objects.first()
        assert addr

        url = reverse('api-address-detail', kwargs={'pk': addr.pk})

        self.patch(url, {'title': 'Hello'}, expected_code=403)

        self.assignRole('purchase_order.change')
        self.assertTrue(check_user_permission(self.user, Address, 'change'))

        self.patch(url, {'title': 'World'}, expected_code=200)

        data = self.get(url, expected_code=200).data

        self.assertEqual(data['title'], 'World')

    def test_phone_email(self):
        """Test setting the phone and email fields for an Address."""
        addr = Address.objects.first()
        assert addr

        url = reverse('api-address-detail', kwargs={'pk': addr.pk})

        self.assignRole('purchase_order.change')

        # Fields are optional, and blank by default
        data = self.get(url, expected_code=200).data
        self.assertEqual(data['phone'], '')
        self.assertEqual(data['email'], '')

        # Invalid email address is rejected
        response = self.patch(url, {'email': 'not-an-email'}, expected_code=400)
        self.assertIn('email', response.data)

        data = self.patch(
            url,
            {'phone': '+61 2 1234 5678', 'email': 'shipping@example.com'},
            expected_code=200,
        ).data

        self.assertEqual(data['phone'], '+61 2 1234 5678')
        self.assertEqual(data['email'], 'shipping@example.com')

        # Search by phone number and email address
        for term in ['1234 5678', 'shipping@example']:
            response = self.get(self.url, {'search': term}, expected_code=200)
            self.assertEqual(len(response.data), 1)
            self.assertEqual(response.data[0]['pk'], addr.pk)

        # Fields can be cleared
        data = self.patch(url, {'phone': '', 'email': ''}, expected_code=200).data
        self.assertEqual(data['phone'], '')
        self.assertEqual(data['email'], '')

    def test_delete(self):
        """Test deleting an object."""
        addr = Address.objects.first()
        assert addr

        url = reverse('api-address-detail', kwargs={'pk': addr.pk})

        self.delete(url, expected_code=403)

        # Assign role, check permission
        self.assertFalse(check_user_permission(self.user, Address, 'delete'))
        self.assignRole('purchase_order.delete')
        self.assertTrue(check_user_permission(self.user, Address, 'delete'))

        self.delete(url, expected_code=204)

        self.get(url, expected_code=404)


class ManufacturerTest(InvenTreeAPITestCase):
    """Series of tests for the Manufacturer DRF API."""

    fixtures = [
        'category',
        'part',
        'location',
        'company',
        'manufacturer_part',
        'supplier_part',
    ]

    roles = ['part.add', 'part.change', 'purchase_order.view']

    def test_barcode_hash_read_only(self):
        """The 'barcode_hash' field cannot be changed via the ManufacturerPart API."""
        part = ManufacturerPart.objects.first()
        assert part is not None
        self.assertEqual(part.barcode_hash, '')

        url = reverse('api-manufacturer-part-detail', kwargs={'pk': part.pk})

        # The 'barcode_hash' value is ignored, other fields are updated
        data = self.patch(
            url, {'barcode_hash': 'abc123', 'description': 'Updated'}, expected_code=200
        ).data

        self.assertEqual(data['barcode_hash'], '')
        self.assertEqual(data['description'], 'Updated')

        part.refresh_from_db()
        self.assertEqual(part.barcode_hash, '')

    def test_manufacturer_part_list(self):
        """Test the ManufacturerPart API list functionality."""
        url = reverse('api-manufacturer-part-list')

        # There should be three manufacturer parts
        response = self.get(url)
        self.assertEqual(len(response.data), 3)

        # Create manufacturer part
        data = {'part': 1, 'manufacturer': 7, 'MPN': 'MPN_TEST'}
        response = self.post(url, data, expected_code=201)
        self.assertEqual(response.data['MPN'], 'MPN_TEST')

        # Filter by manufacturer
        data = {'manufacturer': 7}
        response = self.get(url, data)
        self.assertEqual(len(response.data), 3)

        # Filter by part
        data = {'part': 5}
        response = self.get(url, data)
        self.assertEqual(len(response.data), 2)

    def test_manufacturer_part_detail(self):
        """Tests for the ManufacturerPart detail endpoint."""
        mp = ManufacturerPart.objects.first()
        assert mp is not None

        self.assertIsNotNone(mp)

        url = reverse('api-manufacturer-part-detail', kwargs={'pk': mp.pk})

        response = self.get(url)
        self.assertEqual(response.data['MPN'], 'MPN123')

        # Change the MPN
        data = {'MPN': 'MPN-TEST-123'}

        response = self.patch(url, data)
        self.assertEqual(response.data['MPN'], 'MPN-TEST-123')

    def test_manufacturer_part_search(self):
        """Test search functionality in manufacturer list."""
        url = reverse('api-manufacturer-part-list')
        data = {'search': 'MPN'}
        response = self.get(url, data)
        self.assertEqual(len(response.data), 3)

    def test_manufacturer_part_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a ManufacturerPart via the API.

        ManufacturerPartSerializer declares its 'duplicate' options with
        copy_notes=True, so notes should be copied by default.
        """
        url = reverse('api-manufacturer-part-list')

        original = ManufacturerPart.objects.first()
        assert original is not None
        self.assertIsNotNone(original)

        create_note(original)

        response = self.post(
            url,
            {
                'part': original.part.pk,
                'manufacturer': original.manufacturer.pk,
                'MPN': 'MPN_DUPLICATE',
                'duplicate': {'original': original.pk},
            },
            expected_code=201,
        )

        duplicate = ManufacturerPart.objects.get(pk=response.data['pk'])
        assert duplicate is not None
        self.assertEqual(duplicate.notes.count(), 1)
        note = duplicate.notes.first()
        assert note is not None
        self.assertEqual(note.content, '<p>Some notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            url,
            {
                'part': original.part.pk,
                'manufacturer': original.manufacturer.pk,
                'MPN': 'MPN_DUPLICATE_NO_NOTES',
                'duplicate': {'original': original.pk, 'copy_notes': False},
            },
            expected_code=201,
        )
        no_notes_duplicate = ManufacturerPart.objects.get(pk=response.data['pk'])
        self.assertEqual(no_notes_duplicate.notes.count(), 0)

    def test_supplier_part_create(self):
        """Test a SupplierPart can be created via the API."""
        url = reverse('api-supplier-part-list')

        # Create a manufacturer part
        response = self.post(
            reverse('api-manufacturer-part-list'),
            {
                'part': 1,
                'manufacturer': 7,
                'MPN': 'PART_NUMBER',
                'link': 'https://www.axel-larsson.se/Exego.aspx?p_id=341&ArtNr=0804020E',
            },
            expected_code=201,
        )

        pk = response.data['pk']

        # Create a supplier part (associated with the new manufacturer part)
        data = {
            'part': 1,
            'supplier': 1,
            'SKU': 'SKU_TEST',
            'manufacturer_part': pk,
            'link': 'https://www.axel-larsson.se/Exego.aspx?p_id=341&ArtNr=0804020E',
        }

        response = self.post(url, data)

        # Check link is not modified
        self.assertEqual(
            response.data['link'],
            'https://www.axel-larsson.se/Exego.aspx?p_id=341&ArtNr=0804020E',
        )

        # Check link is not modified
        self.assertEqual(
            response.data['link'],
            'https://www.axel-larsson.se/Exego.aspx?p_id=341&ArtNr=0804020E',
        )

    def test_output_options(self):
        """Test the output options for SupplierPart detail."""
        self.run_output_test(
            reverse('api-manufacturer-part-list'),
            ['part_detail', 'manufacturer_detail', ('pretty', 'pretty_name')],
            assert_subset=True,
        )


class SupplierPartTest(InvenTreeAPITestCase):
    """Unit tests for the SupplierPart API endpoints."""

    fixtures = [
        'category',
        'part',
        'location',
        'company',
        'manufacturer_part',
        'supplier_part',
    ]

    roles = ['part.add', 'part.change', 'part.add', 'purchase_order.change']

    def test_supplier_part_list(self):
        """Test the SupplierPart API list functionality."""
        url = reverse('api-supplier-part-list')

        # Return *all* SupplierParts
        response = self.get(url, {}, expected_code=200)

        self.assertEqual(len(response.data), SupplierPart.objects.count())

        # Filter by Supplier reference
        for supplier in Company.objects.filter(is_supplier=True):
            response = self.get(url, {'supplier': supplier.pk}, expected_code=200)
            self.assertEqual(len(response.data), supplier.supplied_parts.count())

        # Filter by Part reference
        expected = {1: 4, 25: 2}

        for pk, n in expected.items():
            response = self.get(url, {'part': pk}, expected_code=200)
            self.assertEqual(len(response.data), n)

    def test_parameter_exporter_context(self):
        """The parameter exporter must forward the serializer context.

        Without the request context, query flags (e.g. supplier_detail) are ignored
        and the user's view permissions are not applied to embedded model data.
        """
        url = reverse('api-supplier-part-list')

        names = {sp.supplier.name for sp in SupplierPart.objects.all() if sp.supplier}
        self.assertGreater(len(names), 0)

        def do_export(plugin):
            with self.export_data(
                url,
                {'supplier_detail': True, 'manufacturer_detail': True},
                export_plugin=plugin,
            ) as data_file:
                text = data_file.read()
                return text.decode() if isinstance(text, bytes) else text

        # Part view only: SupplierPart is visible, but Company is not
        self.clearRoles()
        self.assignRole('part.view')

        for plugin in ['inventree-exporter', 'parameter-exporter']:
            text = do_export(plugin)
            for name in names:
                self.assertNotIn(f',{name},', text, f'{plugin} leaked {name}')

        # With Company view permission, supplier data is exported
        self.assignRole('purchase_order.view')

        for plugin in ['inventree-exporter', 'parameter-exporter']:
            text = do_export(plugin)
            self.assertTrue(any(f',{name},' in text for name in names), plugin)

    def test_supplier_part_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a SupplierPart via the API.

        SupplierPartSerializer declares its 'duplicate' options with
        copy_notes=True, so notes should be copied by default.
        """
        url = reverse('api-supplier-part-list')

        original = SupplierPart.objects.first()
        assert original is not None
        self.assertIsNotNone(original)

        create_note(original)

        response = self.post(
            url,
            {
                'part': original.part.pk,
                'supplier': original.supplier.pk,
                'SKU': 'SKU_DUPLICATE',
                'duplicate': {'original': original.pk},
            },
            expected_code=201,
        )

        duplicate = SupplierPart.objects.get(pk=response.data['pk'])
        assert duplicate is not None
        self.assertEqual(duplicate.notes.count(), 1)
        note = duplicate.notes.first()
        assert note is not None
        self.assertEqual(note.content, '<p>Some notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            url,
            {
                'part': original.part.pk,
                'supplier': original.supplier.pk,
                'SKU': 'SKU_DUPLICATE_NO_NOTES',
                'duplicate': {'original': original.pk, 'copy_notes': False},
            },
            expected_code=201,
        )
        no_notes_duplicate = SupplierPart.objects.get(pk=response.data['pk'])
        self.assertEqual(no_notes_duplicate.notes.count(), 0)

    def test_output_options(self):
        """Test the output options for SupplierPart detail."""
        sp = SupplierPart.objects.all().first()
        assert sp is not None
        self.run_output_test(
            reverse('api-supplier-part-detail', kwargs={'pk': sp.pk}),
            [
                'part_detail',
                'supplier_detail',
                'manufacturer_detail',
                ('pretty', 'pretty_name'),
            ],
        )

    def test_available(self):
        """Tests for updating the 'available' field."""
        url = reverse('api-supplier-part-list')

        # Should fail when sending an invalid 'available' field
        response = self.post(
            url,
            {'part': 1, 'supplier': 2, 'SKU': 'QQ', 'available': 'not a number'},
            expected_code=400,
        )

        self.assertIn('A valid number is required', str(response.data))

        # Create a SupplierPart without specifying available quantity
        response = self.post(
            url, {'part': 1, 'supplier': 2, 'SKU': 'QQ'}, expected_code=201
        )

        sp = SupplierPart.objects.get(pk=response.data['pk'])

        self.assertIsNone(sp.availability_updated)
        self.assertEqual(sp.available, 0)

        # Now, *update* the available quantity via the API
        self.patch(
            reverse('api-supplier-part-detail', kwargs={'pk': sp.pk}),
            {'available': 1234},
            expected_code=200,
        )

        sp.refresh_from_db()
        self.assertIsNotNone(sp.availability_updated)
        self.assertEqual(sp.available, 1234)

        # Updating only the available quantity does not trigger a pricing update
        with (
            override_settings(TESTING_PRICING=True),
            mock.patch.object(Part, 'schedule_pricing_update') as schedule,
        ):
            self.patch(
                reverse('api-supplier-part-detail', kwargs={'pk': sp.pk}),
                {'available': 4321},
                expected_code=200,
            )

        schedule.assert_not_called()
        sp.refresh_from_db()
        self.assertEqual(sp.available, 4321)

        # Editing the available quantity again moves the update date forward,
        # even if the value does not change
        previous = sp.availability_updated
        assert previous is not None
        SupplierPart.objects.filter(pk=sp.pk).update(
            availability_updated=previous - timedelta(days=7)
        )

        self.patch(
            reverse('api-supplier-part-detail', kwargs={'pk': sp.pk}),
            {'available': 4321},
            expected_code=200,
        )

        sp.refresh_from_db()
        self.assertGreaterEqual(sp.availability_updated, previous)

        # Editing other fields does not change the update date
        updated = sp.availability_updated
        self.patch(
            reverse('api-supplier-part-detail', kwargs={'pk': sp.pk}),
            {'note': 'A new note'},
            expected_code=200,
        )
        sp.refresh_from_db()
        self.assertEqual(sp.availability_updated, updated)

        # The list can be ordered by available quantity
        url_list = reverse('api-supplier-part-list')
        for sku, quantity in [('AV-1', 50), ('AV-2', 5), ('AV-3', 500)]:
            self.post(
                url_list,
                {'part': 1, 'supplier': 2, 'SKU': sku, 'available': quantity},
                expected_code=201,
            )

        for ordering, expected in [
            ('available', ['AV-2', 'AV-1', 'AV-3']),
            ('-available', ['AV-3', 'AV-1', 'AV-2']),
        ]:
            response = self.get(
                url_list, {'supplier': 2, 'ordering': ordering}, expected_code=200
            )
            skus = [r['SKU'] for r in response.data if r['SKU'].startswith('AV-')]
            self.assertEqual(skus, expected)

        # A negative quantity is rejected
        self.patch(
            reverse('api-supplier-part-detail', kwargs={'pk': sp.pk}),
            {'available': -1},
            expected_code=400,
        )
        sp.refresh_from_db()
        self.assertEqual(sp.available, 4321)

        # We should also be able to create a SupplierPart with initial 'available' quantity
        response = self.post(
            url,
            {'part': 1, 'supplier': 2, 'SKU': 'QQQ', 'available': 999},
            expected_code=201,
        )

        sp = SupplierPart.objects.get(pk=response.data['pk'])
        self.assertEqual(sp.available, 999)
        self.assertIsNotNone(sp.availability_updated)

    def test_lead_time_days(self):
        """Tests for the 'lead_time_days' field."""
        list_url = reverse('api-supplier-part-list')

        # Lead time is optional, and defaults to null (unknown)
        response = self.post(
            list_url, {'part': 1, 'supplier': 2, 'SKU': 'LT-1'}, expected_code=201
        )
        self.assertIn('lead_time_days', response.data)
        self.assertIsNone(response.data['lead_time_days'])

        sp = SupplierPart.objects.get(pk=response.data['pk'])
        self.assertIsNone(sp.lead_time_days)

        url = reverse('api-supplier-part-detail', kwargs={'pk': sp.pk})

        # Set, change and clear the lead time
        for value in [14, 0, 365]:
            response = self.patch(url, {'lead_time_days': value}, expected_code=200)
            self.assertEqual(response.data['lead_time_days'], value)
            sp.refresh_from_db()
            self.assertEqual(sp.lead_time_days, value)

        response = self.patch(url, {'lead_time_days': None}, expected_code=200)
        self.assertIsNone(response.data['lead_time_days'])
        sp.refresh_from_db()
        self.assertIsNone(sp.lead_time_days)

        # Invalid values are rejected, and the stored value is unchanged
        self.patch(url, {'lead_time_days': 10}, expected_code=200)

        for value in [-1, 1.5, 'six weeks', '4-6']:
            response = self.patch(url, {'lead_time_days': value}, expected_code=400)
            self.assertIn('lead_time_days', response.data)

        sp.refresh_from_db()
        self.assertEqual(sp.lead_time_days, 10)

        # Changing the lead time does not affect the 'available' quantity
        self.assertIsNone(sp.availability_updated)

        # A lead time can be provided when creating a supplier part
        response = self.post(
            list_url,
            {'part': 1, 'supplier': 2, 'SKU': 'LT-2', 'lead_time_days': 42},
            expected_code=201,
        )
        self.assertEqual(response.data['lead_time_days'], 42)

        # Sort by lead time
        self.post(
            list_url,
            {'part': 1, 'supplier': 2, 'SKU': 'LT-3', 'lead_time_days': 7},
            expected_code=201,
        )

        for ordering, expected in [
            ('lead_time_days', ['LT-3', 'LT-1', 'LT-2']),
            ('-lead_time_days', ['LT-2', 'LT-1', 'LT-3']),
        ]:
            response = self.get(list_url, {'supplier': 2, 'ordering': ordering})
            skus = [row['SKU'] for row in response.data if row['SKU'].startswith('LT-')]
            self.assertEqual(skus, expected)

    def test_active(self):
        """Test that 'active' status filtering works correctly."""
        url = reverse('api-supplier-part-list')

        # Create a new company, which is inactive
        company = Company.objects.create(
            name='Inactive Company', is_supplier=True, active=False
        )

        part = Part.objects.filter(purchaseable=True).first()

        # Create some new supplier part objects, *some* of which are inactive
        for idx in range(10):
            SupplierPart.objects.create(
                part=part,
                supplier=company,
                SKU=f'CMP-{company.pk}-SKU-{idx}',
                active=(idx % 2 == 0),
            )

        n = SupplierPart.objects.count()

        # List *all* supplier parts
        self.assertEqual(len(self.get(url, data={}, expected_code=200).data), n)

        # List only active supplier parts (all except 5 from the new supplier)
        self.assertEqual(
            len(self.get(url, data={'active': True}, expected_code=200).data), n - 5
        )

        # List only from 'active' suppliers (all except this new supplier)
        self.assertEqual(
            len(self.get(url, data={'supplier_active': True}, expected_code=200).data),
            n - 10,
        )

        # List active parts from inactive suppliers (only 5 from the new supplier)
        response = self.get(
            url, data={'supplier_active': False, 'active': True}, expected_code=200
        )
        self.assertEqual(len(response.data), 5)
        for result in response.data:
            self.assertEqual(result['supplier'], company.pk)

    def test_primary(self):
        """Test for the 'primary' field in the SupplierPart model."""
        for sp in SupplierPart.objects.filter(part=1):
            self.patch(
                reverse('api-supplier-part-detail', kwargs={'pk': sp.pk}),
                {'primary': True},
                expected_code=200,
            )

            # Only one supplier part should be primary for this part
            self.assertEqual(
                SupplierPart.objects.filter(part=1, primary=True).count(), 1
            )

            # Filter via the API
            response = self.get(
                reverse('api-supplier-part-list'),
                {'part': 1, 'primary': True},
                expected_code=200,
            )

            self.assertEqual(len(response.data), 1)

        self.assertEqual(SupplierPart.objects.filter(part=1).count(), 4)
        self.assertEqual(SupplierPart.objects.filter(part=1, primary=False).count(), 3)

    def test_filterable_fields(self):
        """Test inclusion/exclusion of optional API fields."""
        fields = {
            'price_breaks': False,
            'part_detail': False,
            'supplier_detail': False,
            'manufacturer_detail': False,
            'manufacturer_part_detail': False,
        }

        url = reverse('api-supplier-part-list')

        for field, included in fields.items():
            # Test default behavior
            response = self.get(url, data={}, expected_code=200)
            self.assertGreater(len(response.data), 0)
            self.assertEqual(
                included,
                field in response.data[0],
                f'Field: {field} failed default test',
            )

            # Test explicit inclusion
            response = self.get(url, data={field: 'true'}, expected_code=200)
            self.assertGreater(len(response.data), 0)
            self.assertIn(
                field, response.data[0], f'Field: {field} failed inclusion test'
            )

            # Test explicit exclusion
            response = self.get(url, data={field: 'false'}, expected_code=200)
            self.assertGreater(len(response.data), 0)
            self.assertNotIn(
                field, response.data[0], f'Field: {field} failed exclusion test'
            )


class SupplierPriceBreakAPITest(InvenTreeAPITestCase):
    """Unit tests for the SupplierPart price break API."""

    fixtures = [
        'category',
        'part',
        'location',
        'company',
        'manufacturer_part',
        'supplier_part',
        'price_breaks',
    ]

    roles = ['company.change', 'purchase_order.change', 'part.change']

    def test_output_options(self):
        """Test the output options for SupplierPart price break list."""
        self.run_output_test(
            reverse('api-part-supplier-price-list'),
            ['part_detail', 'supplier_detail'],
            additional_params={'limit': 1},
            assert_fnc=lambda x: x.data['results'][0],
        )

    def test_supplier_price_break_list(self):
        """Test the SupplierPriceBreak API list functionality."""
        url = reverse('api-part-supplier-price-list')

        # Return *all* SupplierPriceBreaks
        response = self.get(url, {}, expected_code=200)
        self.assertEqual(len(response.data), SupplierPriceBreak.objects.count())

        # Filter by supplier part
        expected = {1: 3, 2: 2, 4: 2}  # Based on fixture data

        for part_pk, count in expected.items():
            response = self.get(url, {'part': part_pk}, expected_code=200)
            self.assertEqual(len(response.data), count)

        # Test ordering by quantity
        response = self.get(url, {'ordering': 'quantity'}, expected_code=200)
        quantities = [item['quantity'] for item in response.data]
        self.assertEqual(quantities, sorted(quantities))

        # Test ordering by price
        response = self.get(url, {'ordering': 'price'}, expected_code=200)
        prices = [float(item['price']) for item in response.data]
        self.assertEqual(prices, sorted(prices))

        # Test search by supplier name
        response = self.get(url, {'search': 'ACME'}, expected_code=200)
        self.assertGreater(len(response.data), 0)
