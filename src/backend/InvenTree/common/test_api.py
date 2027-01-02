"""API unit tests for InvenTree common functionality."""

import io
import os

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test.utils import override_settings
from django.urls import reverse

from allauth.socialaccount import providers
from PIL import Image
from taggit.models import Tag

import common.models
from common.models import SelectionList, SelectionListEntry
from common.settings import set_global_setting
from InvenTree.unit_test import InvenTreeAPITestCase, findOffloadedEvent


class DataOutputAPITests(InvenTreeAPITestCase):
    """API tests for the DataOutput endpoint."""

    roles = 'all'

    def setUp(self):
        """Set up some test data for DataOutput API testing."""
        from report.models import DataOutput

        super().setUp()

        for ii in range(5):
            DataOutput.objects.create(
                output_type='test_output',
                user=self.user if ii % 2 == 0 else None,
                complete=ii % 2 == 1,
            )

    def test_data_output_list(self):
        """Test the DataOutput API list endpoint."""
        url = reverse('api-data-output-list')

        #  Non-staff user should only see outputs which are either enabled for all users, or created by themselves
        self.user.is_staff = False
        self.user.save()
        response = self.get(url)
        self.assertEqual(len(response.data), 3)

        for output in response.data:
            self.assertEqual(output['user'], self.user.pk)

        # Set staff access = True, so we should see all outputs
        self.user.is_staff = True
        self.user.save()
        response = self.get(url)
        self.assertEqual(len(response.data), 5)


class SocialAppAPITests(InvenTreeAPITestCase):
    """Tests for the SocialApp API serializer."""

    roles = 'all'

    def test_provider_choices_and_validation(self):
        """Provider choices should come from the allauth registry and reject invalid values."""
        from common.api import SocialAppSerializer

        available = [provider[0] for provider in providers.registry.as_choices()]

        serializer = SocialAppSerializer()
        provider_field = serializer.fields['provider']

        self.assertDictEqual(
            dict(provider_field.choices), dict(providers.registry.as_choices())
        )
        self.assertCountEqual(available, list(provider_field.choices.keys()))

        url = reverse('api-sso-list')
        options = self.options(url)
        actions = options.data['actions']['GET']

        self.assertIn('provider', actions)
        self.assertCountEqual(
            [choice['value'] for choice in actions['provider']['choices']], available
        )
        self.assertEqual(
            {
                choice['value']: choice['display_name']
                for choice in actions['provider']['choices']
            },
            dict(providers.registry.as_choices()),
        )

        invalid = SocialAppSerializer(
            data={'name': 'Bad Provider', 'provider': 'not-a-provider'}
        )
        self.assertFalse(invalid.is_valid())
        self.assertIn('provider', invalid.errors)

    def test_saml_idp_configuration(self):
        """SAML apps require metadata or a complete inline IdP configuration."""
        from common.api import SocialAppSerializer

        common = {
            'name': 'SAML App',
            'provider': 'saml',
            'provider_id': 'saml-provider',
            'client_id': 'saml-org',
        }

        metadata = SocialAppSerializer(
            data={
                **common,
                'settings': {
                    'idp': {
                        'entity_id': 'https://idp.example.com',
                        'metadata_url': 'https://idp.example.com/metadata',
                    }
                },
            }
        )
        self.assertTrue(metadata.is_valid(), metadata.errors)

        inline = SocialAppSerializer(
            data={
                **common,
                'settings': {
                    'idp': {
                        'entity_id': 'https://idp.example.com',
                        'sso_url': 'https://idp.example.com/sso',
                        'slo_url': 'https://idp.example.com/slo',
                        'x509cert': 'certificate',
                    }
                },
            }
        )
        self.assertTrue(inline.is_valid(), inline.errors)

        incomplete = SocialAppSerializer(
            data={
                **common,
                'settings': {
                    'idp': {
                        'entity_id': 'https://idp.example.com',
                        'sso_url': 'https://idp.example.com/sso',
                    }
                },
            }
        )
        self.assertFalse(incomplete.is_valid())
        self.assertIn('settings', incomplete.errors)


class IdentityFederationPermissionTests(InvenTreeAPITestCase):
    """Regression tests for SSO / OAuth2 application API permissions.

    Identity federation records hold external credentials, and so require
    the staff flag *and* the admin role - even for read access.
    """

    roles = ['admin.view', 'admin.add', 'admin.change', 'admin.delete']

    @classmethod
    def setUpTestData(cls):
        """Create a SocialApp and a custom OAuth2 application."""
        from allauth.socialaccount.models import SocialApp
        from oauth2_provider.models import Application

        super().setUpTestData()

        cls.social_app = SocialApp.objects.create(
            provider='github', name='GitHub', client_id='gh-id', secret='gh-secret'
        )

        cls.oauth_app = Application.objects.create(
            name='Custom App',
            client_type=Application.CLIENT_CONFIDENTIAL,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris='https://example.com/callback',
            algorithm=Application.RS256_ALGORITHM,
        )

    def set_staff(self, staff: bool):
        """Set the staff flag for the test user."""
        self.user.is_staff = staff
        self.user.save()

    def test_non_staff_denied(self):
        """A non-staff user with the full admin role cannot access the endpoints."""
        self.set_staff(False)

        sso_list = reverse('api-sso-list')
        sso_detail = reverse('api-sso-detail', kwargs={'pk': self.social_app.pk})
        oauth_list = reverse('api-oauth2-list')
        oauth_detail = reverse('api-oauth2-detail', kwargs={'pk': self.oauth_app.pk})

        for url in [sso_list, sso_detail, oauth_list, oauth_detail]:
            self.get(url, expected_code=403)
            self.options(url, expected_code=403)

        self.post(
            sso_list,
            {'provider': 'gitlab', 'name': 'GitLab', 'client_id': 'x', 'secret': 'y'},
            expected_code=403,
        )
        self.patch(sso_detail, {'client_id': 'changed'}, expected_code=403)
        self.delete(sso_detail, expected_code=403)

        self.post(
            oauth_list,
            {
                'name': 'Evil App',
                'client_type': 'public',
                'authorization_grant_type': 'authorization-code',
                'redirect_uris': 'https://evil.example.com/callback',
                'skip_authorization': True,
                'algorithm': 'RS256',
            },
            expected_code=403,
        )
        self.patch(
            oauth_detail,
            {'redirect_uris': 'https://evil.example.com/callback'},
            expected_code=403,
        )
        self.post(
            reverse('api-oauth2-regenerate', kwargs={'pk': self.oauth_app.pk}),
            expected_code=403,
        )
        self.delete(oauth_detail, expected_code=403)

        self.social_app.refresh_from_db()
        self.oauth_app.refresh_from_db()
        self.assertEqual(self.social_app.client_id, 'gh-id')
        self.assertEqual(self.oauth_app.redirect_uris, 'https://example.com/callback')

    def test_staff_without_role_denied(self):
        """A staff user without the admin role cannot access the endpoints."""
        self.clearRoles()

        self.get(reverse('api-sso-list'), expected_code=403)
        self.get(reverse('api-oauth2-list'), expected_code=403)

    def test_staff_with_role_allowed(self):
        """A staff user with the admin role can access the endpoints."""
        self.get(reverse('api-sso-list'), expected_code=200)
        self.get(reverse('api-oauth2-list'), expected_code=200)

    def test_social_app_secret_write_only(self):
        """The SocialApp secret is never returned, and a blank value keeps the existing secret."""
        from allauth.socialaccount.models import SocialApp

        url = reverse('api-sso-detail', kwargs={'pk': self.social_app.pk})

        response = self.get(reverse('api-sso-list'))
        for item in response.data:
            self.assertNotIn('secret', item)

        response = self.get(url)
        self.assertNotIn('secret', response.data)

        # Blank secret - existing secret is retained
        response = self.patch(url, {'name': 'Renamed', 'secret': ''})
        self.assertNotIn('secret', response.data)
        self.social_app.refresh_from_db()
        self.assertEqual(self.social_app.name, 'Renamed')
        self.assertEqual(self.social_app.secret, 'gh-secret')

        # Secret omitted - existing secret is retained
        self.patch(url, {'client_id': 'gh-id-2'})
        self.social_app.refresh_from_db()
        self.assertEqual(self.social_app.secret, 'gh-secret')

        # New secret provided - secret is updated
        response = self.patch(url, {'secret': 'new-secret'})
        self.assertNotIn('secret', response.data)
        self.social_app.refresh_from_db()
        self.assertEqual(self.social_app.secret, 'new-secret')

        # Secret can be set on creation, but is not returned
        response = self.post(
            reverse('api-sso-list'),
            {
                'provider': 'openid_connect',
                'provider_id': 'oidc-test',
                'name': 'OIDC',
                'client_id': 'oidc-id',
                'secret': 'oidc-secret',
                'settings': {'server_url': 'https://idp.example.com'},
            },
            expected_code=201,
        )
        self.assertNotIn('secret', response.data)
        self.assertEqual(
            SocialApp.objects.get(pk=response.data['id']).secret, 'oidc-secret'
        )


class ParameterAPITests(InvenTreeAPITestCase):
    """Tests for the Parameter API."""

    roles = 'all'

    def test_template_options(self):
        """Test OPTIONS information for the ParameterTemplate API endpoint."""
        url = reverse('api-parameter-template-list')

        options = self.options(url)
        actions = options.data['actions']['GET']

        for field in [
            'pk',
            'name',
            'units',
            'description',
            'model_type',
            'selectionlist',
            'enabled',
            'unique',
        ]:
            self.assertIn(
                field,
                actions.keys(),
                f'Field "{field}" missing from ParameterTemplate API!',
            )

        model_types = [act['value'] for act in actions['model_type']['choices']]

        for mdl in [
            'part.part',
            'build.build',
            'company.company',
            'order.purchaseorder',
        ]:
            self.assertIn(
                mdl,
                model_types,
                f'Model type "{mdl}" missing from ParameterTemplate API!',
            )

    def test_parameter_options(self):
        """Test OPTIONS information for the Parameter API endpoint."""
        url = reverse('api-parameter-list')

        options = self.options(url)
        actions = options.data['actions']['GET']

        for field in [
            'pk',
            'template',
            'model_type',
            'model_id',
            'data',
            'data_numeric',
        ]:
            self.assertIn(
                field, actions.keys(), f'Field "{field}" missing from Parameter API!'
            )

        self.assertFalse(actions['data']['read_only'])
        self.assertFalse(actions['model_type']['read_only'])

    def test_template_api(self):
        """Test ParameterTemplate API functionality."""
        url = reverse('api-parameter-template-list')

        N = common.models.ParameterTemplate.objects.count()

        # Create a new ParameterTemplate - initially with invalid model_type field
        data = {
            'name': 'Test Parameter',
            'units': 'mm',
            'description': 'A test parameter template',
            'model_type': 'order.salesorderx',
            'enabled': True,
        }

        response = self.post(url, data, expected_code=400)
        self.assertIn('Content type not found', str(response.data['model_type']))

        data['model_type'] = 'order.salesorder'

        response = self.post(url, data, expected_code=201)
        pk = response.data['pk']

        # Verify that the ParameterTemplate was created
        self.assertEqual(common.models.ParameterTemplate.objects.count(), N + 1)

        template = common.models.ParameterTemplate.objects.get(pk=pk)
        self.assertEqual(template.name, 'Test Parameter')
        self.assertEqual(template.description, 'A test parameter template')
        self.assertEqual(template.units, 'mm')

        # Let's update the Template via the API
        data = {'description': 'An UPDATED test parameter template'}

        response = self.patch(
            reverse('api-parameter-template-detail', kwargs={'pk': pk}),
            data,
            expected_code=200,
        )

        template.refresh_from_db()
        self.assertEqual(template.description, 'An UPDATED test parameter template')

        # Finally, let's delete the Template
        response = self.delete(
            reverse('api-parameter-template-detail', kwargs={'pk': pk}),
            expected_code=204,
        )

        self.assertEqual(common.models.ParameterTemplate.objects.count(), N)
        self.assertFalse(common.models.ParameterTemplate.objects.filter(pk=pk).exists())

        # Let's create a template which does not specify a model_type
        data = {
            'name': 'Universal Parameter',
            'units': '',
            'description': 'A parameter template for all models',
            'enabled': False,
        }

        response = self.post(url, data, expected_code=201)

        self.assertIsNone(response.data['model_type'])
        self.assertFalse(response.data['enabled'])

    def test_template_write_requires_staff(self):
        """Non-staff users cannot create, edit or delete a ParameterTemplate."""
        template = common.models.ParameterTemplate.objects.create(
            name='Staff Only Template', description='desc'
        )
        detail_url = reverse(
            'api-parameter-template-detail', kwargs={'pk': template.pk}
        )

        self.user.is_staff = False
        self.user.save()

        self.post(
            reverse('api-parameter-template-list'),
            {'name': 'Non-staff Template', 'description': 'desc'},
            expected_code=403,
        )
        self.assertFalse(
            common.models.ParameterTemplate.objects.filter(
                name='Non-staff Template'
            ).exists()
        )

        self.patch(detail_url, {'description': 'changed'}, expected_code=403)
        template.refresh_from_db()
        self.assertEqual(template.description, 'desc')

        self.delete(detail_url, expected_code=403)
        self.assertTrue(
            common.models.ParameterTemplate.objects.filter(pk=template.pk).exists()
        )

    def test_template_filters(self):
        """Tests for API filters against ParameterTemplate endpoint."""
        from company.models import Company

        # Create some ParameterTemplate objects
        t1 = common.models.ParameterTemplate.objects.create(
            name='Template A',
            description='Template with choices',
            choices='apple,banana,cherry',
            enabled=True,
        )

        t2 = common.models.ParameterTemplate.objects.create(
            name='Template B',
            description='Template without choices',
            enabled=True,
            units='mm',
            model_type=Company.get_content_type(),
        )

        t3 = common.models.ParameterTemplate.objects.create(
            name='Template C', description='Another template', enabled=False
        )

        url = reverse('api-parameter-template-list')

        # Filter by 'enabled' status
        response = self.get(url, data={'enabled': True})
        self.assertEqual(len(response.data), 2)

        response = self.get(url, data={'enabled': False})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], t3.pk)

        # Filter by 'has_choices'
        response = self.get(url, data={'has_choices': True})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], t1.pk)

        response = self.get(url, data={'has_choices': False})
        self.assertEqual(len(response.data), 2)

        # Filter by 'model_type'
        response = self.get(url, data={'model_type': 'company.company'})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], t2.pk)

        # Filter by 'has_units'
        response = self.get(url, data={'has_units': True})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], t2.pk)

        response = self.get(url, data={'has_units': False})
        self.assertEqual(len(response.data), 2)

        # Filter by 'for_model'
        # Note that a 'blank' model_type is considered to match all models
        response = self.get(url, data={'for_model': 'part.part'})
        self.assertEqual(len(response.data), 2)

        response = self.get(url, data={'for_model': 'company'})
        self.assertEqual(len(response.data), 3)

        # Create a Parameter against a specific Company instance
        company = Company.objects.create(
            name='Test Company', description='A company for testing'
        )

        common.models.Parameter.objects.create(
            template=t1,
            model_type=company.get_content_type(),
            model_id=company.pk,
            data='apple',
        )

        model_types = {'company': 3, 'part.part': 2, 'order.purchaseorder': 2}

        for model_name, count in model_types.items():
            response = self.get(url, data={'for_model': model_name})
            self.assertEqual(
                len(response.data),
                count,
                f'Incorrect number of templates for model "{model_name}"',
            )

        # Filter with an invalid 'for_model'
        response = self.get(
            url, data={'for_model': 'invalid.modelname'}, expected_code=400
        )

        self.assertIn('Invalid content type: invalid.modelname', str(response.data))

        # Filter the "exists for model" filter
        model_types = {'company': 1, 'part.part': 0, 'order.purchaseorder': 0}

        for model_name, count in model_types.items():
            response = self.get(url, data={'exists_for_model': model_name})
            self.assertEqual(
                len(response.data),
                count,
                f'Incorrect number of templates for model "{model_name}"',
            )

    def test_template_extended_filters(self):
        """Unit testing for more complex filters on the ParameterTemplate endpoint.

        Ref: https://github.com/inventree/InvenTree/pull/11383

        In these tests we will filter by complex model relations.
        """
        from part.models import Part, PartCategory

        # Create some part categories
        cat_mech = PartCategory.objects.create(
            name='Mechanical', description='Mechanical components'
        )
        cat_elec = PartCategory.objects.create(
            name='Electronics', description='Electronic components'
        )
        cat_pass = PartCategory.objects.create(
            name='Passive', description='Passive electronic components', parent=cat_elec
        )
        cat_res = PartCategory.objects.create(
            name='Resistors', description='Resistor components', parent=cat_pass
        )
        cat_cap = PartCategory.objects.create(
            name='Capacitors', description='Capacitor components', parent=cat_pass
        )

        # Create some parts
        capacitors = [
            Part.objects.create(
                name=f'Capacitor {ii}', description='A capacitor', category=cat_cap
            )
            for ii in range(5)
        ]

        resistors = [
            Part.objects.create(
                name=f'Resistor {ii}', description='A resistor', category=cat_res
            )
            for ii in range(5)
        ]

        # Create some ParameterTemplates which relate to the category of the part
        resistance = common.models.ParameterTemplate.objects.create(
            name='Resistance', description='The resistance of a part', units='Ohms'
        )

        capacitance = common.models.ParameterTemplate.objects.create(
            name='Capacitance', description='The capacitance of a part', units='Farads'
        )

        tolerance = common.models.ParameterTemplate.objects.create(
            name='Tolerance', description='The tolerance of a part', units='%'
        )

        for idx, resistor in enumerate(resistors):
            common.models.Parameter.objects.create(
                template=resistance,
                model_type=resistor.get_content_type(),
                model_id=resistor.pk,
                data=f'{10 * (idx + 1)}k',
            )

            common.models.Parameter.objects.create(
                template=tolerance,
                model_type=resistor.get_content_type(),
                model_id=resistor.pk,
                data=f'{idx + 1}%',
            )

        for idx, capacitor in enumerate(capacitors):
            common.models.Parameter.objects.create(
                template=capacitance,
                model_type=capacitor.get_content_type(),
                model_id=capacitor.pk,
                data=f'{10 * (idx + 1)}uF',
            )

            common.models.Parameter.objects.create(
                template=tolerance,
                model_type=capacitor.get_content_type(),
                model_id=capacitor.pk,
                data=f'{5 * (idx + 1)}%',
            )

        # Ensure that we have the expected number of templates and parameters created for testing
        self.assertEqual(common.models.ParameterTemplate.objects.count(), 3)
        self.assertEqual(common.models.Parameter.objects.count(), 20)

        # Now, we have some data - let's apply some filtering
        url = reverse('api-parameter-template-list')

        # Return *all* results, without filters
        response = self.get(url)
        self.assertEqual(len(response.data), 3)

        # Filter by 'exists_for_model'
        for model_name, count in {
            'part.part': 3,
            'part': 3,
            'company': 0,
            'build': 0,
        }.items():
            response = self.get(url, data={'exists_for_model': model_name})
            n = len(response.data)
            self.assertEqual(
                n,
                count,
                f'Incorrect number of templates ({n}) for model "{model_name}"',
            )

        # Filter by 'exists_for_model' and 'exists_for_model_id'
        res = resistors[0]
        response = self.get(
            url, data={'exists_for_model': 'part.part', 'exists_for_model_id': res.pk}
        )

        self.assertEqual(len(response.data), 2)
        pk_list = [t['pk'] for t in response.data]
        self.assertIn(resistance.pk, pk_list)
        self.assertIn(tolerance.pk, pk_list)

        cap = capacitors[0]
        response = self.get(
            url, data={'exists_for_model': 'part.part', 'exists_for_model_id': cap.pk}
        )
        self.assertEqual(len(response.data), 2)
        pk_list = [t['pk'] for t in response.data]
        self.assertIn(capacitance.pk, pk_list)
        self.assertIn(tolerance.pk, pk_list)

        # Filter by 'exists_for_related_model' (test the "capacitor" relationship)

        # Check the 'capacitor' category
        response = self.get(
            url,
            data={
                'exists_for_model': 'part.part',
                'exists_for_related_model': 'category',
                'exists_for_related_model_id': cat_cap.pk,
            },
        )

        self.assertEqual(len(response.data), 2)
        pk_list = [t['pk'] for t in response.data]
        self.assertIn(capacitance.pk, pk_list)
        self.assertIn(tolerance.pk, pk_list)

        # Check the 'electronics' category - this should return all parameters
        response = self.get(
            url,
            data={
                'exists_for_model': 'part.part',
                'exists_for_related_model': 'category',
                'exists_for_related_model_id': cat_elec.pk,
            },
        )
        self.assertEqual(len(response.data), 3)
        pk_list = [t['pk'] for t in response.data]
        self.assertIn(resistance.pk, pk_list)
        self.assertIn(capacitance.pk, pk_list)
        self.assertIn(tolerance.pk, pk_list)

        # Check the 'mechanical' category - this should return no parameters
        response = self.get(
            url,
            data={
                'exists_for_model': 'part.part',
                'exists_for_related_model': 'category',
                'exists_for_related_model_id': cat_mech.pk,
            },
        )

        self.assertEqual(len(response.data), 0)

    def test_invalid_filters(self):
        """Test error messages for invalid filter combinations."""
        url = reverse('api-parameter-template-list')

        # Invalid 'exists_for_model' value
        response = self.get(
            url, {'exists_for_model': 'asdf---invalid---model'}, expected_code=400
        )

        self.assertIn(
            'Invalid model type provided', str(response.data['exists_for_model'])
        )

        # Invalid 'exists_for_model_id' value
        for model_id in ['not_an_integer', -1, 9999]:
            response = self.get(
                url,
                {'exists_for_model': 'part.part', 'exists_for_model_id': model_id},
                expected_code=400,
            )

        # Invalid 'exists_for_related_model' value
        response = self.get(
            url,
            {
                'exists_for_model': 'part',
                'exists_for_related_model': 'invalid_field',
                'exists_for_related_model_id': 1,
            },
            expected_code=400,
        )

        self.assertIn(
            'no such field on the base model',
            str(response.data['exists_for_related_model']),
        )

    def test_parameter_api(self):
        """Test Parameter API functionality."""
        # Create a simple part to test with
        from part.models import Part

        part = Part.objects.create(name='Test Part', description='A part for testing')

        N = common.models.Parameter.objects.count()

        # Create a ParameterTemplate for the Part model
        template = common.models.ParameterTemplate.objects.create(
            name='Length',
            units='mm',
            model_type=part.get_content_type(),
            description='Length of part',
            enabled=True,
        )

        # Create a Parameter via the API
        url = reverse('api-parameter-list')

        data = {
            'template': template.pk,
            'model_type': 'part.part',
            'model_id': part.pk,
            'data': '25.4',
        }

        # Initially, user does not have correct permissions
        self.clearRoles()
        self.assignRole('part.view')

        response = self.post(url, data=data, expected_code=403)

        self.assertIn(
            'User does not have permission to create or edit parameters for this model',
            str(response.data['detail']),
        )

        # Grant user the correct permissions
        self.assignRole('part.add')

        response = self.post(url, data=data, expected_code=201)

        parameter = common.models.Parameter.objects.get(pk=response.data['pk'])

        # Check that the Parameter was created
        self.assertEqual(common.models.Parameter.objects.count(), N + 1)

        # Try to create a duplicate Parameter (should fail)
        response = self.post(url, data=data, expected_code=400)

        self.assertIn(
            'The fields model_type, model_id, template must make a unique set.',
            str(response.data['non_field_errors']),
        )

        # Let's edit the Parameter via the API
        url = reverse('api-parameter-detail', kwargs={'pk': parameter.pk})

        response = self.patch(url, data={'data': '-2 inches'}, expected_code=200)

        # Ensure parameter conversion has correctly updated data_numeric field
        data = response.data
        self.assertEqual(data['data'], '-2 inches')
        self.assertAlmostEqual(data['data_numeric'], -50.8, places=2)

        # Deleting requires 'delete' permission against the linked model - the
        # 'add' permission granted above is not sufficient
        response = self.delete(url, expected_code=403)

        self.assignRole('part.delete')

        # Finally, delete the Parameter via the API
        response = self.delete(url, expected_code=204)

        self.assertEqual(common.models.Parameter.objects.count(), N)
        self.assertFalse(
            common.models.Parameter.objects.filter(pk=parameter.pk).exists()
        )

    def test_create_parameter_requires_model_type(self):
        """Creating a Parameter without model_type returns a validation error."""
        from part.models import Part

        part = Part.objects.create(name='Test Part', description='A part for testing')

        template = common.models.ParameterTemplate.objects.create(
            name='Length',
            units='mm',
            model_type=part.get_content_type(),
            description='Length of part',
            enabled=True,
        )

        self.assignRole('part.add')

        N = common.models.Parameter.objects.count()

        response = self.post(
            reverse('api-parameter-list'),
            data={'template': template.pk, 'model_id': part.pk, 'data': '25.4'},
            expected_code=400,
        )

        self.assertIn('model_type', response.data)
        self.assertIn('This field is required', str(response.data['model_type']))
        self.assertEqual(common.models.Parameter.objects.count(), N)

    @override_settings(
        TESTING_TABLE_EVENTS=True,
        PLUGIN_TESTING_EVENTS=True,
        PLUGIN_TESTING_EVENTS_ASYNC=True,
    )
    def test_bulk_create_parameters(self):
        """Test bulk creation of parameters via the API.

        Test that:
            - The correct number of items are created
            - Instance creation events are offloaded to the background worker
        """
        from django_q.models import OrmQ

        from part.models import Part

        self.assignRole('part.add')

        OrmQ.objects.all().delete()

        set_global_setting('ENABLE_PLUGINS_EVENTS', True)

        template = common.models.ParameterTemplate.objects.create(
            name='Test Parameter',
            description='A parameter template for testing bulk creation',
            model_type=None,
        )

        # Generate a set of parts
        parts = [
            Part.objects.create(
                name=f'Test Part {ii}', description='A part for testing'
            )
            for ii in range(50)
        ]

        N = common.models.Parameter.objects.count()

        # Bulk-create parameters
        response = self.post(
            reverse('api-parameter-list'),
            data=[
                {
                    'template': template.pk,
                    'model_type': 'part.part',
                    'model_id': part.pk,
                    'data': f'Test data {part.pk}',
                }
                for part in parts
            ],
            benchmark=True,
            max_query_count=500,
            max_query_time=2.0,
        )

        self.assertEqual(len(response.data), 50)

        # Check that the parameters have been created
        self.assertEqual(common.models.Parameter.objects.count(), N + len(parts))

        # We expect that 50 events have been offloaded to the background worker
        self.assertGreaterEqual(OrmQ.objects.count(), len(parts))

        # There should be a parameter for each part
        for part in parts:
            self.assertEqual(part.parameters.count(), 1)
            parameter = part.parameters.first()
            self.assertIsNotNone(parameter)
            self.assertIsNotNone(parameter.updated)
            self.assertIsNotNone(parameter.updated_by)
            self.assertEqual(parameter.updated_by, self.user)

            # Check that an associated event has been offloaded
            self.assertIsNotNone(
                findOffloadedEvent(
                    'part_partparameter.created', matching_kwargs={'id': parameter.pk}
                ),
                f'No created event found for parameter {parameter.pk}',
            )

            # Check that an extra 'saved' event is *NOT* generated
            self.assertIsNone(
                findOffloadedEvent(
                    'part_partparameter.saved', matching_kwargs={'id': parameter.pk}
                ),
                f'Unexpected saved event found for parameter {parameter.pk}',
            )

        set_global_setting('ENABLE_PLUGINS_EVENTS', False)

    def test_parameter_uniqueness(self):
        """Test the uniqueness options which can be applied to a ParameterTemplate."""
        from company.models import Company
        from part.models import Part

        part_a = Part.objects.create(name='Part A', description='A part for testing')
        part_b = Part.objects.create(name='Part B', description='A part for testing')
        part_c = Part.objects.create(name='Part C', description='A part for testing')
        company = Company.objects.create(
            name='Test Company', description='A company for testing'
        )

        template = common.models.ParameterTemplate.objects.create(
            name='Serial Number', description='A serial number parameter'
        )

        self.assertEqual(
            template.unique, common.models.ParameterTemplate.UniqueOptions.NONE
        )

        param_a = common.models.Parameter(
            template=template,
            model_type=part_a.get_content_type(),
            model_id=part_a.pk,
            data='ABC123',
        )
        param_a.full_clean()
        param_a.save()

        # No uniqueness requirement - a duplicate value against a different part is fine
        param_b = common.models.Parameter(
            template=template,
            model_type=part_b.get_content_type(),
            model_id=part_b.pk,
            data='ABC123',
        )
        param_b.full_clean()
        param_b.save()

        # Re-saving the existing instance (unchanged) should not raise any errors
        param_a.full_clean()
        param_a.save()

        # Now, require uniqueness *per model type*
        template.unique = common.models.ParameterTemplate.UniqueOptions.MODEL_TYPE
        template.save()

        # A new Part with the same value should be rejected
        with self.assertRaises(ValidationError):
            common.models.Parameter(
                template=template,
                model_type=part_c.get_content_type(),
                model_id=part_c.pk,
                data='ABC123',
            ).full_clean()

        # A case-insensitive match should also be rejected
        with self.assertRaises(ValidationError):
            common.models.Parameter(
                template=template,
                model_type=part_c.get_content_type(),
                model_id=part_c.pk,
                data='abc123',
            ).full_clean()

        # A different model type entirely is not affected by the 'model type' restriction
        param_company = common.models.Parameter(
            template=template,
            model_type=company.get_content_type(),
            model_id=company.pk,
            data='ABC123',
        )
        param_company.full_clean()
        param_company.save()

        # Finally, require the value to be *globally* unique
        template.unique = common.models.ParameterTemplate.UniqueOptions.GLOBAL
        template.save()

        with self.assertRaises(ValidationError):
            common.models.Parameter(
                template=template,
                model_type=part_c.get_content_type(),
                model_id=part_c.pk,
                data='ABC123',
            ).full_clean()

    def test_parameter_uniqueness_units(self):
        """Test that uniqueness checks are unit-aware for templates which define units.

        Values expressed in different (but compatible) units which represent the
        same physical quantity must be detected as duplicates.
        """
        from part.models import Part

        part_a = Part.objects.create(name='Part A', description='A part for testing')
        part_b = Part.objects.create(name='Part B', description='A part for testing')

        template = common.models.ParameterTemplate.objects.create(
            name='Resistance',
            units='ohm',
            description='A globally unique resistance parameter',
            unique=common.models.ParameterTemplate.UniqueOptions.GLOBAL,
        )

        param_a = common.models.Parameter(
            template=template,
            model_type=part_a.get_content_type(),
            model_id=part_a.pk,
            data='1000',
        )
        param_a.full_clean()
        param_a.save()

        # A value expressed as '1k' ohms is numerically identical to '1000' ohms
        with self.assertRaises(ValidationError):
            common.models.Parameter(
                template=template,
                model_type=part_b.get_content_type(),
                model_id=part_b.pk,
                data='1k',
            ).full_clean()

        # A distinct value (in different units) is not a duplicate
        param_b = common.models.Parameter(
            template=template,
            model_type=part_b.get_content_type(),
            model_id=part_b.pk,
            data='2k',
        )
        param_b.full_clean()
        param_b.save()

        # SI prefix conversion may introduce floating point error,
        # but equivalent values must still be detected as duplicates
        template_cap = common.models.ParameterTemplate.objects.create(
            name='Capacitance',
            units='F',
            description='A globally unique capacitance parameter',
            unique=common.models.ParameterTemplate.UniqueOptions.GLOBAL,
        )

        param_c = common.models.Parameter(
            template=template_cap,
            model_type=part_a.get_content_type(),
            model_id=part_a.pk,
            data='100nF',
        )
        param_c.full_clean()
        param_c.save()

        with self.assertRaises(ValidationError):
            common.models.Parameter(
                template=template_cap,
                model_type=part_b.get_content_type(),
                model_id=part_b.pk,
                data='0.1uF',
            ).full_clean()

    def test_copy_unique_parameters(self):
        """Test that 'unique' parameters block copying parameters between model instances."""
        from part.models import Part

        UniqueOptions = common.models.ParameterTemplate.UniqueOptions

        part_a = Part.objects.create(name='Part A', description='A part for testing')
        part_b = Part.objects.create(name='Part B', description='A part for testing')

        normal = common.models.ParameterTemplate.objects.create(name='Color')
        unique = common.models.ParameterTemplate.objects.create(name='Asset ID')

        for part, template, data in [
            (part_a, normal, 'Red'),
            (part_a, unique, 'ABC123'),
            (part_b, normal, 'Blue'),
        ]:
            common.models.Parameter.objects.create(
                template=template,
                model_type=part.get_content_type(),
                model_id=part.pk,
                data=data,
            )

        for option in [UniqueOptions.MODEL_TYPE, UniqueOptions.GLOBAL]:
            unique.unique = option
            unique.save()

            for clear in [True, False]:
                with self.assertRaises(ValidationError) as err:
                    part_b.copy_parameters_from(part_a, clear=clear)

                # The error message specifies which parameters cannot be copied
                self.assertIn('Asset ID', str(err.exception))
                self.assertNotIn('Color', str(err.exception))

                # Existing parameters are not affected
                self.assertEqual(part_b.parameters_map(), {'Color': 'Blue'})

            # 'Unique' parameters can be explicitly skipped
            part_c = Part.objects.create(name=f'Part {option}', description='x')
            part_c.copy_parameters_from(part_a, skip_unique_parameters=True)
            self.assertEqual(part_c.parameters_map(), {'Color': 'Red'})

        # 'Unique' parameters on the *target* do not prevent copying
        part_a.copy_parameters_from(part_b, clear=False)
        self.assertEqual(
            part_a.parameters_map(), {'Color': 'Blue', 'Asset ID': 'ABC123'}
        )

        # Without the uniqueness requirement, all parameters are copied
        unique.unique = UniqueOptions.NONE
        unique.save()

        part_b.copy_parameters_from(part_a)
        self.assertEqual(part_b.parameters_map(), part_a.parameters_map())

    def test_parameter_annotation(self):
        """Test that we can annotate parameters against a queryset."""
        from company.models import Company

        templates = []
        parameters = []
        companies = []

        for ii in range(100):
            company = Company(
                name=f'Test Company {ii}',
                description='A company for testing parameter annotations',
            )
            companies.append(company)

        Company.objects.bulk_create(companies)

        # Let's create a large number of parameters
        for ii in range(25):
            templates.append(
                common.models.ParameterTemplate(
                    name=f'Test Parameter {ii}',
                    units='',
                    description='A parameter for testing annotations',
                    model_type=Company.get_content_type(),
                    enabled=True,
                )
            )

        common.models.ParameterTemplate.objects.bulk_create(templates)

        # Create a parameter for every company against every template
        for company in Company.objects.all():
            for template in common.models.ParameterTemplate.objects.all():
                parameters.append(
                    common.models.Parameter(
                        template=template,
                        model_type=company.get_content_type(),
                        model_id=company.pk,
                        data=f'Test data for {company.name} - {template.name}',
                    )
                )

        common.models.Parameter.objects.bulk_create(parameters)

        self.assertEqual(
            common.models.Parameter.objects.count(), len(companies) * len(templates)
        )

        # We will fetch the companies, annotated with all parameters
        url = reverse('api-company-list')

        # By default, we do not expect any parameter annotations
        response = self.get(url, data={'limit': 5})

        self.assertEqual(response.data['count'], len(companies))
        for company in response.data['results']:
            self.assertNotIn('parameters', company)

        # Fetch all companies, explicitly without parameters
        with self.assertNumQueriesLessThan(20):
            response = self.get(url, data={'parameters': False})

        # Now, annotate with parameters
        # This must be done efficiently, without an 1 + N query pattern
        with self.assertNumQueriesLessThan(45):
            response = self.get(url, data={'parameters': True})

        self.assertEqual(len(response.data), len(companies))

        for company in response.data:
            self.assertIn('parameters', company)
            self.assertEqual(
                len(company['parameters']),
                len(templates),
                'Incorrect number of parameter annotations found',
            )

    def test_parameter_delete(self):
        """Test that associated parameters are correctly deleted when removing the linked model."""
        from part.models import Part

        part = Part.objects.create(
            name='Test Part', description='A part for testing', active=False
        )

        # Create a ParameterTemplate for the Part model
        template = common.models.ParameterTemplate.objects.create(
            name='Test Parameter',
            description='A parameter template for testing parameter deletion',
            model_type=None,
        )

        # Create a Parameter for the Build
        parameter = common.models.Parameter.objects.create(
            template=template,
            model_type=part.get_content_type(),
            model_id=part.pk,
            data='Test data',
        )

        self.assertTrue(
            common.models.Parameter.objects.filter(pk=parameter.pk).exists()
        )

        N = common.models.Parameter.objects.count()

        # Now delete the part instance
        self.assignRole('part.delete')
        self.delete(
            reverse('api-part-detail', kwargs={'pk': part.pk}), expected_code=204
        )

        self.assertEqual(common.models.Parameter.objects.count(), N - 1)
        self.assertFalse(
            common.models.Parameter.objects.filter(template=template.pk).exists()
        )


class DuplicateParameterAPITests(InvenTreeAPITestCase):
    """Test how parameters are handled when duplicating each type of model via the API."""

    roles = 'all'

    # Models which support parameters, but cannot be duplicated via the API
    NOT_DUPLICABLE = {'partcategory', 'stocklocation', 'stocklocationtype'}

    def setUp(self):
        """Create an instance of each model type which can be duplicated."""
        from build.models import Build
        from company.models import Company, ManufacturerPart, SupplierPart
        from order.models import (
            PurchaseOrder,
            ReturnOrder,
            SalesOrder,
            SalesOrderShipment,
            TransferOrder,
        )
        from part.models import Part
        from stock.models import StockItem

        super().setUp()

        part = Part.objects.create(
            name='Widget',
            description='A part for testing',
            assembly=True,
            purchaseable=True,
        )
        company = Company.objects.create(
            name='ACME', is_customer=True, is_supplier=True, is_manufacturer=True
        )
        sales_order = SalesOrder.objects.create(customer=company, reference='SO-9001')

        # Each entry: (original instance, API endpoint, data for the new instance)
        self.entries = [
            (part, 'api-part-list', {'name': 'New', 'description': 'New part'}),
            (
                StockItem.objects.create(part=part, quantity=10),
                'api-stock-list',
                {'part': part.pk, 'quantity': 5},
            ),
            (
                Build.objects.create(part=part, quantity=1, reference='BO-9001'),
                'api-build-list',
                {'part': part.pk, 'quantity': 1, 'reference': 'BO-9002'},
            ),
            (company, 'api-company-list', {'name': 'New company', 'currency': 'USD'}),
            (
                ManufacturerPart.objects.create(
                    part=part, manufacturer=company, MPN='MPN-1'
                ),
                'api-manufacturer-part-list',
                {'part': part.pk, 'manufacturer': company.pk, 'MPN': 'MPN-2'},
            ),
            (
                SupplierPart.objects.create(part=part, supplier=company, SKU='SKU-1'),
                'api-supplier-part-list',
                {'part': part.pk, 'supplier': company.pk, 'SKU': 'SKU-2'},
            ),
            (
                PurchaseOrder.objects.create(supplier=company, reference='PO-9001'),
                'api-po-list',
                {'supplier': company.pk, 'reference': 'PO-9002'},
            ),
            (
                sales_order,
                'api-so-list',
                {'customer': company.pk, 'reference': 'SO-9002'},
            ),
            (
                SalesOrderShipment.objects.create(order=sales_order, reference='SH-1'),
                'api-so-shipment-list',
                {'order': sales_order.pk, 'reference': 'SH-2'},
            ),
            (
                ReturnOrder.objects.create(customer=company, reference='RMA-9001'),
                'api-return-order-list',
                {'customer': company.pk, 'reference': 'RMA-9002'},
            ),
            (
                TransferOrder.objects.create(reference='TO-9001'),
                'api-transfer-order-list',
                {'reference': 'TO-9002'},
            ),
        ]

        self.normal = common.models.ParameterTemplate.objects.create(name='Color')
        self.unique = common.models.ParameterTemplate.objects.create(
            name='Asset ID',
            unique=common.models.ParameterTemplate.UniqueOptions.MODEL_TYPE,
        )

    def add_parameter(self, instance, template, data):
        """Add a parameter to the provided instance."""
        return common.models.Parameter.objects.create(
            template=template,
            model_type=instance.get_content_type(),
            model_id=instance.pk,
            data=data,
        )

    def duplicate(self, instance, url, data, expected_code=201, **options):
        """Duplicate the provided instance via the API."""
        return self.post(
            reverse(url),
            {**data, 'duplicate': {'original': instance.pk, **options}},
            expected_code=expected_code,
        )

    def get_new_instance(self, instance, response):
        """Return the new instance which was created by the API."""
        # The stock API returns a list of items
        data = response.data[0] if isinstance(response.data, list) else response.data

        self.assertNotEqual(data['pk'], instance.pk)
        return type(instance).objects.get(pk=data['pk'])

    def test_model_coverage(self):
        """Every model which supports parameters must be covered by these tests."""
        from common.validators import parameter_model_types

        self.assertEqual(
            {instance._meta.model_name for instance, _url, _data in self.entries},
            {model._meta.model_name for model in parameter_model_types()}
            - self.NOT_DUPLICABLE,
        )

    def test_duplicate_parameters(self):
        """Parameters without a uniqueness requirement are copied."""
        for instance, url, data in self.entries:
            with self.subTest(model=instance._meta.model_name):
                self.add_parameter(instance, self.normal, 'Red')

                new = self.get_new_instance(
                    instance, self.duplicate(instance, url, data, copy_parameters=True)
                )
                self.assertEqual(new.parameters_map(), {'Color': 'Red'})

    def test_duplicate_unique_parameters(self):
        """An instance with 'unique' parameters cannot be duplicated with 'copy_parameters'."""
        for instance, url, data in self.entries:
            with self.subTest(model=instance._meta.model_name):
                self.add_parameter(instance, self.normal, 'Red')
                self.add_parameter(instance, self.unique, 'ABC123')

                expected = {'Color': 'Red', 'Asset ID': 'ABC123'}
                count = type(instance).objects.count()

                # Parameters are copied by default, if the option is not specified
                for options in [
                    {'copy_parameters': True},
                    {'skip_unique_parameters': False},
                    {},
                ]:
                    response = self.duplicate(
                        instance, url, data, expected_code=400, **options
                    )

                    errors = response.data['duplicate']['skip_unique_parameters']
                    self.assertEqual(len(errors), 1)
                    self.assertIn('Asset ID', str(errors[0]))
                    self.assertNotIn('Color', str(errors[0]))

                    # No new instance has been created
                    self.assertEqual(type(instance).objects.count(), count)

                # The instance can be duplicated without copying parameters
                new = self.get_new_instance(
                    instance, self.duplicate(instance, url, data, copy_parameters=False)
                )
                self.assertEqual(new.parameters_map(), {})

                # The original parameters are unchanged
                self.assertEqual(instance.parameters_map(), expected)

    def test_duplicate_skip_unique_parameters(self):
        """The 'skip_unique_parameters' option copies all other parameters."""
        for instance, url, data in self.entries:
            with self.subTest(model=instance._meta.model_name):
                self.add_parameter(instance, self.normal, 'Red')
                self.add_parameter(instance, self.unique, 'ABC123')

                new = self.get_new_instance(
                    instance,
                    self.duplicate(instance, url, data, skip_unique_parameters=True),
                )
                self.assertEqual(new.parameters_map(), {'Color': 'Red'})
                self.assertEqual(
                    instance.parameters_map(), {'Color': 'Red', 'Asset ID': 'ABC123'}
                )


class AttachmentAPITests(InvenTreeAPITestCase):
    """Tests for the Attachment API."""

    def test_attachments(self):
        """Test API functionality for attachments."""
        from common.models import Attachment
        from part.models import Part

        self.assignRole('part.add')

        part = Part.objects.create(name='Test Part', description='A part for testing')

        N = Attachment.objects.count()

        # Upload multiple attachments against the part instance
        for ii in range(5):
            file_object = io.StringIO('Hello world')
            file_object.seek(0)

            fn = f'test_file_{ii}.txt'

            content_file = ContentFile(file_object.read(), name=fn)

            url = reverse('api-attachment-list')

            response = self.post(
                url,
                data={
                    'model_type': 'part',
                    'model_id': part.pk,
                    'attachment': content_file,
                    'comment': f'This is test file {ii}',
                },
                format='multipart',
                expected_code=201,
            )

            data = response.data

            # Check that the file has actually been created
            self.assertEqual(data['filename'], fn)
            self.assertTrue(
                default_storage.exists(data['attachment'].replace('/media/', ''))
            )

        # Check that we have the expected number of attachments
        self.assertEqual(Attachment.objects.count(), N + 5)
        self.assertEqual(part.attachments.count(), 5)

        # Let's rename one of the attachments
        att = part.attachments.first()
        self.assertEqual(att.basename, 'test_file_0.txt')

        url = reverse('api-attachment-detail', kwargs={'pk': att.pk})

        # A few failed attempts
        for new_name in [
            'different_ext.docx',
            'test_file_1.txt',
            '../../test_file.txt',
        ]:
            print('- ATTEMPTING:', new_name)
            response = self.patch(url, data={'filename': new_name}, expected_code=400)

        att.refresh_from_db()
        self.assertEqual(att.basename, 'test_file_0.txt')

        # Let's try seriously this time
        new_name = 'a_new_file.txt'
        response = self.patch(url, data={'filename': new_name}, expected_code=200)

        att.refresh_from_db()
        self.assertEqual(att.basename, new_name)

        # Check that the file has been renamed on disk
        self.assertTrue(
            default_storage.exists(f'attachments/part/{part.pk}/{new_name}')
        )
        self.assertFalse(
            default_storage.exists(f'attachments/part/{part.pk}/test_file_0.txt')
        )

        # Next, let's delete the attachment manually - via the API
        response = self.delete(url, expected_code=403)
        self.assignRole('part.delete')
        response = self.delete(url, expected_code=204)

        # Check that the file has been deleted from disk
        self.assertFalse(
            default_storage.exists(f'attachments/part/{part.pk}/{new_name}')
        )

        self.assertEqual(Attachment.objects.count(), N + 4)
        self.assertEqual(part.attachments.count(), 4)

        # Fetch the remaining attachments
        attachments = list(part.attachments.all())

        # Now, delete the part instance
        part.active = False
        part.save()
        part.delete()

        self.assertEqual(Attachment.objects.count(), N)

        for att in attachments:
            # Ensure that the file associated with each attachment has been removed
            self.assertFalse(default_storage.exists(att.attachment.path))

    def test_attachment_read_permissions(self):
        """Test that reading attachments is gated on the linked model's own view permission.

        A user should not be able to list or retrieve attachments linked to a model
        type they have no view permission for, even though attachments themselves
        have no RuleSet of their own (see users.ruleset.get_ruleset_ignore).
        """
        from common.models import Attachment
        from part.models import Part
        from stock.models import StockItem

        part = Part.objects.create(name='Attachable Part', description='A part')
        item = StockItem.objects.create(part=part, quantity=10)

        part_attachment = Attachment.objects.create(
            model_type='part',
            model_id=part.pk,
            comment='part attachment',
            link='https://example.com/part',
        )
        stock_attachment = Attachment.objects.create(
            model_type='stockitem',
            model_id=item.pk,
            comment='stock attachment',
            link='https://example.com/stock',
        )

        # User has no roles at all - should see nothing, and be denied on direct retrieve
        list_url = reverse('api-attachment-list')
        response = self.get(list_url, expected_code=200)
        result_ids = {result['pk'] for result in response.data}
        self.assertNotIn(part_attachment.pk, result_ids)
        self.assertNotIn(stock_attachment.pk, result_ids)

        self.get(
            reverse('api-attachment-detail', kwargs={'pk': part_attachment.pk}),
            expected_code=403,
        )
        self.get(
            reverse('api-attachment-detail', kwargs={'pk': stock_attachment.pk}),
            expected_code=403,
        )

        # Grant 'view' permission on 'part' only
        self.assignRole('part.view')

        response = self.get(list_url, expected_code=200)
        result_ids = {result['pk'] for result in response.data}
        self.assertIn(part_attachment.pk, result_ids)
        self.assertNotIn(stock_attachment.pk, result_ids)

        self.get(
            reverse('api-attachment-detail', kwargs={'pk': part_attachment.pk}),
            expected_code=200,
        )
        self.get(
            reverse('api-attachment-detail', kwargs={'pk': stock_attachment.pk}),
            expected_code=403,
        )

        # Granting 'stock' view permission too now exposes both
        self.assignRole('stock.view')

        response = self.get(list_url, expected_code=200)
        result_ids = {result['pk'] for result in response.data}
        self.assertIn(part_attachment.pk, result_ids)
        self.assertIn(stock_attachment.pk, result_ids)

        self.get(
            reverse('api-attachment-detail', kwargs={'pk': stock_attachment.pk}),
            expected_code=200,
        )


class InstanceInfoAPITests(InvenTreeAPITestCase):
    """API tests for the InstanceInfoView (aggregated attachment/note/parameter counts)."""

    roles = []

    def setUp(self):
        """Create a Part instance to query counts against."""
        from part.models import Part

        super().setUp()

        self.part = Part.objects.create(name='Instance Info Test Part', description='x')

    def _url(self, model_type=None, model_id=None):
        params = {}
        if model_type is not None:
            params['model_type'] = model_type
        if model_id is not None:
            params['model_id'] = model_id
        return reverse('api-instance-info'), params

    def test_missing_params(self):
        """Both model_type and model_id are required."""
        url, _params = self._url()
        response = self.get(url, expected_code=400)
        self.assertIn('model_type', response.data)
        self.assertIn('model_id', response.data)

    def test_invalid_model_id(self):
        """A non-numeric model_id is rejected."""
        url, params = self._url('part', 'not-a-number')
        response = self.get(url, data=params, expected_code=400)
        self.assertIn('model_id', response.data)

    def test_zero_counts(self):
        """A part with no attachments/notes/parameters returns all zeros."""
        url, params = self._url('part', self.part.pk)
        response = self.get(url, data=params, expected_code=200)

        self.assertEqual(response.data['attachment_count'], 0)
        self.assertEqual(response.data['note_count'], 0)
        self.assertEqual(response.data['parameter_count'], 0)

    def test_nonexistent_model_type(self):
        """An unsupported/unrecognized model_type returns all zeros, not an error."""
        url, params = self._url('not_a_real_model', 1)
        response = self.get(url, data=params, expected_code=200)

        self.assertEqual(response.data['attachment_count'], 0)
        self.assertEqual(response.data['note_count'], 0)
        self.assertEqual(response.data['parameter_count'], 0)

    def test_counts_reflect_related_objects(self):
        """Counts reflect actual attachments/notes/parameters attached to the instance."""
        from django.contrib.contenttypes.models import ContentType

        from common.models import Note, Parameter, ParameterTemplate
        from part.models import Part

        # note_count requires 'view' permission on the target model (see
        # test_note_count_respects_view_permission for that behaviour in isolation)
        self.assignRole('part.view')

        part_ct = ContentType.objects.get_for_model(Part)

        common.models.Attachment.objects.create(
            model_type='part',
            model_id=self.part.pk,
            link='https://example.com',
            comment='test attachment',
        )

        Note.objects.create(
            model_type=part_ct, model_id=self.part.pk, title='N', content='<p>x</p>'
        )

        template = ParameterTemplate.objects.create(name='Colour')
        Parameter.objects.create(
            template=template, model_type=part_ct, model_id=self.part.pk, data='Red'
        )

        url, params = self._url('part', self.part.pk)
        response = self.get(url, data=params, expected_code=200)

        self.assertEqual(response.data['attachment_count'], 1)
        self.assertEqual(response.data['note_count'], 1)
        self.assertEqual(response.data['parameter_count'], 1)

    def test_counts_respect_view_permission(self):
        """Check that the user's view permission on the target model affects the counts returned."""
        from django.contrib.contenttypes.models import ContentType

        from common.models import Note, Parameter, ParameterTemplate
        from part.models import Part

        part_ct = ContentType.objects.get_for_model(Part)

        common.models.Attachment.objects.create(
            model_type='part',
            model_id=self.part.pk,
            link='https://example.com',
            comment='test attachment',
        )
        Note.objects.create(
            model_type=part_ct, model_id=self.part.pk, title='N', content='<p>x</p>'
        )
        template = ParameterTemplate.objects.create(name='Colour')
        Parameter.objects.create(
            template=template, model_type=part_ct, model_id=self.part.pk, data='Red'
        )

        # No roles assigned - user cannot view Part notes
        url, params = self._url('part', self.part.pk)
        response = self.get(url, data=params, expected_code=200)

        self.assertEqual(response.data['attachment_count'], 0)
        self.assertEqual(response.data['note_count'], 0)
        self.assertEqual(response.data['parameter_count'], 0)
        self.assertIsNone(response.data['locked'])

        # Once granted view permission, all counts become visible
        self.assignRole('part.view')
        response = self.get(url, data=params, expected_code=200)
        self.assertEqual(response.data['attachment_count'], 1)
        self.assertEqual(response.data['note_count'], 1)
        self.assertEqual(response.data['parameter_count'], 1)
        self.assertIsNotNone(response.data['locked'])


class NoteAPITests(InvenTreeAPITestCase):
    """API tests for the Note model, focusing on the 'primary' flag behaviour."""

    def setUp(self):
        """Create a Part instance to attach notes to."""
        from part.models import Part

        super().setUp()

        self.assignRole('part.add')

        self.part = Part.objects.create(
            name='Test Part', description='A part for testing notes'
        )

    def _note_url(self, pk=None):
        if pk:
            return reverse('api-note-detail', kwargs={'pk': pk})
        return reverse('api-note-list')

    def _create_note(self, title, primary=None, expected_code=201):
        data = {'model_type': 'part', 'model_id': self.part.pk, 'title': title}
        if primary is not None:
            data['primary'] = primary
        return self.post(self._note_url(), data=data, expected_code=expected_code)

    def test_first_note_is_primary(self):
        """A note created when no other notes exist is automatically primary."""
        response = self._create_note('Only Note')
        self.assertTrue(response.data['primary'])

    def test_second_note_not_primary_by_default(self):
        """Notes created after the first are not primary by default."""
        first = self._create_note('First Note')
        second = self._create_note('Second Note')

        self.assertTrue(first.data['primary'])
        self.assertFalse(second.data['primary'])

        # Confirm the first is still marked primary in the database
        from common.models import Note

        self.assertTrue(Note.objects.get(pk=first.data['pk']).primary)

    def test_setting_primary_clears_others(self):
        """Marking a note as primary demotes all sibling notes."""
        first = self._create_note('First Note')
        second = self._create_note('Second Note')
        third = self._create_note('Third Note')

        # Only the first should be primary after creation
        self.assertTrue(first.data['primary'])
        self.assertFalse(second.data['primary'])
        self.assertFalse(third.data['primary'])

        # Promote the third note via PATCH
        response = self.patch(
            self._note_url(third.data['pk']), data={'primary': True}, expected_code=200
        )
        self.assertTrue(response.data['primary'])

        # Verify via the list endpoint that only the third is primary
        list_response = self.get(
            self._note_url(),
            data={'model_type': 'part', 'model_id': self.part.pk},
            expected_code=200,
        )
        primary_pks = [n['pk'] for n in list_response.data if n['primary']]
        self.assertEqual(primary_pks, [third.data['pk']])

    def test_creating_primary_note_demotes_existing_primary(self):
        """Explicitly creating a new note with primary=True demotes the existing primary note.

        Regression test: DRF auto-generates a UniqueTogetherValidator from the
        'unique_primary_note_per_model' partial unique constraint, which used to
        reject this at the serializer-validation stage (before Note.save()'s
        demote-then-save logic ever ran), raising a spurious 'unique set' error.
        """
        first = self._create_note('First Note')
        self.assertTrue(first.data['primary'])

        second = self._create_note('Second Note', primary=True)
        self.assertTrue(second.data['primary'])

        from common.models import Note

        self.assertFalse(Note.objects.get(pk=first.data['pk']).primary)
        self.assertTrue(Note.objects.get(pk=second.data['pk']).primary)

    def test_primary_flag_isolated_per_model_instance(self):
        """Primary flag changes on one model instance do not affect notes on another."""
        from part.models import Part

        other_part = Part.objects.create(name='Other Part', description='Another part')

        note_a = self._create_note('Note on Part A')
        self.assertTrue(note_a.data['primary'])

        # Create a note on the other part; it should be primary for *that* part
        note_b_response = self.post(
            self._note_url(),
            data={
                'model_type': 'part',
                'model_id': other_part.pk,
                'title': 'Note on Part B',
            },
            expected_code=201,
        )
        self.assertTrue(note_b_response.data['primary'])

        # The note on Part A should still be primary
        note_a_detail = self.get(self._note_url(note_a.data['pk']), expected_code=200)
        self.assertTrue(note_a_detail.data['primary'])

    def test_phantom_row_race_retries_instead_of_500(self):
        """Two concurrent creates of the *first* note for an instance must not 500.

        Note.save()'s select_for_update() sibling lock has nothing to lock when no
        sibling note exists yet, so it cannot by itself serialize two concurrent
        creates of the first note for the same model instance - both can decide
        they're primary before either commits. This can't be reproduced
        deterministically with real threads inside a TestCase (each test runs
        inside one wrapped, uncommitted transaction), so instead force the exact
        failure mode Note.save() must handle: make its own first INSERT attempt
        collide with the unique_primary_note_per_model constraint, as a genuine
        second concurrent request's already-committed row would, and confirm it
        retries as a non-primary note instead of letting the IntegrityError
        surface as a raw 500.
        """
        from unittest import mock

        from django.contrib.contenttypes.models import ContentType
        from django.db import IntegrityError
        from django.db.models import Model as DjangoModel

        from common.models import Note

        note = Note(
            model_type=ContentType.objects.get_for_model(self.part.__class__),
            model_id=self.part.pk,
            title='Racing Note',
            content='',
        )

        original_save = DjangoModel.save
        attempts = []

        def flaky_save(self_obj, *args, **kwargs):
            """Fail the first save attempt for `note` only; behave normally otherwise."""
            if self_obj is note and not attempts:
                attempts.append(1)
                raise IntegrityError(
                    'duplicate key value violates unique constraint '
                    '"unique_primary_note_per_model"'
                )
            return original_save(self_obj, *args, **kwargs)

        with mock.patch.object(DjangoModel, 'save', new=flaky_save):
            note.save()

        # Lost the (simulated) race - demoted to non-primary, not left unsaved
        self.assertFalse(note.primary)
        self.assertTrue(Note.objects.filter(pk=note.pk).exists())
        self.assertEqual(len(attempts), 1)

    def test_locked_instance(self):
        """Notes cannot be changed while the linked instance is locked."""
        self.assignRole('part.view')
        self.assignRole('part.change')

        info = {'model_type': 'part', 'model_id': self.part.pk}
        note = self._create_note('Note').data
        url = self._note_url(note['pk'])

        self.part.locked = True
        self.part.save()

        # Part locking is disabled - part is not locked
        set_global_setting('PART_ENABLE_LOCKING', False)
        self.assertFalse(self.get(reverse('api-instance-info'), info).data['locked'])
        self.patch(url, {'title': 'Edited'}, expected_code=200)

        # Part locking is enabled - part is locked
        set_global_setting('PART_ENABLE_LOCKING', True)
        self.assertTrue(self.get(reverse('api-instance-info'), info).data['locked'])
        self._create_note('Another', expected_code=403)
        self.patch(url, {'title': 'Edited again'}, expected_code=403)
        self.delete(url, expected_code=403)
        self.get(url, expected_code=200)


class NoteModelTypeValidationTests(InvenTreeAPITestCase):
    """Tests that Note.model_type is restricted to models which support notes.

    Covers both the model-level validator (common.validators.validate_note_model_type,
    attached via Note.model_type's `validators` and invoked explicitly in Note.clean(),
    so it applies to any code path - not just the DRF serializer) and the API-level
    check (ContentTypeField(mixin_class=InvenTreeNoteMixin, ...)) - both derive from
    the same InvenTreeNoteMixin-based lookup, rather than maintaining separate lists.
    """

    def test_model_rejects_unsupported_content_type(self):
        """Note.full_clean() rejects a content type which does not support notes."""
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType
        from django.core.exceptions import ValidationError

        from common.models import Note

        user_ct = ContentType.objects.get_for_model(get_user_model())

        note = Note(model_type=user_ct, model_id=1, title='Bad Note')

        with self.assertRaises(ValidationError) as cm:
            note.full_clean()
        self.assertIn('model_type', cm.exception.message_dict)

    def test_save_rejects_unsupported_content_type(self):
        """Note.save() rejects a content type which does not support notes.

        Note.clean() explicitly invokes the shared validator, so this is caught
        even when full_clean()/clean_fields() is never called - e.g. direct
        Note.objects.create() calls from the admin, shell, or other app code.
        """
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType
        from django.core.exceptions import ValidationError

        from common.models import Note

        user_ct = ContentType.objects.get_for_model(get_user_model())

        with self.assertRaises(ValidationError):
            Note.objects.create(model_type=user_ct, model_id=1, title='Bad Note')

        self.assertFalse(Note.objects.filter(title='Bad Note').exists())

    def test_model_accepts_supported_content_type(self):
        """Note.full_clean() accepts a content type which does support notes."""
        from django.contrib.contenttypes.models import ContentType

        from common.models import Note
        from part.models import Part

        part_ct = ContentType.objects.get_for_model(Part)

        note = Note(model_type=part_ct, model_id=1, title='Good Note')
        note.full_clean()

    def test_api_rejects_unsupported_content_type(self):
        """The Note API rejects a model_type which does not support notes."""
        self.assignRole('part.change')

        response = self.post(
            reverse('api-note-list'),
            data={'model_type': 'auth.user', 'model_id': 1, 'title': 'Bad Note'},
            expected_code=400,
        )
        self.assertIn('model_type', response.data)


class NoteContentSanitizationTests(InvenTreeAPITestCase):
    """Security tests for the Note API 'content' field.

    The content field accepts raw HTML which is sanitized by nh3 before
    persistence. These tests verify that known XSS vectors are neutralised
    both at the model level (Note.clean()) and through the API (POST/PATCH).
    """

    def setUp(self):
        """Create a Part instance to attach notes to."""
        from part.models import Part

        super().setUp()

        self.assignRole('part.add')

        self.part = Part.objects.create(
            name='Security Test Part', description='Part for note security testing'
        )

    def _note_url(self, pk=None):
        if pk:
            return reverse('api-note-detail', kwargs={'pk': pk})
        return reverse('api-note-list')

    def _create_note_with_content(self, content, expected_code=201):
        return self.post(
            self._note_url(),
            data={
                'model_type': 'part',
                'model_id': self.part.pk,
                'title': 'Security Test Note',
                'content': content,
            },
            expected_code=expected_code,
        )

    # -------------------------------------------------------------------------
    # Model-level sanitization (Note.clean() called directly)
    # -------------------------------------------------------------------------

    def test_model_clean_strips_script_tags(self):
        """Note.clean() removes <script> tags, preserving safe surrounding content."""
        from django.contrib.contenttypes.models import ContentType

        from common.models import Note

        ct = ContentType.objects.get_for_model(self.part.__class__)
        note = Note(
            model_type=ct,
            model_id=self.part.pk,
            title='Model-level test',
            content="<script>alert('xss')</script><p>Safe content</p>",
        )
        note.clean()
        self.assertNotIn('<script', note.content.lower())
        self.assertIn('Safe content', note.content)

    def test_model_clean_strips_event_handlers(self):
        """Note.clean() strips inline event-handler attributes from allowed tags."""
        from django.contrib.contenttypes.models import ContentType

        from common.models import Note

        ct = ContentType.objects.get_for_model(self.part.__class__)
        note = Note(
            model_type=ct,
            model_id=self.part.pk,
            title='Event handler test',
            content='<p onclick="alert(\'xss\')">text</p>',
        )
        note.clean()
        self.assertNotIn('onclick', note.content.lower())
        self.assertIn('text', note.content)

    def test_model_clean_strips_javascript_protocol(self):
        """Note.clean() removes javascript: from href attributes."""
        from django.contrib.contenttypes.models import ContentType

        from common.models import Note

        ct = ContentType.objects.get_for_model(self.part.__class__)
        note = Note(
            model_type=ct,
            model_id=self.part.pk,
            title='Protocol test',
            content='<a href="javascript:alert(\'xss\')">link</a>',
        )
        note.clean()
        self.assertNotIn('javascript:', note.content.lower())

    # -------------------------------------------------------------------------
    # API - script injection (POST)
    # -------------------------------------------------------------------------

    def test_api_script_tag_stripped(self):
        """<script> tags are stripped when content is submitted via the API."""
        response = self._create_note_with_content(
            "<script>alert('xss')</script><p>hello</p>"
        )
        content = response.data['content']
        self.assertNotIn('<script', content.lower())
        self.assertIn('hello', content)

    def test_api_uppercase_script_stripped(self):
        """Uppercase <SCRIPT> tags are stripped."""
        response = self._create_note_with_content("<SCRIPT>alert('xss')</SCRIPT>")
        self.assertNotIn('<script', response.data['content'].lower())

    def test_api_mixed_case_script_stripped(self):
        """Mixed-case <ScRiPt> tags are stripped."""
        response = self._create_note_with_content("<ScRiPt>alert('xss')</ScRiPt>")
        self.assertNotIn('<script', response.data['content'].lower())

    # -------------------------------------------------------------------------
    # API - event handler injection
    # -------------------------------------------------------------------------

    def test_api_onerror_handler_stripped(self):
        """Onerror attribute is stripped from img tags."""
        response = self._create_note_with_content("<img src='x' onerror='alert(1)'>")
        self.assertNotIn('onerror', response.data['content'].lower())

    def test_api_onload_handler_stripped(self):
        """Onload attribute is stripped (e.g. on svg tags)."""
        response = self._create_note_with_content(
            "<svg onload='alert(1)'><rect/></svg>"
        )
        self.assertNotIn('onload', response.data['content'].lower())

    def test_api_onclick_handler_stripped(self):
        """Onclick attribute is stripped from otherwise-allowed tags."""
        response = self._create_note_with_content("<p onclick='alert(1)'>click me</p>")
        self.assertNotIn('onclick', response.data['content'].lower())

    def test_api_onmouseover_handler_stripped(self):
        """Onmouseover attribute is stripped."""
        response = self._create_note_with_content("<a onmouseover='alert(1)'>hover</a>")
        self.assertNotIn('onmouseover', response.data['content'].lower())

    def test_api_onfocus_handler_stripped(self):
        """Onfocus attribute on an input element is stripped."""
        response = self._create_note_with_content(
            "<input onfocus='alert(1)' autofocus>"
        )
        self.assertNotIn('onfocus', response.data['content'].lower())

    # -------------------------------------------------------------------------
    # API - javascript: / vbscript: protocol injection
    # -------------------------------------------------------------------------

    def test_api_javascript_href_stripped(self):
        """javascript: href is removed from anchor tags."""
        response = self._create_note_with_content(
            "<a href='javascript:alert(1)'>click</a>"
        )
        self.assertNotIn('javascript:', response.data['content'].lower())

    def test_api_javascript_href_uppercase_stripped(self):
        """JAVASCRIPT: href (uppercase) is removed from anchor tags."""
        response = self._create_note_with_content(
            "<a href='JAVASCRIPT:alert(1)'>click</a>"
        )
        self.assertNotIn('javascript:', response.data['content'].lower())

    def test_api_vbscript_href_stripped(self):
        """vbscript: href is removed from anchor tags."""
        response = self._create_note_with_content(
            "<a href='vbscript:msgbox(1)'>click</a>"
        )
        self.assertNotIn('vbscript:', response.data['content'].lower())

    # -------------------------------------------------------------------------
    # API - dangerous tag removal
    # -------------------------------------------------------------------------

    def test_api_iframe_stripped(self):
        """<iframe> tags are stripped entirely."""
        response = self._create_note_with_content(
            "<iframe src='https://evil.example.com'></iframe>"
        )
        self.assertNotIn('<iframe', response.data['content'].lower())

    def test_api_object_stripped(self):
        """<object> tags are stripped entirely."""
        response = self._create_note_with_content("<object data='evil.swf'></object>")
        self.assertNotIn('<object', response.data['content'].lower())

    def test_api_embed_stripped(self):
        """<embed> tags are stripped entirely."""
        response = self._create_note_with_content("<embed src='evil.swf'>")
        self.assertNotIn('<embed', response.data['content'].lower())

    def test_api_base_tag_stripped(self):
        """<base> tags are stripped (prevents base-URL hijacking)."""
        response = self._create_note_with_content(
            "<base href='https://evil.example.com'>"
        )
        self.assertNotIn('<base', response.data['content'].lower())

    def test_api_link_tag_stripped(self):
        """<link> tags are stripped (prevents external stylesheet injection)."""
        response = self._create_note_with_content(
            "<link rel='stylesheet' href='evil.css'>"
        )
        self.assertNotIn('<link', response.data['content'].lower())

    def test_api_meta_refresh_stripped(self):
        """<meta http-equiv=refresh> tags are stripped."""
        response = self._create_note_with_content(
            "<meta http-equiv='refresh' content='0;url=https://evil.example.com'>"
        )
        self.assertNotIn('<meta', response.data['content'].lower())

    def test_api_form_stripped(self):
        """<form> tags are stripped (prevents CSRF / phishing via injected forms)."""
        response = self._create_note_with_content(
            "<form action='https://evil.example.com'><input name='x'></form>"
        )
        self.assertNotIn('<form', response.data['content'].lower())

    # -------------------------------------------------------------------------
    # API - CSS / style injection
    # -------------------------------------------------------------------------

    def test_api_style_attribute_javascript_stripped(self):
        """Style attributes containing javascript: expressions are stripped."""
        response = self._create_note_with_content(
            "<div style='background:url(javascript:alert(1))'>x</div>"
        )
        self.assertNotIn('javascript:', response.data['content'].lower())

    def test_api_style_expression_stripped(self):
        """IE-era CSS expression() is stripped from style attributes."""
        response = self._create_note_with_content(
            '<p style="width:expression(alert(\'xss\'))">x</p>'
        )
        self.assertNotIn('expression(', response.data['content'].lower())

    # -------------------------------------------------------------------------
    # API - SVG-based XSS
    # -------------------------------------------------------------------------

    def test_api_svg_onload_stripped(self):
        """SVG with onload handler is sanitized."""
        response = self._create_note_with_content(
            "<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'>"
            "<rect width='100' height='100'/></svg>"
        )
        self.assertNotIn('onload', response.data['content'].lower())

    def test_api_svg_animate_javascript_stripped(self):
        """SVG animate element with javascript: href value is stripped."""
        response = self._create_note_with_content(
            "<svg><animate attributeName='href' values='javascript:alert(1)'/></svg>"
        )
        self.assertNotIn('javascript:', response.data['content'].lower())

    # -------------------------------------------------------------------------
    # API - data URI injection
    # -------------------------------------------------------------------------

    def test_api_data_uri_in_img_src_stripped(self):
        """data: URI in img src containing a script payload is stripped."""
        response = self._create_note_with_content(
            '<img src="data:text/html,<script>alert(1)</script>">'
        )
        content = response.data['content']
        self.assertNotIn('<script', content.lower())
        # The data: URI should be stripped from the src attribute
        self.assertNotIn('data:text/html', content.lower())

    # -------------------------------------------------------------------------
    # API - PATCH also sanitizes (not just POST)
    # -------------------------------------------------------------------------

    def test_api_patch_sanitizes_content(self):
        """Updating note content via PATCH also sanitises the payload."""
        note = self._create_note_with_content('<p>Original safe content</p>')
        pk = note.data['pk']

        response = self.patch(
            self._note_url(pk),
            data={'content': "<script>alert('xss')</script><p>Updated</p>"},
            expected_code=200,
        )
        content = response.data['content']
        self.assertNotIn('<script', content.lower())
        self.assertIn('Updated', content)

    # -------------------------------------------------------------------------
    # API - sanitized content is persisted, not just masked in response
    # -------------------------------------------------------------------------

    def test_sanitized_content_persisted_in_database(self):
        """Sanitization is applied before DB write, not only in the API response."""
        from common.models import Note

        payload = "<script>alert('xss')</script><p>Safe text</p>"
        response = self._create_note_with_content(payload)
        pk = response.data['pk']

        note = Note.objects.get(pk=pk)
        self.assertNotIn('<script', note.content.lower())
        self.assertIn('Safe text', note.content)

    # -------------------------------------------------------------------------
    # Regression - safe HTML is not over-sanitized
    # -------------------------------------------------------------------------

    def test_safe_inline_formatting_preserved(self):
        """Legitimate inline HTML (strong, em) survives sanitization."""
        safe_html = '<p>Normal <strong>bold</strong> and <em>italic</em> text</p>'
        response = self._create_note_with_content(safe_html)
        content = response.data['content']
        self.assertIn('<strong>', content)
        self.assertIn('<em>', content)

    def test_safe_https_link_preserved(self):
        """An anchor with an https:// href is kept after sanitization."""
        response = self._create_note_with_content(
            '<a href="https://example.com">documentation</a>'
        )
        content = response.data['content']
        self.assertIn('https://example.com', content)
        self.assertIn('documentation', content)

    def test_blockquote_preserved(self):
        """Block-level formatting elements such as blockquote are preserved."""
        response = self._create_note_with_content(
            '<blockquote><p>Quoted text</p></blockquote>'
        )
        content = response.data['content']
        self.assertIn('<blockquote>', content)
        self.assertIn('Quoted text', content)

    def test_empty_content_accepted(self):
        """An empty content field is valid and stored as-is."""
        response = self._create_note_with_content('')
        self.assertEqual(response.data['content'], '')

    def test_plain_text_content_preserved(self):
        """Plain text with no HTML tags is stored without modification."""
        plain = 'Just plain text, no HTML here.'
        response = self._create_note_with_content(plain)
        self.assertEqual(response.data['content'], plain)

    def test_html_entities_in_plain_text_not_executed(self):
        """HTML-entity-encoded script tags in plain text are not executed as markup."""
        # &lt;script&gt; is already-escaped user text — it should be stored
        # safely and not interpreted as a tag.
        entity_payload = '&lt;script&gt;alert(1)&lt;/script&gt;'
        response = self._create_note_with_content(entity_payload)
        content = response.data['content']
        # Must not contain a live <script> tag
        self.assertNotIn('<script', content.lower())


class AttachmentThumbnailAPITests(InvenTreeAPITestCase):
    """Tests for thumbnail generation when uploading attachments via the API."""

    def setUp(self):
        """Set up a Part instance and required roles."""
        from part.models import Part

        super().setUp()
        self.assignRole('part.add')
        self.assignRole('part.delete')
        self.part = Part.objects.create(
            name='Thumbnail Test Part', description='Part for thumbnail testing'
        )

    def _make_image_file(self, name='test.png', size=(100, 100), color='red'):
        """Return a SimpleUploadedFile containing a valid PNG image."""
        buf = io.BytesIO()
        Image.new('RGB', size, color=color).save(buf, format='PNG')
        return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

    def _upload_attachment(self, file_obj, expected_code=201):
        """Upload a file attachment against the test part and return the response."""
        return self.post(
            reverse('api-attachment-list'),
            data={
                'model_type': 'part',
                'model_id': self.part.pk,
                'attachment': file_obj,
            },
            format='multipart',
            expected_code=expected_code,
        )

    def test_thumbnail_valid_image(self):
        """Uploading a valid image file should set is_image=True and generate a thumbnail."""
        from common.models import Attachment

        response = self._upload_attachment(self._make_image_file())
        att = Attachment.objects.get(pk=response.data['pk'])

        self.assertTrue(att.is_image)
        self.assertTrue(att.thumbnail)
        self.assertTrue(default_storage.exists(att.thumbnail.name))

    def test_thumbnail_invalid_image(self):
        """Uploading a file with an image extension but invalid image data should not create a thumbnail."""
        from common.models import Attachment

        bad_file = SimpleUploadedFile(
            'corrupt.png', b'this is not image data', content_type='image/png'
        )
        response = self._upload_attachment(bad_file)
        att = Attachment.objects.get(pk=response.data['pk'])

        self.assertFalse(att.is_image)
        self.assertFalse(att.thumbnail)

    def test_thumbnail_non_image_file(self):
        """Uploading a non-image file should leave is_image=False with no thumbnail."""
        from common.models import Attachment

        txt_file = SimpleUploadedFile(
            'document.txt', b'Hello, InvenTree!', content_type='text/plain'
        )
        response = self._upload_attachment(txt_file)
        att = Attachment.objects.get(pk=response.data['pk'])

        self.assertFalse(att.is_image)
        self.assertFalse(att.thumbnail)

    def test_thumbnail_large_image(self):
        """A large image attachment should produce a thumbnail no larger than THUMBNAIL_SIZE on each side."""
        from common.models import Attachment

        response = self._upload_attachment(self._make_image_file(size=(1000, 1000)))
        att = Attachment.objects.get(pk=response.data['pk'])

        self.assertTrue(att.is_image)
        self.assertTrue(att.thumbnail)

        thumb_data = default_storage.open(att.thumbnail.name).read()
        thumb_img = Image.open(io.BytesIO(thumb_data))
        self.assertLessEqual(thumb_img.width, Attachment.THUMBNAIL_SIZE)
        self.assertLessEqual(thumb_img.height, Attachment.THUMBNAIL_SIZE)

    def test_thumbnail_deleted_with_attachment(self):
        """Deleting an attachment via the API should also remove its thumbnail from storage."""
        from common.models import Attachment

        response = self._upload_attachment(self._make_image_file())
        att = Attachment.objects.get(pk=response.data['pk'])

        self.assertTrue(att.thumbnail)
        thumb_name = att.thumbnail.name
        att_name = att.attachment.name

        self.assertTrue(default_storage.exists(att_name))
        self.assertTrue(default_storage.exists(thumb_name))

        self.delete(
            reverse('api-attachment-detail', kwargs={'pk': att.pk}), expected_code=204
        )

        self.assertFalse(default_storage.exists(att_name))
        self.assertFalse(default_storage.exists(thumb_name))

    def test_thumbnail_zero_byte_file(self):
        """Uploading a zero-byte file should be rejected by Django's file validation before reaching thumbnail logic."""
        empty_file = SimpleUploadedFile('empty.png', b'', content_type='image/png')
        # Django's FileField rejects empty uploads at the serializer/validation layer
        response = self._upload_attachment(empty_file, expected_code=400)
        self.assertIn('attachment', response.data)

    def test_thumbnail_link_attachment(self):
        """An attachment created with an external link (no file) should not generate a thumbnail."""
        from common.models import Attachment

        response = self.post(
            reverse('api-attachment-list'),
            data={
                'model_type': 'part',
                'model_id': self.part.pk,
                'link': 'https://example.com/some/resource',
            },
            format='multipart',
            expected_code=201,
        )

        att = Attachment.objects.get(pk=response.data['pk'])

        self.assertFalse(att.is_image)
        self.assertFalse(att.thumbnail)

    def test_is_image_filter(self):
        """The is_image filter on the attachment list endpoint should return only matching attachments."""
        url = reverse('api-attachment-list')
        base_filters = {'model_type': 'part', 'model_id': self.part.pk}

        # Upload one valid image and three non-image attachments
        self._upload_attachment(self._make_image_file('img1.png'))
        self._upload_attachment(
            SimpleUploadedFile(
                'corrupt.png', b'not image data', content_type='image/png'
            )
        )
        self._upload_attachment(
            SimpleUploadedFile('doc.txt', b'hello', content_type='text/plain')
        )
        self.post(
            url,
            data={**base_filters, 'link': 'https://example.com/resource'},
            format='multipart',
            expected_code=201,
        )

        all_attachments = self.get(url, base_filters, expected_code=200).data
        self.assertEqual(len(all_attachments), 4)

        # is_image=true → only the valid image
        images = self.get(
            url, {**base_filters, 'is_image': 'true'}, expected_code=200
        ).data
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0]['is_image'])

        # is_image=false → the three non-image attachments
        non_images = self.get(
            url, {**base_filters, 'is_image': 'false'}, expected_code=200
        ).data
        self.assertEqual(len(non_images), 3)
        self.assertTrue(all(not a['is_image'] for a in non_images))

    def test_upload_exceeds_size_limit(self):
        """Uploading a file that exceeds INVENTREE_UPLOAD_MAX_SIZE should be rejected with a 400 error."""
        from common.settings import get_global_setting, set_global_setting

        original_limit = get_global_setting('INVENTREE_UPLOAD_MAX_SIZE')
        # Use a 1 MB ceiling so the test file stays small and fast
        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 1, change_user=None)

        limit_bytes = 1 * 1024 * 1024

        try:
            # File exactly at the limit — validator uses >, so this must be accepted
            self._upload_attachment(
                SimpleUploadedFile(
                    'at_limit.txt', b'\x00' * limit_bytes, content_type='text/plain'
                ),
                expected_code=201,
            )

            # File one byte over the limit — must be rejected
            response = self._upload_attachment(
                SimpleUploadedFile(
                    'over_limit.txt',
                    b'\x00' * (limit_bytes + 1),
                    content_type='text/plain',
                ),
                expected_code=400,
            )
            self.assertIn('attachment', response.data)
        finally:
            set_global_setting(
                'INVENTREE_UPLOAD_MAX_SIZE', original_limit, change_user=None
            )


class TagAPITests(InvenTreeAPITestCase):
    """Tests for the Tag API endpoints and tag-based filtering."""

    roles = 'all'

    LIST_URL = 'api-tag-list'
    DETAIL_URL = 'api-tag-detail'

    def setUp(self):
        """Create a small set of tagged objects for filter testing."""
        super().setUp()

        from part.models import Part

        self.part_a = Part.objects.create(
            name='Tagged Part A', description='Part with apple and banana tags'
        )
        self.part_b = Part.objects.create(
            name='Tagged Part B', description='Part with apple tag only'
        )
        self.part_c = Part.objects.create(
            name='Untagged Part C', description='Part with no tags'
        )

        self.part_a.tags.add('apple', 'banana')
        self.part_b.tags.add('apple')

    # ------------------------------------------------------------------
    # Tag list / CRUD
    # ------------------------------------------------------------------

    def test_tag_list(self):
        """Tag list endpoint should return all existing tags."""
        url = reverse(self.LIST_URL)
        response = self.get(url)

        names = {t['name'] for t in response.data}
        self.assertIn('apple', names)
        self.assertIn('banana', names)

    def test_tag_create(self):
        """Staff users should be able to create tags via POST."""
        url = reverse(self.LIST_URL)
        n = Tag.objects.count()

        response = self.post(url, {'name': 'cherry'}, expected_code=201)
        self.assertEqual(response.data['name'], 'cherry')
        self.assertEqual(Tag.objects.count(), n + 1)

    def test_tag_create_non_staff(self):
        """Non-staff users must not be able to create tags."""
        self.user.is_staff = False
        self.user.save()

        url = reverse(self.LIST_URL)
        self.post(url, {'name': 'forbidden'}, expected_code=403)

    def test_tag_edit(self):
        """Staff users should be able to rename a tag via PATCH."""
        tag = Tag.objects.get(name='banana')
        url = reverse(self.DETAIL_URL, kwargs={'pk': tag.pk})

        response = self.patch(url, {'name': 'blueberry'}, expected_code=200)
        self.assertEqual(response.data['name'], 'blueberry')

        tag.refresh_from_db()
        self.assertEqual(tag.name, 'blueberry')

    def test_tag_delete(self):
        """Staff users should be able to delete a tag."""
        tag = Tag.objects.get(name='banana')
        url = reverse(self.DETAIL_URL, kwargs={'pk': tag.pk})

        self.delete(url, expected_code=204)
        self.assertFalse(Tag.objects.filter(name='banana').exists())

    def test_tag_search(self):
        """The list endpoint should support free-text search."""
        url = reverse(self.LIST_URL)

        response = self.get(url, data={'search': 'app'})
        names = [t['name'] for t in response.data]
        self.assertIn('apple', names)
        self.assertNotIn('banana', names)

    # ------------------------------------------------------------------
    # Filter by model type
    # ------------------------------------------------------------------

    def test_tag_filter_model_type(self):
        """Tags applied to a given model type should be returned when filtering by model_type."""
        url = reverse(self.LIST_URL)

        # Filter for tags applied to Part objects
        response = self.get(url, data={'model_type': 'part.part'})
        names = {t['name'] for t in response.data}

        self.assertIn('apple', names)
        self.assertIn('banana', names)

    def test_tag_filter_model_type_unrelated(self):
        """Filtering by a model type that has no tagged objects should return an empty list."""
        url = reverse(self.LIST_URL)

        # StockItem has no tagged objects in this test
        response = self.get(url, data={'model_type': 'stock.stockitem'})
        self.assertEqual(len(response.data), 0)

    def test_tag_filter_model_type_invalid(self):
        """An unrecognised model_type value should return a 400 error."""
        url = reverse(self.LIST_URL)
        self.get(url, data={'model_type': 'notanapp.notamodel'}, expected_code=400)

    # ------------------------------------------------------------------
    # Filter Part list by tags
    # ------------------------------------------------------------------

    def test_part_filter_single_tag(self):
        """Filtering parts by a single tag should return only parts with that tag."""
        url = reverse('api-part-list')

        response = self.get(url, data={'tag_name': 'apple'})
        pks = {p['pk'] for p in response.data}

        self.assertIn(self.part_a.pk, pks)
        self.assertIn(self.part_b.pk, pks)
        self.assertNotIn(self.part_c.pk, pks)

    def test_part_filter_multiple_tags_and(self):
        """Filtering by comma-separated tags should return only parts that have ALL tags."""
        url = reverse('api-part-list')

        response = self.get(url, data={'tag_name': 'apple,banana'})
        pks = {p['pk'] for p in response.data}

        self.assertIn(self.part_a.pk, pks)
        self.assertNotIn(self.part_b.pk, pks)  # only has 'apple'
        self.assertNotIn(self.part_c.pk, pks)  # no tags at all

    def test_part_filter_tag_case_insensitive(self):
        """Tag filtering should be case-insensitive."""
        url = reverse('api-part-list')

        response = self.get(url, data={'tag_name': 'APPLE'})
        pks = {p['pk'] for p in response.data}

        self.assertIn(self.part_a.pk, pks)
        self.assertIn(self.part_b.pk, pks)

    def test_part_filter_nonexistent_tag(self):
        """Filtering by a tag that no part has should return an empty result set."""
        url = reverse('api-part-list')

        response = self.get(url, data={'tag_name': 'doesnotexist'})
        self.assertEqual(len(response.data), 0)

    def test_part_filter_tag_whitespace(self):
        """Whitespace around comma-separated tag names should be ignored."""
        url = reverse('api-part-list')

        response = self.get(url, data={'tag_name': ' apple , banana '})
        pks = {p['pk'] for p in response.data}

        self.assertIn(self.part_a.pk, pks)
        self.assertNotIn(self.part_b.pk, pks)

    # ------------------------------------------------------------------
    # 'tags' as an OptionalField (data inclusion, not filtering)
    # ------------------------------------------------------------------
    #
    # Every serializer below wires up its 'tags' field via
    # `common.filters.enable_tags_filter()`, with `default_include=False` -
    # so a plain detail request should never include tag data, and it should
    # only appear when the caller explicitly asks for it via `?tags=true`.

    def test_part_detail_tags_excluded_by_default(self):
        """A plain part detail request should not include tag data."""
        url = reverse('api-part-detail', kwargs={'pk': self.part_a.pk})

        response = self.get(url, expected_code=200)
        self.assertNotIn('tags', response.data)

    def test_part_detail_tags_included_via_query_param(self):
        """Requesting '?tags=true' on part detail should include the part's tag names."""
        url = reverse('api-part-detail', kwargs={'pk': self.part_a.pk})

        response = self.get(url, data={'tags': 'true'}, expected_code=200)
        self.assertIn('tags', response.data)
        self.assertEqual(set(response.data['tags']), {'apple', 'banana'})

        # An untagged part should report an empty list, not omit the field
        url = reverse('api-part-detail', kwargs={'pk': self.part_c.pk})
        response = self.get(url, data={'tags': 'true'}, expected_code=200)
        self.assertIn('tags', response.data)
        self.assertEqual(response.data['tags'], [])

    def test_part_list_tags_query_param_collides_with_tag_filter(self):
        """On the list endpoint, '?tags=true' is *not* the OptionalField inclusion flag.

        `PartFilter` (the list endpoint's FilterSet) declares its own 'tags' field
        (a `TagsFilter`, for filtering by tag name - see the `test_part_filter_*`
        tests above), which shadows the serializer's 'tags' OptionalField: both are
        wired to the same query parameter name. django-filter processes the
        FilterSet before the serializer runs, so '?tags=true' is filtered as "must
        have a tag named 'true'" - which nothing does - rather than being treated
        as a request to include each part's tag data.

        This is presumably not the intended behaviour for a client trying to
        request tag data on a list endpoint, but it is the current, real
        behaviour - this test locks it in so a change to either `PartFilter` or
        `enable_tags_filter()` is a deliberate decision rather than an accident.
        """
        url = reverse('api-part-list')

        response = self.get(url, data={'tag_name': 'true'}, expected_code=200)
        self.assertEqual(response.data, [])


class SelectionListLockedTest(InvenTreeAPITestCase):
    """Tests that a locked SelectionList rejects all entry mutations."""

    def setUp(self):
        """Create a locked SelectionList with one entry."""
        super().setUp()

        self.sel_list = SelectionList.objects.create(name='Locked List', locked=True)
        self.entry = SelectionListEntry.objects.create(
            list=self.sel_list, value='v1', label='Entry 1'
        )

        self.list_url = reverse(
            'api-selectionlist-detail', kwargs={'pk': self.sel_list.pk}
        )
        self.entry_list_url = reverse(
            'api-selectionlistentry-list', kwargs={'pk': self.sel_list.pk}
        )
        self.entry_detail_url = reverse(
            'api-selectionlistentry-detail',
            kwargs={'pk': self.sel_list.pk, 'entrypk': self.entry.pk},
        )

    def test_create_entry_locked(self):
        """POST a new entry to a locked list should be rejected."""
        response = self.post(
            self.entry_list_url,
            {'list': self.sel_list.pk, 'value': 'v2', 'label': 'Entry 2'},
            expected_code=400,
        )
        self.assertIn('list', response.data)
        self.assertIn('locked', str(response.data['list']).lower())

    def test_update_entry_locked(self):
        """PATCH an entry on a locked list should be rejected."""
        response = self.patch(
            self.entry_detail_url, {'label': 'Changed'}, expected_code=400
        )
        self.assertIn('list', response.data)
        self.assertIn('locked', str(response.data['list']).lower())

    def test_delete_entry_locked(self):
        """DELETE an entry from a locked list should be rejected."""
        self.delete(self.entry_detail_url, expected_code=403)
        self.assertTrue(SelectionListEntry.objects.filter(pk=self.entry.pk).exists())

    def test_patch_list_with_choices_locked(self):
        """PATCH the list with a choices payload should be rejected when locked."""
        response = self.patch(
            self.list_url,
            {'choices': [{'value': 'v2', 'label': 'New'}]},
            expected_code=400,
        )
        self.assertIn('locked', response.data)

    def test_patch_list_without_choices_preserves_entries(self):
        """PATCH the list without choices should not touch entries (even when unlocked)."""
        self.sel_list.locked = False
        self.sel_list.save()

        self.patch(self.list_url, {'name': 'Renamed List'}, expected_code=200)

        # Entry must still exist — omitting choices must not delete entries
        self.assertTrue(SelectionListEntry.objects.filter(pk=self.entry.pk).exists())


class SelectionListStaffPermissionAPITests(InvenTreeAPITestCase):
    """Tests that non-staff users cannot create/edit/delete SelectionList catalog objects."""

    def setUp(self):
        """Create a SelectionList with one entry, owned by a staff user."""
        super().setUp()

        self.sel_list = SelectionList.objects.create(name='Test List')
        self.entry = SelectionListEntry.objects.create(
            list=self.sel_list, value='v1', label='Entry 1'
        )

        self.list_url = reverse('api-selectionlist-list')
        self.detail_url = reverse(
            'api-selectionlist-detail', kwargs={'pk': self.sel_list.pk}
        )
        self.entry_list_url = reverse(
            'api-selectionlistentry-list', kwargs={'pk': self.sel_list.pk}
        )
        self.entry_detail_url = reverse(
            'api-selectionlistentry-detail',
            kwargs={'pk': self.sel_list.pk, 'entrypk': self.entry.pk},
        )

    def test_non_staff_cannot_create_list(self):
        """A non-staff user cannot create a new SelectionList."""
        self.user.is_staff = False
        self.user.save()

        self.post(self.list_url, {'name': 'Non-staff List'}, expected_code=403)
        self.assertFalse(SelectionList.objects.filter(name='Non-staff List').exists())

    def test_non_staff_cannot_edit_list(self):
        """A non-staff user cannot update an existing SelectionList."""
        self.user.is_staff = False
        self.user.save()

        self.patch(self.detail_url, {'name': 'Renamed'}, expected_code=403)
        self.sel_list.refresh_from_db()
        self.assertEqual(self.sel_list.name, 'Test List')

    def test_non_staff_cannot_delete_list(self):
        """A non-staff user cannot delete a SelectionList."""
        self.user.is_staff = False
        self.user.save()

        self.delete(self.detail_url, expected_code=403)
        self.assertTrue(SelectionList.objects.filter(pk=self.sel_list.pk).exists())

    def test_non_staff_cannot_create_entry(self):
        """A non-staff user cannot create a new SelectionListEntry."""
        self.user.is_staff = False
        self.user.save()

        self.post(
            self.entry_list_url,
            {'list': self.sel_list.pk, 'value': 'v2', 'label': 'Entry 2'},
            expected_code=403,
        )
        self.assertFalse(SelectionListEntry.objects.filter(value='v2').exists())

    def test_non_staff_cannot_edit_entry(self):
        """A non-staff user cannot update an existing SelectionListEntry."""
        self.user.is_staff = False
        self.user.save()

        self.patch(self.entry_detail_url, {'label': 'Changed'}, expected_code=403)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.label, 'Entry 1')

    def test_non_staff_cannot_delete_entry(self):
        """A non-staff user cannot delete a SelectionListEntry."""
        self.user.is_staff = False
        self.user.save()

        self.delete(self.entry_detail_url, expected_code=403)
        self.assertTrue(SelectionListEntry.objects.filter(pk=self.entry.pk).exists())

    def test_staff_can_still_manage_lists_and_entries(self):
        """A staff user retains full create/edit/delete access."""
        self.user.is_staff = True
        self.user.save()

        response = self.post(self.list_url, {'name': 'Staff List'}, expected_code=201)
        pk = response.data['pk']

        self.patch(
            reverse('api-selectionlist-detail', kwargs={'pk': pk}),
            {'name': 'Staff List Renamed'},
            expected_code=200,
        )

        self.delete(
            reverse('api-selectionlist-detail', kwargs={'pk': pk}), expected_code=204
        )


class SelectionListFilterAPITests(InvenTreeAPITestCase):
    """Tests for search / filter / ordering options on the SelectionList list endpoint."""

    def setUp(self):
        """Create a handful of SelectionList objects to filter/search/order over."""
        super().setUp()

        self.list_url = reverse('api-selectionlist-list')

        self.list_a = SelectionList.objects.create(
            name='Colors', description='A list of colors', active=True, locked=False
        )
        self.list_b = SelectionList.objects.create(
            name='Shapes', description='A list of shapes', active=False, locked=False
        )
        self.list_c = SelectionList.objects.create(
            name='Sizes', description='Locked list of sizes', active=True, locked=True
        )

    def test_list_all(self):
        """With no filters applied, all SelectionList objects are returned."""
        response = self.get(self.list_url, expected_code=200)
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Colors', 'Shapes', 'Sizes'})

    def test_filter_active(self):
        """The 'active' filter restricts results to matching SelectionList objects."""
        response = self.get(self.list_url, {'active': True}, expected_code=200)
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Colors', 'Sizes'})

        response = self.get(self.list_url, {'active': False}, expected_code=200)
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Shapes'})

    def test_filter_locked(self):
        """The 'locked' filter restricts results to matching SelectionList objects."""
        response = self.get(self.list_url, {'locked': True}, expected_code=200)
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Sizes'})

        response = self.get(self.list_url, {'locked': False}, expected_code=200)
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Colors', 'Shapes'})

    def test_filter_active_and_locked(self):
        """Multiple filters can be combined."""
        response = self.get(
            self.list_url, {'active': True, 'locked': False}, expected_code=200
        )
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Colors'})

    def test_search_name(self):
        """Searching matches against the 'name' field."""
        response = self.get(self.list_url, {'search': 'Shape'}, expected_code=200)
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Shapes'})

    def test_search_description(self):
        """Searching matches against the 'description' field."""
        response = self.get(self.list_url, {'search': 'Locked list'}, expected_code=200)
        names = {item['name'] for item in response.data}
        self.assertEqual(names, {'Sizes'})

    def test_search_no_match(self):
        """A search term which matches nothing returns an empty result set."""
        response = self.get(self.list_url, {'search': 'nonexistent'}, expected_code=200)
        self.assertEqual(len(response.data), 0)

    def test_default_ordering(self):
        """By default, results are ordered by name (ascending)."""
        response = self.get(self.list_url, expected_code=200)
        names = [item['name'] for item in response.data]
        self.assertEqual(names, ['Colors', 'Shapes', 'Sizes'])

    def test_ordering_name_descending(self):
        """Results can be ordered by name in descending order."""
        response = self.get(self.list_url, {'ordering': '-name'}, expected_code=200)
        names = [item['name'] for item in response.data]
        self.assertEqual(names, ['Sizes', 'Shapes', 'Colors'])

    def test_ordering_active(self):
        """Results can be ordered by the 'active' field."""
        response = self.get(self.list_url, {'ordering': 'active'}, expected_code=200)
        active_values = [item['active'] for item in response.data]
        self.assertEqual(active_values, sorted(active_values))


class NotePermissionAPITests(InvenTreeAPITestCase):
    """Tests for Note API permission enforcement.

    Covers two requirements:
      1. Users cannot create/edit notes against a model they lack change permission for.
      2. Users cannot view notes against a model they lack view permission for.
    """

    # No roles by default — each test assigns only what it needs
    roles = []

    def setUp(self):
        """Create a Part and a pre-existing note for permission tests."""
        from django.contrib.contenttypes.models import ContentType

        from common.models import Note
        from part.models import Part

        super().setUp()

        self.part = Part.objects.create(
            name='Perm Test Part', description='Part for permission testing'
        )

        # Create a note directly via ORM (bypasses API permission checks)
        ct = ContentType.objects.get_for_model(Part)
        self.note = Note.objects.create(
            model_type=ct,
            model_id=self.part.pk,
            title='Pre-existing Note',
            content='<p>content</p>',
        )

    def _note_url(self, pk=None):
        if pk:
            return reverse('api-note-detail', kwargs={'pk': pk})
        return reverse('api-note-list')

    # -------------------------------------------------------------------------
    # Upload (create) permission checks
    # -------------------------------------------------------------------------

    def test_create_note_no_role_is_denied(self):
        """A user with no roles cannot create a note for a Part."""
        self.post(
            self._note_url(),
            data={
                'model_type': 'part',
                'model_id': self.part.pk,
                'title': 'Should Fail',
            },
            expected_code=403,
        )

    def test_create_note_view_only_role_is_denied(self):
        """A user with only part.view cannot create a note for a Part.

        'view' does not imply 'change' in the InvenTree ruleset hierarchy.
        """
        self.assignRole('part.view')
        self.post(
            self._note_url(),
            data={
                'model_type': 'part',
                'model_id': self.part.pk,
                'title': 'Should Fail',
            },
            expected_code=403,
        )

    def test_create_note_with_change_role_is_allowed(self):
        """A user with part.change can create a note for a Part."""
        self.assignRole('part.change')
        response = self.post(
            self._note_url(),
            data={
                'model_type': 'part',
                'model_id': self.part.pk,
                'title': 'Should Succeed',
            },
            expected_code=201,
        )
        self.assertEqual(response.data['title'], 'Should Succeed')

    def test_create_note_with_add_role_is_allowed(self):
        """A user with part.add can create a note (add implies change in InvenTree)."""
        self.assignRole('part.add')
        response = self.post(
            self._note_url(),
            data={
                'model_type': 'part',
                'model_id': self.part.pk,
                'title': 'Add Role Note',
            },
            expected_code=201,
        )
        self.assertEqual(response.data['title'], 'Add Role Note')

    # -------------------------------------------------------------------------
    # View (read) permission checks
    # -------------------------------------------------------------------------

    def test_list_notes_no_role_returns_empty(self):
        """A user with no roles cannot see notes attached to a Part."""
        response = self.get(
            self._note_url(),
            data={'model_type': 'part', 'model_id': self.part.pk},
            expected_code=200,
        )
        self.assertEqual(len(response.data), 0)

    def test_list_notes_with_view_role_returns_notes(self):
        """A user with part.view can see notes attached to a Part."""
        self.assignRole('part.view')
        response = self.get(
            self._note_url(),
            data={'model_type': 'part', 'model_id': self.part.pk},
            expected_code=200,
        )
        pks = [n['pk'] for n in response.data]
        self.assertIn(self.note.pk, pks)

    def test_detail_note_no_role_returns_404(self):
        """A user with no roles gets 404 when accessing a note detail for a Part."""
        self.get(self._note_url(self.note.pk), expected_code=404)

    def test_detail_note_with_view_role_returns_200(self):
        """A user with part.view can access a specific note for a Part."""
        self.assignRole('part.view')
        response = self.get(self._note_url(self.note.pk), expected_code=200)
        self.assertEqual(response.data['pk'], self.note.pk)

    def test_list_notes_unrelated_role_does_not_leak(self):
        """A user with a role that has no Part access cannot see Part notes.

        purchase_order.view covers company/order tables; 'part_part' is NOT
        in that ruleset, so Part notes must remain invisible to this user.
        Note: build.view would be wrong here because 'part_part' IS listed in
        the build ruleset (builds need to read parts).
        """
        self.assignRole('purchase_order.view')
        response = self.get(
            self._note_url(),
            data={'model_type': 'part', 'model_id': self.part.pk},
            expected_code=200,
        )
        self.assertEqual(len(response.data), 0)

    # -------------------------------------------------------------------------
    # Update (change) permission checks
    # -------------------------------------------------------------------------

    def test_update_note_no_role_returns_404(self):
        """A user with no roles cannot even see the note, so gets a 404 on update.

        Matches the existing GET/detail 404 case - the note is entirely absent
        from get_queryset() without 'view' permission.
        """
        from common.models import Note

        self.patch(
            self._note_url(self.note.pk),
            data={'content': '<p>Should Fail</p>'},
            expected_code=404,
        )
        self.assertEqual(Note.objects.get(pk=self.note.pk).content, '<p>content</p>')

    def test_update_note_view_only_role_is_denied(self):
        """A user with only part.view cannot update a note for a Part.

        Mirrors the create-permission check: 'view' does not imply 'change'.
        """
        self.assignRole('part.view')
        self.patch(
            self._note_url(self.note.pk),
            data={'content': '<p>Should Fail</p>'},
            expected_code=403,
        )

    def test_update_note_with_change_role_is_allowed(self):
        """A user with part.change can update a note for a Part."""
        self.assignRole('part.change')
        response = self.patch(
            self._note_url(self.note.pk),
            data={'content': '<p>Updated</p>'},
            expected_code=200,
        )
        self.assertEqual(response.data['content'], '<p>Updated</p>')

    # -------------------------------------------------------------------------
    # Delete permission checks
    # -------------------------------------------------------------------------

    def test_delete_note_no_role_returns_404(self):
        """A user with no roles cannot even see the note, so gets a 404 on delete.

        This is the 'no visibility at all' case, and is expected to behave the
        same way as the existing GET/detail 404 case.
        """
        from common.models import Note

        self.delete(self._note_url(self.note.pk), expected_code=404)
        self.assertTrue(Note.objects.filter(pk=self.note.pk).exists())

    def test_delete_note_view_only_role_is_denied(self):
        """A user with only 'view' permission must not be able to delete a note.

        Regression test for a permission gap: NoteDetail (RetrieveUpdateDestroyAPI)
        uses DRF's default destroy()/perform_destroy(), which calls
        instance.delete() directly - bypassing NoteSerializer.save() entirely.
        The 'change' permission check in NoteSerializer.save() therefore never
        runs for DELETE requests, so a 'view'-only user (visible via
        get_queryset(), but without 'change') is currently able to delete the
        note. This must be denied, exactly like create/update are.
        """
        from common.models import Note

        self.assignRole('part.view')
        self.delete(self._note_url(self.note.pk), expected_code=403)
        self.assertTrue(Note.objects.filter(pk=self.note.pk).exists())

    def test_delete_note_with_change_role_is_allowed(self):
        """A user with part.change can delete a note for a Part."""
        from common.models import Note

        self.assignRole('part.change')
        self.delete(self._note_url(self.note.pk), expected_code=204)
        self.assertFalse(Note.objects.filter(pk=self.note.pk).exists())


class NoteTemplateAPITests(InvenTreeAPITestCase):
    """API tests for 'template' Note instances (global notes, not linked to any model).

    Template create/update is restricted to staff users by NoteSerializer.save().
    That check does not run for DELETE requests (NoteDetail uses DRF's default
    destroy(), which calls instance.delete() directly), and templates are always
    included in get_queryset() regardless of role - so several cases below are
    regression tests for a permission gap rather than confirmations of existing
    correct behaviour.
    """

    # Test user is staff by default (InvenTree.unit_test.UserMixin); flip it
    # explicitly per-test so intent is unambiguous.

    def _note_url(self, pk=None):
        if pk:
            return reverse('api-note-detail', kwargs={'pk': pk})
        return reverse('api-note-list')

    def _create_template(self, title='Test Template'):
        return common.models.Note.objects.create(
            template=True, title=title, content='<p>template content</p>'
        )

    def test_staff_can_create_template(self):
        """A staff user can create a note template without a model_type/model_id."""
        self.user.is_staff = True
        self.user.save()

        response = self.post(
            self._note_url(),
            data={'template': True, 'title': 'My Template', 'content': '<p>hi</p>'},
            expected_code=201,
        )
        self.assertTrue(response.data['template'])
        self.assertIsNone(response.data['model_type'])

    def test_non_staff_cannot_create_template(self):
        """A non-staff user cannot create a note template."""
        self.user.is_staff = False
        self.user.save()

        self.post(
            self._note_url(),
            data={'template': True, 'title': 'My Template', 'content': '<p>hi</p>'},
            expected_code=403,
        )
        self.assertFalse(
            common.models.Note.objects.filter(title='My Template').exists()
        )

    def test_staff_can_edit_template(self):
        """A staff user can update an existing note template."""
        self.user.is_staff = True
        self.user.save()

        template = self._create_template()
        response = self.patch(
            self._note_url(template.pk),
            data={'content': '<p>updated</p>'},
            expected_code=200,
        )
        self.assertEqual(response.data['content'], '<p>updated</p>')

    def test_non_staff_cannot_edit_template(self):
        """A non-staff user cannot update an existing note template."""
        self.user.is_staff = False
        self.user.save()

        template = self._create_template()
        self.patch(
            self._note_url(template.pk),
            data={'content': '<p>updated</p>'},
            expected_code=403,
        )
        template.refresh_from_db()
        self.assertEqual(template.content, '<p>template content</p>')

    def test_staff_can_delete_template(self):
        """A staff user can delete a note template."""
        self.user.is_staff = True
        self.user.save()

        template = self._create_template()
        self.delete(self._note_url(template.pk), expected_code=204)
        self.assertFalse(common.models.Note.objects.filter(pk=template.pk).exists())

    def test_non_staff_cannot_delete_template(self):
        """A non-staff user cannot delete a note template.

        Regression test: see the NoteTemplateAPITests docstring - DELETE bypasses
        the staff-only check that NoteSerializer.save() enforces for create/update.
        """
        self.user.is_staff = False
        self.user.save()

        template = self._create_template()
        self.delete(self._note_url(template.pk), expected_code=403)
        self.assertTrue(common.models.Note.objects.filter(pk=template.pk).exists())

    def test_template_visible_to_any_authenticated_user(self):
        """Templates are visible to any authenticated user, regardless of role."""
        self.user.is_staff = False
        self.user.save()

        template = self._create_template()

        response = self.get(self._note_url(template.pk), expected_code=200)
        self.assertEqual(response.data['pk'], template.pk)

        list_response = self.get(
            self._note_url(), data={'template': True}, expected_code=200
        )
        pks = [n['pk'] for n in list_response.data]
        self.assertIn(template.pk, pks)

    def test_template_filter(self):
        """The 'template' filter correctly separates templates from regular notes."""
        from django.contrib.contenttypes.models import ContentType

        from part.models import Part

        part = Part.objects.create(name='Filter Test Part', description='x')
        ct = ContentType.objects.get_for_model(Part)

        common.models.Note.objects.create(
            model_type=ct, model_id=part.pk, title='Regular Note', content='<p>x</p>'
        )
        template = self._create_template(title='Filterable Template')

        templates_only = self.get(
            self._note_url(), data={'template': True}, expected_code=200
        )
        pks = [n['pk'] for n in templates_only.data]
        self.assertIn(template.pk, pks)
        self.assertTrue(all(n['template'] for n in templates_only.data))

        non_templates = self.get(
            self._note_url(), data={'template': False}, expected_code=200
        )
        pks = [n['pk'] for n in non_templates.data]
        self.assertNotIn(template.pk, pks)


class NotesImageAPITests(InvenTreeAPITestCase):
    """API tests for the NotesImage endpoint (image uploads for note content)."""

    def setUp(self):
        """Create a Note to attach images to."""
        from django.contrib.contenttypes.models import ContentType

        from part.models import Part

        super().setUp()

        # 'change' also grants 'view' (see RuleSet.save()), covering both the
        # upload permission check and the get_queryset() view-permission filter
        self.assignRole('part.change')

        self.part = Part.objects.create(name='Notes Image Test Part', description='x')
        ct = ContentType.objects.get_for_model(Part)
        self.note = common.models.Note.objects.create(
            model_type=ct, model_id=self.part.pk, title='N', content='<p>c</p>'
        )

    def _generate_image(self, name='test.png'):
        buf = io.BytesIO()
        Image.new('RGB', (16, 16), color='blue').save(buf, format='PNG')
        buf.seek(0)
        return SimpleUploadedFile(name, buf.read(), content_type='image/png')

    def test_upload_size_limit(self):
        """Notes images which exceed INVENTREE_UPLOAD_MAX_SIZE are rejected."""
        from common.settings import set_global_setting

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 1, change_user=None)

        # Random noise does not compress, so this image is > 1 MB
        buf = io.BytesIO()
        Image.frombytes('RGB', (700, 700), os.urandom(700 * 700 * 3)).save(
            buf, format='PNG'
        )
        large = SimpleUploadedFile('large.png', buf.getvalue(), 'image/png')
        self.assertGreater(large.size, 1024 * 1024)

        n = common.models.NotesImage.objects.count()

        response = self.post(
            reverse('api-notes-image-list'),
            data={'image': large, 'note': self.note.pk},
            format='multipart',
            expected_code=400,
        )
        self.assertIn('image', response.data)
        self.assertIn('exceeds maximum upload limit of 1 MB', str(response.data))
        self.assertEqual(common.models.NotesImage.objects.count(), n)

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 10, change_user=None)

    def test_upload_requires_note(self):
        """Uploading an image without a linked 'note' is rejected."""
        n = common.models.NotesImage.objects.count()

        response = self.post(
            reverse('api-notes-image-list'),
            data={'image': self._generate_image()},
            format='multipart',
            expected_code=400,
        )
        self.assertIn('note', response.data)
        self.assertEqual(common.models.NotesImage.objects.count(), n)

    def test_upload_image(self):
        """A valid image upload linked to a note succeeds and records the user."""
        response = self.post(
            reverse('api-notes-image-list'),
            data={'image': self._generate_image(), 'note': self.note.pk},
            format='multipart',
            expected_code=201,
        )

        image = common.models.NotesImage.objects.get(pk=response.data['pk'])
        self.assertEqual(image.note.pk, self.note.pk)
        self.assertEqual(image.user, self.user)

    def test_filter_by_note(self):
        """The 'note' filter returns only images linked to the specified note."""
        from django.contrib.contenttypes.models import ContentType

        from part.models import Part

        other_part = Part.objects.create(name='Other Notes Image Part', description='x')
        ct = ContentType.objects.get_for_model(Part)
        other_note = common.models.Note.objects.create(
            model_type=ct, model_id=other_part.pk, title='Other', content='<p>c</p>'
        )

        image_a = common.models.NotesImage.objects.create(note=self.note)
        image_a.image.save('a.png', ContentFile(self._image_bytes()))

        image_b = common.models.NotesImage.objects.create(note=other_note)
        image_b.image.save('b.png', ContentFile(self._image_bytes()))

        response = self.get(
            reverse('api-notes-image-list'),
            data={'note': self.note.pk},
            expected_code=200,
        )
        pks = [i['pk'] for i in response.data]
        self.assertIn(image_a.pk, pks)
        self.assertNotIn(image_b.pk, pks)

    def test_filter_by_model_type_and_model_id(self):
        """The 'model_type'/'model_id' filters resolve via the linked note."""
        image = common.models.NotesImage.objects.create(note=self.note)
        image.image.save('c.png', ContentFile(self._image_bytes()))

        response = self.get(
            reverse('api-notes-image-list'),
            data={'model_type': 'part', 'model_id': self.part.pk},
            expected_code=200,
        )
        pks = [i['pk'] for i in response.data]
        self.assertIn(image.pk, pks)

    def _image_bytes(self):
        buf = io.BytesIO()
        Image.new('RGB', (16, 16), color='red').save(buf, format='PNG')
        return buf.getvalue()


class ParameterPermissionAPITests(InvenTreeAPITestCase):
    """Tests for Parameter API permission enforcement."""

    # No roles by default - each test assigns only what it needs
    roles = []

    def setUp(self):
        """Create a Part, ParameterTemplate and pre-existing Parameter."""
        from part.models import Part

        super().setUp()

        self.part = Part.objects.create(
            name='Perm Test Part', description='Part for permission testing'
        )

        self.template = common.models.ParameterTemplate.objects.create(
            name='Perm Test Template', model_type=self.part.get_content_type()
        )

        # Create a parameter directly via ORM (bypasses API permission checks)
        self.parameter = common.models.Parameter.objects.create(
            model_type=self.part.get_content_type(),
            model_id=self.part.pk,
            template=self.template,
            data='1',
        )

    def _parameter_url(self, pk=None):
        if pk:
            return reverse('api-parameter-detail', kwargs={'pk': pk})
        return reverse('api-parameter-list')

    def test_list_parameters_no_role_returns_empty(self):
        """A user with no roles cannot see parameters attached to a Part."""
        response = self.get(
            self._parameter_url(),
            data={'model_type': 'part', 'model_id': self.part.pk},
            expected_code=200,
        )
        self.assertEqual(len(response.data), 0)

    def test_list_parameters_with_view_role_returns_parameters(self):
        """A user with part.view can see parameters attached to a Part."""
        self.assignRole('part.view')
        response = self.get(
            self._parameter_url(),
            data={'model_type': 'part', 'model_id': self.part.pk},
            expected_code=200,
        )
        pks = [p['pk'] for p in response.data]
        self.assertIn(self.parameter.pk, pks)

    def test_detail_parameter_no_role_returns_404(self):
        """A user with no roles gets 404 for a parameter attached to a Part."""
        self.get(self._parameter_url(self.parameter.pk), expected_code=404)

    def test_delete_parameter_view_only_role_is_denied(self):
        """A user with only 'view' permission must not be able to delete a parameter.

        Regression test: ParameterDetail (RetrieveUpdateDestroyAPI) used DRF's
        default destroy()/perform_destroy(), which calls instance.delete()
        directly - bypassing any permission check entirely. A 'view'-only user
        (visible via get_queryset(), but without 'delete') must not be able to
        delete the parameter.
        """
        self.assignRole('part.view')
        self.delete(self._parameter_url(self.parameter.pk), expected_code=403)
        self.assertTrue(
            common.models.Parameter.objects.filter(pk=self.parameter.pk).exists()
        )

    def test_delete_parameter_with_delete_role_is_allowed(self):
        """A user with part.delete can delete a parameter for a Part."""
        self.assignRole('part.delete')
        self.delete(self._parameter_url(self.parameter.pk), expected_code=204)
        self.assertFalse(
            common.models.Parameter.objects.filter(pk=self.parameter.pk).exists()
        )

    def test_bulk_delete_parameter_view_only_role_is_denied(self):
        """A user with only 'view' permission must not be able to bulk-delete parameters.

        Regression test: ParameterList (BulkDeleteMixin) had no validate_delete()
        override, so the bulk-delete endpoint bypassed permission checks entirely.
        """
        self.assignRole('part.view')
        self.delete(
            self._parameter_url(),
            data={'items': [self.parameter.pk]},
            expected_code=400,
        )
        self.assertTrue(
            common.models.Parameter.objects.filter(pk=self.parameter.pk).exists()
        )

    def test_bulk_delete_parameter_with_delete_role_is_allowed(self):
        """A user with part.delete can bulk-delete parameters for a Part."""
        self.assignRole('part.delete')
        self.delete(
            self._parameter_url(),
            data={'items': [self.parameter.pk]},
            expected_code=200,
        )
        self.assertFalse(
            common.models.Parameter.objects.filter(pk=self.parameter.pk).exists()
        )


class NotesImagePermissionAPITests(InvenTreeAPITestCase):
    """Tests for NotesImage API permission enforcement.

    Regression coverage for a permission gap: NotesImageList had no queryset
    scoping and no permission check in perform_create(), so a user with no
    (or insufficient) permission against the model a note was attached to
    could still see, and attach images to, that note.
    """

    # No roles by default - each test assigns only what it needs
    roles = []

    def setUp(self):
        """Create a Part and a pre-existing Note to attach images to."""
        from django.contrib.contenttypes.models import ContentType

        from part.models import Part

        super().setUp()

        self.part = Part.objects.create(
            name='Perm Test Part', description='Part for permission testing'
        )
        ct = ContentType.objects.get_for_model(Part)
        self.note = common.models.Note.objects.create(
            model_type=ct, model_id=self.part.pk, title='N', content='<p>c</p>'
        )
        self.image = common.models.NotesImage.objects.create(note=self.note)
        self.image.image.save('a.png', ContentFile(self._image_bytes()))

    def _image_bytes(self):
        buf = io.BytesIO()
        Image.new('RGB', (16, 16), color='blue').save(buf, format='PNG')
        return buf.getvalue()

    def _generate_upload(self, name='test.png'):
        buf = io.BytesIO()
        Image.new('RGB', (16, 16), color='blue').save(buf, format='PNG')
        buf.seek(0)
        return SimpleUploadedFile(name, buf.read(), content_type='image/png')

    def test_list_images_no_role_returns_empty(self):
        """A user with no roles cannot see images attached to the note."""
        response = self.get(reverse('api-notes-image-list'), expected_code=200)
        pks = [i['pk'] for i in response.data]
        self.assertNotIn(self.image.pk, pks)

    def test_list_images_with_view_role_returns_images(self):
        """A user with part.view can see images attached to the note."""
        self.assignRole('part.view')
        response = self.get(reverse('api-notes-image-list'), expected_code=200)
        pks = [i['pk'] for i in response.data]
        self.assertIn(self.image.pk, pks)

    def test_upload_no_role_is_denied(self):
        """A user with no roles cannot attach an image to the note."""
        self.post(
            reverse('api-notes-image-list'),
            data={'image': self._generate_upload(), 'note': self.note.pk},
            format='multipart',
            expected_code=403,
        )

    def test_upload_view_only_role_is_denied(self):
        """A user with only part.view cannot attach an image to the note.

        'view' does not imply 'change' in the InvenTree ruleset hierarchy.
        """
        self.assignRole('part.view')
        self.post(
            reverse('api-notes-image-list'),
            data={'image': self._generate_upload(), 'note': self.note.pk},
            format='multipart',
            expected_code=403,
        )

    def test_upload_with_change_role_is_allowed(self):
        """A user with part.change can attach an image to the note."""
        self.assignRole('part.change')
        self.post(
            reverse('api-notes-image-list'),
            data={'image': self._generate_upload(), 'note': self.note.pk},
            format='multipart',
            expected_code=201,
        )


class GenericMetadataAuthorizationTests(InvenTreeAPITestCase):
    """Tests for the generic '/api/metadata/<model>/pk/<pk>/' endpoint.

    Regression coverage for a permission gap: several models (Attachment,
    Parameter, Note, ProjectCode) have no RuleSet permissions of their own
    (see users.ruleset.get_ruleset_ignore()) - access to them is meant to be
    scoped by a different rule instead (typically the RuleSet permission of
    another model they're linked to). ContentTypePermission previously
    treated that ignore-listing as blanket permission-exemption for *any*
    request against the object's own (ignore-listed) model, regardless of
    what its dedicated endpoint enforces - so this generic, catch-all
    metadata endpoint could read/write metadata on any Attachment/Parameter/
    Note/ProjectCode, bypassing whatever permission its own endpoint required.
    """

    roles = []

    def setUp(self):
        """Create a Part plus one linked Attachment, Parameter and Note."""
        from part.models import Part

        super().setUp()

        self.part = Part.objects.create(name='Metadata Perm Test Part', description='x')

        self.attachment = common.models.Attachment.objects.create(
            model_type='part', model_id=self.part.pk, link='https://example.com'
        )

        template = common.models.ParameterTemplate.objects.create(
            name='Metadata Perm Test Template', model_type=self.part.get_content_type()
        )
        self.parameter = common.models.Parameter.objects.create(
            model_type=self.part.get_content_type(),
            model_id=self.part.pk,
            template=template,
            data='1',
        )

        self.note = common.models.Note.objects.create(
            model_type=self.part.get_content_type(),
            model_id=self.part.pk,
            title='N',
            content='<p>c</p>',
        )

        self.project_code = common.models.ProjectCode.objects.create(code='PERM-001')

    def _metadata_url(self, model, pk):
        return reverse('api-generic-metadata', kwargs={'model': model, 'pk': pk})

    def test_attachment_metadata_requires_linked_permission(self):
        """Attachment metadata is scoped by 'view'/'change' on the linked Part."""
        url = self._metadata_url('attachment', self.attachment.pk)

        self.get(url, expected_code=403)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.view')
        self.get(url, expected_code=200)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.change')
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

    def test_parameter_metadata_requires_linked_permission(self):
        """Parameter metadata is scoped by 'view'/'change' on the linked Part."""
        url = self._metadata_url('parameter', self.parameter.pk)

        self.get(url, expected_code=403)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.view')
        self.get(url, expected_code=200)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.change')
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

    def test_note_metadata_requires_linked_permission(self):
        """Note metadata is scoped by 'view'/'change' on the linked Part."""
        url = self._metadata_url('note', self.note.pk)

        self.get(url, expected_code=403)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.view')
        self.get(url, expected_code=200)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.change')
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

    def test_part_metadata_requires_view_to_read_and_change_to_write(self):
        """Part metadata is scoped by 'view'/'change' on Part itself.

        Part has RuleSet permissions of its own and no check_permission(), so
        reads must require 'view' only, like the Part detail endpoint.
        """
        url = self._metadata_url('part', self.part.pk)

        self.get(url, expected_code=403)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.view')
        self.get(url, expected_code=200)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)
        self.put(url, {'metadata': {'x': 1}}, expected_code=403)

        self.assignRole('part.change')
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

    def test_invalid_metadata(self):
        """Missing or invalid metadata must return a 400 error, and not change existing data."""
        self.assignRole('part.change')
        url = self._metadata_url('part', self.part.pk)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

        for data in [{}, {'x': 2}, *({'metadata': v} for v in (None, 'a', 1, ['a']))]:
            for method in [self.patch, self.put]:
                with self.subTest(data=data, method=method.__name__):
                    response = method(url, data, expected_code=400)
                    self.assertIn('metadata', response.data)

        self.part.refresh_from_db()
        self.assertEqual(self.part.metadata, {'x': 1})

    def test_project_code_metadata_requires_staff_for_write(self):
        """ProjectCode metadata mirrors the staff-only write restriction of its own endpoint."""
        url = self._metadata_url('projectcode', self.project_code.pk)

        # Reading metadata does not require staff (matches IsStaffOrReadOnlyScope)
        self.user.is_staff = False
        self.user.save()
        self.get(url, expected_code=200)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

        self.user.is_staff = True
        self.user.save()
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

    def _check_staff_only_write(self, model, pk, detail_url):
        """Metadata for a staff-write model is readable by all, writable only by staff."""
        url = self._metadata_url(model, pk)

        self.user.is_staff = False
        self.user.save()

        # The dedicated endpoint refuses writes from a non-staff user...
        self.patch(detail_url, {'description': 'x'}, expected_code=403)

        # ...and so must the generic metadata endpoint
        self.get(url, expected_code=200)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)
        self.put(url, {'metadata': {'x': 1}}, expected_code=403)

        self.user.is_staff = True
        self.user.save()
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

    def test_parameter_template_metadata_requires_staff_for_write(self):
        """ParameterTemplate metadata mirrors the staff-only write restriction of its own endpoint."""
        template = self.parameter.template
        self._check_staff_only_write(
            'parametertemplate',
            template.pk,
            reverse('api-parameter-template-detail', kwargs={'pk': template.pk}),
        )

    def test_selection_list_metadata_requires_staff_for_write(self):
        """SelectionList metadata mirrors the staff-only write restriction of its own endpoint."""
        selection_list = SelectionList.objects.create(name='Metadata Perm Test List')
        self._check_staff_only_write(
            'selectionlist',
            selection_list.pk,
            reverse('api-selectionlist-detail', kwargs={'pk': selection_list.pk}),
        )

    def test_tip_result_metadata_owner_only(self):
        """TipResult metadata is only accessible to the owning user (mirrors TipResultDetail)."""
        from django.contrib.auth import get_user_model

        from users.models import TipResult

        other_user = get_user_model().objects.create_user(
            username='tip-other', password='tip-other-pw'
        )

        own_tip = TipResult.objects.create(user=self.user, tip_id='own-tip')
        other_tip = TipResult.objects.create(user=other_user, tip_id='other-tip')

        own_url = self._metadata_url('tipresult', own_tip.pk)
        other_url = self._metadata_url('tipresult', other_tip.pk)

        self.get(own_url, expected_code=200)
        self.patch(own_url, {'metadata': {'x': 1}}, expected_code=200)

        # Staff status does not grant access to another user's tip results
        self.assertTrue(self.user.is_staff)
        self.get(other_url, expected_code=403)
        self.patch(other_url, {'metadata': {'x': 1}}, expected_code=403)

        other_tip.refresh_from_db()
        self.assertNotIn('x', other_tip.metadata or {})

    def test_unsupported_model(self):
        """Models which do not support metadata are rejected with a 400 error."""
        from users.models import Owner

        owner = Owner.objects.first() or Owner.create(self.user)
        self.assertIsNotNone(owner)

        # Unsupported model, against each of the available URL patterns
        for url in [
            self._metadata_url('owner', owner.pk),
            self._metadata_url('owner', 999999),
            reverse(
                'api-generic-metadata',
                kwargs={
                    'model': 'owner',
                    'lookup_field': 'pk',
                    'lookup_value': owner.pk,
                },
            ),
        ]:
            response = self.get(url, expected_code=400)
            self.assertIn('does not support metadata', str(response.data))

            for method in (self.patch, self.put):
                response = method(url, {'metadata': {'x': 1}}, expected_code=400)
                self.assertIn('does not support metadata', str(response.data))

        # Unknown model
        response = self.get(self._metadata_url('notamodel', 1), expected_code=400)
        self.assertIn('invalid model', str(response.data))

        # Authentication is checked before the model is inspected
        self.client.logout()
        self.get(self._metadata_url('owner', owner.pk), expected_code=401)

    def test_unsupported_lookup_field(self):
        """A lookup field which does not exist on the model is rejected with a 400 error."""
        url = reverse(
            'api-generic-metadata',
            kwargs={'model': 'part', 'lookup_field': 'key', 'lookup_value': 'x'},
        )
        response = self.get(url, expected_code=400)
        self.assertIn('Invalid lookup field', str(response.data))

    def test_ignore_listed_metadata_models_define_check_permission(self):
        """Every ignore-listed model with metadata must define check_permission().

        Otherwise the generic metadata endpoint falls back to the (read-only for
        non-staff) default in ContentTypePermission, which may not match the
        restriction enforced by the model's own API endpoint.
        """
        from django.apps import apps

        from users.ruleset import get_ruleset_ignore

        ignored = set(get_ruleset_ignore())
        missing = []

        for model in apps.get_models():
            table = f'{model._meta.app_label}_{model._meta.model_name}'
            if table not in ignored:
                continue
            if not any(f.name == 'metadata' for f in model._meta.get_fields()):
                continue
            if not hasattr(model, 'check_permission'):
                missing.append(table)

        self.assertEqual(missing, [])

    def test_ignore_listed_fallback_denies_non_staff_write(self):
        """ContentTypePermission fails safe for ignore-listed models without check_permission()."""
        from rest_framework.test import APIRequestFactory

        from InvenTree.permissions import ContentTypePermission

        # CustomUnit is ignore-listed and does not define check_permission()
        unit = common.models.CustomUnit.objects.create(
            name='metadata_perm_unit', definition='1 m'
        )
        self.assertFalse(hasattr(unit, 'check_permission'))

        factory = APIRequestFactory()
        perm = ContentTypePermission()

        self.user.is_staff = False
        self.user.save()

        for method, expected in [('get', True), ('patch', False), ('put', False)]:
            request = getattr(factory, method)('/')
            request.user = self.user
            self.assertEqual(perm.has_object_permission(request, None, unit), expected)

        self.user.is_staff = True
        self.user.save()

        request = factory.patch('/')
        request.user = self.user
        self.assertTrue(perm.has_object_permission(request, None, unit))


class AdminMessageAPITests(InvenTreeAPITestCase):
    """Tests for the staff-only /api/system/messages/ endpoint."""

    roles = []

    CORE_KEYS = {
        'debug',
        'worker',
        'restart',
        'email',
        'migrations',
        'cors',
        'allowed_hosts',
        'basic_auth',
        'plugin_integration',
    }

    @property
    def url(self):
        """Return the endpoint URL."""
        return reverse('api-system-messages')

    def _messages(self) -> dict:
        """Fetch messages, keyed by message key."""
        response = self.get(self.url, expected_code=200)
        return {msg['key']: msg for msg in response.data['messages']}

    def test_permissions(self):
        """Only staff users may access the endpoint."""
        self.get(self.url, expected_code=200)

        self.user.is_staff = False
        self.user.save()
        self.get(self.url, expected_code=403)

        self.logout()
        self.get(self.url, expected_code=401)

    def test_read_only(self):
        """The endpoint does not accept write methods."""
        self.post(self.url, {}, expected_code=405)
        self.put(self.url, {}, expected_code=405)
        self.patch(self.url, {}, expected_code=405)
        self.delete(self.url, expected_code=405)

    def test_core_messages(self):
        """All core system checks are reported, with valid structure."""
        response = self.get(self.url, expected_code=200)
        self.assertEqual(set(response.data.keys()), {'messages'})
        self.assertIsInstance(response.data['messages'], list)

        messages = self._messages()

        self.assertTrue(self.CORE_KEYS.issubset(messages.keys()))

        for msg in messages.values():
            self.assertIn(msg['classifier'], ['error', 'warning', 'info', 'success'])
            self.assertTrue(msg['title'])
            self.assertTrue(msg['message'])
            self.assertIsNone(msg['plugin'])

        self.assertEqual(messages['basic_auth']['code'], 'INVE-W18')
        self.assertEqual(messages['allowed_hosts']['code'], 'INVE-W23')

    def test_ordering(self):
        """Messages are returned most-severe first."""
        rank = {'error': 0, 'warning': 1, 'info': 2, 'success': 3}
        response = self.get(self.url, expected_code=200)
        ranks = [rank[msg['classifier']] for msg in response.data['messages']]
        self.assertEqual(ranks, sorted(ranks))

    def test_conditions(self):
        """Message classifiers reflect the underlying system state."""
        with override_settings(CORS_ALLOW_ALL_ORIGINS=True, BASIC_AUTH_ENABLED=True):
            messages = self._messages()
            self.assertEqual(messages['cors']['classifier'], 'warning')
            self.assertEqual(messages['basic_auth']['classifier'], 'warning')

        with override_settings(CORS_ALLOW_ALL_ORIGINS=False, BASIC_AUTH_ENABLED=False):
            messages = self._messages()
            self.assertEqual(messages['cors']['classifier'], 'success')
            self.assertEqual(messages['basic_auth']['classifier'], 'success')

        with override_settings(ALLOWED_HOSTS=['testserver', '*']):
            self.assertEqual(self._messages()['allowed_hosts']['classifier'], 'warning')

        with override_settings(ALLOWED_HOSTS=['testserver', 'inventree.example.com']):
            self.assertEqual(self._messages()['allowed_hosts']['classifier'], 'success')

        set_global_setting('_PENDING_MIGRATIONS', 3, None)
        set_global_setting('SERVER_RESTART_REQUIRED', True, None)
        messages = self._messages()
        self.assertEqual(messages['migrations']['classifier'], 'warning')
        self.assertEqual(messages['restart']['classifier'], 'warning')

        set_global_setting('_PENDING_MIGRATIONS', 0, None)
        set_global_setting('SERVER_RESTART_REQUIRED', False, None)
        messages = self._messages()
        self.assertEqual(messages['migrations']['classifier'], 'success')
        self.assertEqual(messages['restart']['classifier'], 'success')

    def test_plugin_integration(self):
        """Active plugins which rely on a disabled plugin integration are reported."""
        from plugin import registry

        self.ensurePluginsLoaded()

        def message() -> dict:
            return self._messages()['plugin_integration']

        # The 'sample' plugin makes use of the (gated) URL integration
        registry.set_plugin_state('sample', True)

        for key in ['ENABLE_PLUGINS_APP', 'ENABLE_PLUGINS_URL']:
            set_global_setting(key, True, None)

        self.assertNotIn('SampleIntegrationPlugin', message()['message'])

        # Disable the URL integration: the plugin is reported
        set_global_setting('ENABLE_PLUGINS_URL', False, None)

        msg = message()
        self.assertEqual(msg['classifier'], 'warning')
        self.assertEqual(msg['code'], 'INVE-W22')
        self.assertIn('SampleIntegrationPlugin', msg['message'])

        # The setting which needs to be enabled is named
        self.assertIn(
            'SampleIntegrationPlugin (Enable URL integration)', msg['message']
        )

        # A setting override (environment / config file) takes priority over the stored value
        with override_settings(GLOBAL_SETTINGS_OVERRIDES={'ENABLE_PLUGINS_URL': True}):
            self.assertNotIn('SampleIntegrationPlugin', message()['message'])

        set_global_setting('ENABLE_PLUGINS_URL', True, None)

        with override_settings(GLOBAL_SETTINGS_OVERRIDES={'ENABLE_PLUGINS_URL': False}):
            self.assertIn('SampleIntegrationPlugin', message()['message'])

        # An inactive plugin is not reported
        set_global_setting('ENABLE_PLUGINS_URL', False, None)
        registry.set_plugin_state('sample', False)

        self.assertNotIn('SampleIntegrationPlugin', message()['message'])

        # A plugin with a (lazily) translated name is reported correctly
        registry.set_plugin_state('autocreatebuilds', True)
        set_global_setting('ENABLE_PLUGINS_EVENTS', False, None)

        self.assertIn(
            'Auto Create Builds (Enable event integration)', message()['message']
        )

        registry.set_plugin_state('autocreatebuilds', False)

    def test_plugin_integration_edge_cases(self):
        """Edge cases of the plugin integration check."""
        from unittest import mock

        from InvenTree.helpers import plugins_disabled_mixins
        from plugin import PluginMixinEnum, registry
        from plugin._internal.base import MixinBase

        self.ensurePluginsLoaded()
        registry.set_plugin_state('sample', True)
        set_global_setting('ENABLE_PLUGINS_URL', False, None)

        self.assertGreater(len(plugins_disabled_mixins()), 0)

        # Nothing is reported if plugins are disabled entirely
        with override_settings(PLUGINS_ENABLED=False):
            self.assertEqual(plugins_disabled_mixins(), [])

        # A plugin which fails to report its mixin state is skipped
        def broken_mixin_enabled(key):
            if key == PluginMixinEnum.BASE:
                return True
            raise ValueError('broken plugin')

        with mock.patch.object(
            MixinBase, 'mixin_enabled', side_effect=broken_mixin_enabled
        ):
            self.assertEqual(plugins_disabled_mixins(), [])

        # Nothing is reported if all of the integrations are enabled
        for key in [
            'ENABLE_PLUGINS_APP',
            'ENABLE_PLUGINS_EVENTS',
            'ENABLE_PLUGINS_MAILS',
            'ENABLE_PLUGINS_SCHEDULE',
            'ENABLE_PLUGINS_URL',
            'ENABLE_PLUGINS_INTERFACE',
        ]:
            set_global_setting(key, True, None)

        self.assertEqual(plugins_disabled_mixins(), [])

        registry.set_plugin_state('sample', False)

        # A failed check is not reported as successful, and other messages are still provided
        with mock.patch(
            'InvenTree.helpers.plugins_disabled_mixins',
            side_effect=RuntimeError('check failed'),
        ):
            messages = self._messages()

        msg = messages['plugin_integration']
        self.assertEqual(msg['classifier'], 'warning')
        self.assertEqual(msg['code'], 'INVE-W22')
        self.assertEqual(msg['message'], 'Unable to check plugin integrations')
        self.assertTrue(self.CORE_KEYS.issubset(messages.keys()))

    def test_plugin_messages(self):
        """Plugin-provided messages are merged in and sorted by severity."""
        from unittest import mock

        from common.admin_messages import AdminMessage, AdminMessageClassifier

        plugin_msg = AdminMessage(
            key='sample.error',
            title='Plugin Error',
            message='Something is wrong',
            classifier=AdminMessageClassifier.ERROR,
            plugin='sample',
        )

        with mock.patch(
            'common.admin_messages.get_plugin_admin_messages', return_value=[plugin_msg]
        ):
            response = self.get(self.url, expected_code=200)

        first = response.data['messages'][0]
        self.assertEqual(first['key'], 'sample.error')
        self.assertEqual(first['classifier'], 'error')
        self.assertEqual(first['plugin'], 'sample')


class ImmutableOwnerAPITests(InvenTreeAPITestCase):
    """The owner (model_type / model_id) of an attachment, note or parameter cannot be changed via the API.

    Previously, a user with 'view' permission on the owner model (e.g. a SalesOrder),
    and 'change' permission on another model (e.g. a Part), could edit and relocate
    an object owned by the view-only model, as only the destination model was checked.
    """

    def setUp(self):
        """Create a view-only SalesOrder owner, and a changeable Part destination."""
        from company.models import Company
        from order.models import SalesOrder
        from part.models import Part

        super().setUp()

        customer = Company.objects.create(name='Customer', is_customer=True)
        self.order = SalesOrder.objects.create(customer=customer, reference='SO-9999')
        self.part = Part.objects.create(name='Dest Part', description='Destination')

        self.template = common.models.ParameterTemplate.objects.create(
            name='Owner Test Template', description='desc'
        )

        self.note = common.models.Note.objects.create(
            model_type=self.order.get_content_type(),
            model_id=self.order.pk,
            title='Original note',
        )

        self.parameter = common.models.Parameter.objects.create(
            template=self.template,
            model_type=self.order.get_content_type(),
            model_id=self.order.pk,
            data='original',
        )

        self.attachment = common.models.Attachment.objects.create(
            model_type='salesorder',
            model_id=self.order.pk,
            link='https://example.com',
            comment='Original attachment',
        )

        # View-only on sales orders, change on parts
        self.assignRole('sales_order.view')
        self.assignRole('part.view')
        self.assignRole('part.change')

    def _move(self, url_name, pk, **extra):
        """Attempt to relocate an object to the Part."""
        return self.patch(
            reverse(url_name, kwargs={'pk': pk}),
            {'model_type': 'part.part', 'model_id': self.part.pk, **extra},
            expected_code=None,
        )

    def test_note_cannot_be_moved(self):
        """A view-only user cannot edit or move a note off its owner."""
        url = reverse('api-note-detail', kwargs={'pk': self.note.pk})

        self.patch(url, {'title': 'control'}, expected_code=403)

        response = self._move('api-note-detail', self.note.pk, title='PWNED')
        self.assertEqual(response.status_code, 403)

        self.note.refresh_from_db()
        self.assertEqual(self.note.model_type, self.order.get_content_type())
        self.assertEqual(self.note.model_id, self.order.pk)
        self.assertEqual(self.note.title, 'Original note')

    def test_note_cannot_become_template(self):
        """A staff user cannot detach a note from its owner by converting it to a template."""
        self.user.is_staff = True
        self.user.save()

        url = reverse('api-note-detail', kwargs={'pk': self.note.pk})
        self.patch(url, {'template': True, 'title': 'PWNED'}, expected_code=403)

        self.note.refresh_from_db()
        self.assertFalse(self.note.template)
        self.assertEqual(self.note.title, 'Original note')

    def test_parameter_cannot_be_moved(self):
        """A view-only user cannot edit or move a parameter off its owner."""
        url = reverse('api-parameter-detail', kwargs={'pk': self.parameter.pk})

        self.patch(url, {'data': 'control'}, expected_code=403)

        response = self._move('api-parameter-detail', self.parameter.pk, data='PWNED')
        self.assertEqual(response.status_code, 403)

        self.parameter.refresh_from_db()
        self.assertEqual(self.parameter.model_type, self.order.get_content_type())
        self.assertEqual(self.parameter.model_id, self.order.pk)
        self.assertEqual(self.parameter.data, 'original')

    def test_attachment_cannot_be_moved(self):
        """A view-only user cannot edit or move an attachment off its owner."""
        response = self._move(
            'api-attachment-detail', self.attachment.pk, comment='PWNED'
        )
        self.assertEqual(response.status_code, 403)

        self.attachment.refresh_from_db()
        self.assertEqual(self.attachment.model_type, 'salesorder')
        self.assertEqual(self.attachment.comment, 'Original attachment')

    def test_owner_ignored_with_change_permission(self):
        """With change permission on the owner, edits apply but the owner is unchanged."""
        self.assignRole('sales_order.change')

        self._move('api-note-detail', self.note.pk, title='Edited')
        self._move('api-parameter-detail', self.parameter.pk, data='edited')
        self._move('api-attachment-detail', self.attachment.pk, comment='Edited')

        self.note.refresh_from_db()
        self.parameter.refresh_from_db()
        self.attachment.refresh_from_db()

        self.assertEqual(self.note.title, 'Edited')
        self.assertEqual(self.parameter.data, 'edited')
        self.assertEqual(self.attachment.comment, 'Edited')

        sales_order_type = self.order.get_content_type()

        for obj in [self.note, self.parameter]:
            self.assertEqual(obj.model_type, sales_order_type)
            self.assertEqual(obj.model_id, self.order.pk)

        self.assertEqual(self.attachment.model_type, 'salesorder')
        self.assertEqual(self.attachment.model_id, self.order.pk)
