"""Unit tests for the 'users' app."""

import datetime
import os
from unittest import mock

from django.apps import apps
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from common.settings import set_global_setting
from InvenTree.helpers_mfa import get_codes
from InvenTree.unit_test import AdminTestCase, InvenTreeAPITestCase, InvenTreeTestCase
from users.models import ApiToken, Owner, TipResult
from users.oauth2_scopes import _roles
from users.ruleset import (
    RULESET_CHOICES,
    RULESET_NAMES,
    get_ruleset_ignore,
    get_ruleset_models,
)
from web.tips import KNOWN_IDS

G_RULESETS = get_ruleset_models()
G_RULESETS_IG = get_ruleset_ignore()
G_SCOPES = _roles.keys()


class RuleSetModelTest(TestCase):
    """Some simplistic tests to ensure the RuleSet model is setup correctly."""

    def test_ruleset_models(self):
        """Test that the role rulesets work as intended."""
        keys = G_RULESETS.keys()

        # Check if there are any rulesets which do not have models defined

        missing = [name for name in RULESET_NAMES if name not in keys]

        if len(missing) > 0:  # pragma: no cover
            print('INVE-E5: The following rulesets do not have models assigned:')
            for m in missing:
                print('-', m)

        # Check if models have been defined for a ruleset which is incorrect
        extra = [name for name in keys if name not in RULESET_NAMES]

        if len(extra) > 0:  # pragma: no cover
            print(
                'INVE-E5: The following rulesets have been improperly added to get_ruleset_models():'
            )
            for e in extra:
                print('-', e)

        # Check that each ruleset has models assigned
        empty = [key for key in keys if len(G_RULESETS[key]) == 0]

        if len(empty) > 0:  # pragma: no cover
            print(
                'INVE-E5: The following rulesets have empty entries in get_ruleset_models():'
            )
            for e in empty:
                print('-', e)

        self.assertEqual(len(missing), 0, 'See INVE-E5 in the docs')
        self.assertEqual(len(extra), 0, 'See INVE-E5 in the docs')
        self.assertEqual(len(empty), 0, 'See INVE-E5 in the docs')

    def test_model_names(self):
        """Test that each model defined in the rulesets is valid, based on the database schema!"""
        available_models = apps.get_models()

        available_tables = set()

        # Extract each available database model and construct a formatted string
        for model in available_models:
            label = model.objects.model._meta.label
            label = label.replace('.', '_').lower()
            available_tables.add(label)

        assigned_models = set()

        # Now check that each defined model is a valid table name
        for key in G_RULESETS:
            models = G_RULESETS[key]

            for m in models:
                assigned_models.add(m)

        missing_models = set()

        for model in available_tables:
            if (
                model not in assigned_models and model not in G_RULESETS_IG
            ):  # pragma: no cover
                missing_models.add(model)

        if len(missing_models) > 0:  # pragma: no cover
            print(
                'INVE-E5: The following database models are not covered by the defined RuleSet permissions:'
            )
            for m in missing_models:
                print('-', m)

        extra_models = set()

        defined_models = set()

        for model in assigned_models:
            defined_models.add(model)

        for model in G_RULESETS_IG:
            defined_models.add(model)

        for model in defined_models:  # pragma: no cover
            if model not in available_tables:
                extra_models.add(model)

        if len(extra_models) > 0:  # pragma: no cover
            print(
                'INVE-E5: The following RuleSet permissions do not match a database model:'
            )
            for m in extra_models:
                print('-', m)

        self.assertEqual(len(missing_models), 0, 'See INVE-E5 in the docs')
        self.assertEqual(len(extra_models), 0, 'See INVE-E5 in the docs')

    def test_scope_names(self):
        """Ensure that the rulesets map to scopes and vice versa."""
        # Check that each scope has a corresponding ruleset
        missing = [scope for scope in G_SCOPES if scope not in G_RULESETS]

        if len(missing) > 0:  # pragma: no cover
            print('INVE-E6: The following scopes do not have corresponding rulesets:')
            for m in missing:
                print('-', m)

        # Check that each ruleset has a corresponding scope
        extra = [scope for scope in G_RULESETS if scope not in G_SCOPES]

        if len(extra) > 0:  # pragma: no cover
            print('INVE-E6: The following rulesets do not have corresponding scopes:')
            for m in extra:
                print('-', m)

        self.assertEqual(len(missing), 0, 'See INVE-E6 in the docs')
        self.assertEqual(len(extra), 0, 'See INVE-E6 in the docs')

    def test_permission_assign(self):
        """Test that the permission assigning works!"""
        # Create a new group
        group = Group.objects.create(name='Test group')

        rulesets = group.rule_sets.all()

        # Rulesets should have been created automatically for this group
        self.assertEqual(rulesets.count(), len(RULESET_CHOICES))

        # Check that all permissions have been assigned permissions?
        permission_set = set()

        for models in G_RULESETS.values():
            for model in models:
                permission_set.add(model)

        # By default no permissions should be assigned
        self.assertEqual(group.permissions.count(), 0)

        # Add some more rules
        for rule in rulesets:
            rule.can_view = True
            rule.can_add = True
            rule.can_change = True

            rule.save()

        # update_fields is required to trigger permissions update
        group.save(update_fields=['name'])

        # There should now be three permissions for each rule set
        self.assertEqual(group.permissions.count(), 3 * len(permission_set))

        # Now remove *all* permissions
        for rule in rulesets:
            rule.can_view = False
            rule.can_add = False
            rule.can_change = False
            rule.can_delete = False

            rule.save()

        # update_fields is required to trigger permissions update
        group.save(update_fields=['name'])

        # There should now not be any permissions assigned to this group
        self.assertEqual(group.permissions.count(), 0)

    def test_permission_inherit_stable(self):
        """Inherited child permissions must survive repeated group updates.

        The 'part' role grants permissions against 'part_bomitem' via RULESET_CHANGE_INHERIT,
        even though 'part_bomitem' is not covered by the 'part' role directly.
        These inherited permissions must not be dropped (or toggled) on subsequent updates.
        """
        group = Group.objects.create(name='Inherit group')

        part_rule = group.rule_sets.get(name='part')
        part_rule.can_add = True
        part_rule.can_delete = True
        part_rule.save()

        expected = {
            f'part.{action}_bomitem' for action in ['view', 'add', 'change', 'delete']
        }

        for _ in range(4):
            group.save()

            permissions = {
                f'{p.content_type.app_label}.{p.codename}'
                for p in group.permissions.all().prefetch_related('content_type')
            }

            self.assertTrue(expected.issubset(permissions))

        # Removing the parent permissions also removes the inherited permissions
        part_rule.can_view = False
        part_rule.can_add = False
        part_rule.can_change = False
        part_rule.can_delete = False
        part_rule.save()

        for _ in range(2):
            group.save()

            permissions = {
                f'{p.content_type.app_label}.{p.codename}'
                for p in group.permissions.all().prefetch_related('content_type')
            }

            self.assertTrue(expected.isdisjoint(permissions))


class OwnerModelTest(InvenTreeTestCase):
    """Some simplistic tests to ensure the Owner model is setup correctly."""

    def do_request(self, endpoint, filters, status_code=200):
        """Perform an API request."""
        response = self.client.get(endpoint, filters, format='json')
        self.assertEqual(response.status_code, status_code)
        return response.data

    def test_owner(self):
        """Tests for the 'owner' model."""
        # Check that owner was created for user
        user_as_owner = Owner.get_owner(self.user)
        self.assertEqual(type(user_as_owner), Owner)

        # Check that owner was created for group
        group_as_owner = Owner.get_owner(self.group)
        self.assertEqual(type(group_as_owner), Owner)

        # Check name
        self.assertEqual(str(user_as_owner), 'testuser (user)')

        # Get related owners (user + group)
        related_owners = group_as_owner.get_related_owners(include_group=True)
        self.assertIn(user_as_owner, related_owners)
        self.assertIn(group_as_owner, related_owners)

        # Get related owners (only user)
        related_owners = group_as_owner.get_related_owners(include_group=False)
        self.assertIn(user_as_owner, related_owners)
        self.assertNotIn(group_as_owner, related_owners)

        # Get related owners on user
        related_owners = user_as_owner.get_related_owners()
        self.assertEqual(related_owners, [user_as_owner])

        # Check owner matching
        owners = Owner.get_owners_matching_user(self.user)
        self.assertEqual(owners, [user_as_owner, group_as_owner])

        # Delete user and verify owner was deleted too
        self.user.delete()
        user_as_owner = Owner.get_owner(self.user)
        self.assertEqual(user_as_owner, None)

        # Delete group and verify owner was deleted too
        self.group.delete()
        group_as_owner = Owner.get_owner(self.group)
        self.assertEqual(group_as_owner, None)

    def test_api(self):
        """Test user APIs."""
        self.client.logout()

        # not authed
        self.do_request(reverse('api-owner-list'), {}, 401)
        self.do_request(
            reverse('api-owner-detail', kwargs={'pk': self.user.id}), {}, 401
        )

        self.client.login(username=self.username, password=self.password)
        # user list
        self.do_request(reverse('api-owner-list'), {})

        # user list with 'is_active' filter
        self.do_request(reverse('api-owner-list'), {'is_active': False})

        # user list with search
        self.do_request(reverse('api-owner-list'), {'search': 'user'})

        # # owner detail - user
        # response = self.do_request(reverse('api-owner-detail', kwargs={'pk': 1}), {})
        # self.assertEqual(response['name'], self.username)
        # self.assertEqual(response['label'], 'user')
        # self.assertEqual(response['owner_id'], self.user.id)

        # # owner detail - group
        # group = self.user.groups.first()
        # response = self.do_request(reverse('api-owner-detail', kwargs={'pk': 2}), {})
        # self.assertEqual(response['name'], group.name)
        # self.assertEqual(response['label'], 'group')
        # self.assertEqual(response['owner_id'], group.pk)

        # own user detail
        response_detail = self.do_request(
            reverse('api-user-detail', kwargs={'pk': self.user.id}), {}, 200
        )
        self.assertEqual(response_detail['username'], self.username)

        response_me = self.do_request(reverse('api-user-me'), {}, 200)
        self.assertIn('language', response_me['profile'])
        self.assertIn('theme', response_me['profile'])

    def test_token(self):
        """Test token mechanisms."""
        self.client.logout()

        token = ApiToken.objects.filter(user=self.user)

        # not authed
        self.do_request(reverse('api-token'), {}, 401)

        self.client.login(username=self.username, password=self.password)
        # token get
        response = self.do_request(reverse('api-token'), {})
        raw_token = response['token']
        self.assertTrue(raw_token.startswith('inv-2-'))
        token = ApiToken.get_from_string(raw_token)
        assert token is not None
        self.assertTrue(token.validate(raw_token))

        # test user is associated with token
        response = self.do_request(
            reverse('api-user-me'), {'name': 'another-token'}, 200
        )
        self.assertEqual(response['username'], self.username)

    def test_display_name(self):
        """Test the display name for the owner."""
        owner = Owner.get_owner(self.user)
        self.assertEqual(owner.name(), 'testuser')
        self.assertEqual(str(owner), 'testuser (user)')

        # Change setting
        set_global_setting('DISPLAY_FULL_NAMES', True)
        self.user.first_name = 'first'
        self.user.last_name = 'last'
        self.user.save()
        owner = Owner.get_owner(self.user)

        # Now first / last should be used
        self.assertEqual(owner.name(), 'first last')
        self.assertEqual(str(owner), 'first last (user)')

        # Reset
        set_global_setting('DISPLAY_FULL_NAMES', False)
        self.user.first_name = ''
        self.user.last_name = ''
        self.user.save()


class MFALoginTest(InvenTreeAPITestCase):
    """Some simplistic tests to ensure that MFA is working."""

    def test_api(self):
        """Test that the API is working."""
        auth_data = {'username': self.username, 'password': self.password}
        login_url = reverse('browser:account:login')

        # Double login is not allowed
        self.post(login_url, auth_data, expected_code=409)

        # Normal login - no mfa
        self.client.logout()
        response = self.post(login_url, auth_data, expected_code=200)
        self._helper_meta_val(response)

        # Add MFA - trying in a limited loop in case of timing issues
        rc_codes = get_codes(user=self.user)[1]

        # There must be a TOTP device now - success
        self.get(reverse('browser:mfa:manage_totp'), expected_code=200)
        response = self.get(reverse('api-token'), expected_code=401)
        self.assertEqual(response.data['id'], 'reauthentication_required')
        self.post(
            reverse('browser:mfa:reauthenticate'),
            {'code': rc_codes[0]},
            expected_code=200,
        )
        self.get(reverse('api-token'), expected_code=200)

        # Login with MFA enabled but not provided
        self.client.logout()
        response = self.post(login_url, auth_data, expected_code=401)
        self._helper_meta_val(response, val=False)
        self.assertEqual(self._helper_get_flow(response)['is_pending'], True)
        self.get(reverse('api-token'), expected_code=401)

        # Login with MFA enabled and provided - second api call an success
        self.client.logout()
        response = self.post(login_url, auth_data, expected_code=401)
        # MFA not finished - no access allowed
        self.get(reverse('api-token'), expected_code=401)
        # Complete MFA (with recovery code to avoid timing issues)
        self.post(
            reverse('browser:mfa:authenticate'),
            {'code': rc_codes[1]},
            expected_code=401,
        )
        self.post(reverse('browser:mfa:trust'), {'trust': False}, expected_code=200)
        # and run through trust
        response = self.get(reverse('api-token'), expected_code=401)
        self.assertEqual(response.data['id'], 'reauthentication_required')
        self.post(
            reverse('browser:mfa:reauthenticate'),
            {'code': rc_codes[2]},
            expected_code=200,
        )
        self.get(reverse('api-token'), expected_code=200)

        # Login with MFA enabled and provided - but incorrect pwd
        self.client.logout()
        auth_data['password'] = 'wrong'
        response = self.post(login_url, auth_data, expected_code=400)
        self.assertContains(
            response,
            'The username and/or password you specified are not correct',
            status_code=400,
        )
        auth_data['password'] = self.password

    def _helper_meta_val(
        self, response, key: str = 'is_authenticated', val: bool = True
    ):
        """Helper to run a test on meta response."""
        self.assertEqual(response.json()['meta'][key], val)

    def _helper_get_flow(self, response, flow_id: str = 'mfa_authenticate'):
        """Helper to run a test on flow response."""
        flows = response.json()['data']['flows']
        return next(a for a in flows if a['id'] == flow_id)


class AdminTest(AdminTestCase):
    """Tests for the admin interface integration."""

    def test_user_admin_superuser_target(self):
        """A non-superuser staff user cannot modify a superuser via the admin interface."""
        from django.contrib.auth import get_user_model

        user_model = get_user_model()

        target = user_model.objects.create_user(
            username='root_user',
            email='root@example.org',
            password='root-password-123',
            is_superuser=True,
            is_staff=True,
        )
        regular = user_model.objects.create_user(
            username='regular_user', email='regular@example.org', password='pw-123456'
        )

        # Downgrade the test user to "staff + admin role"
        self.user.is_superuser = False
        self.user.save()

        for role in ['admin.view', 'admin.change', 'admin.delete']:
            self.assignRole(role)

        def url(name, user):
            return reverse(f'admin:auth_user_{name}', args=[user.pk])

        # Control: the regular user can be edited, including the password form
        self.assertEqual(self.client.get(url('change', regular)).status_code, 200)
        self.assertEqual(
            self.client.get(url('password_change', regular)).status_code, 200
        )

        # Superuser account: the change form is read-only
        response = self.client.post(
            url('change', target),
            {
                'username': 'root_user',
                'email': 'attacker@example.org',
                'is_active': 'on',
                'date_joined_0': '2020-01-01',
                'date_joined_1': '00:00:00',
            },
        )
        self.assertEqual(response.status_code, 403)

        # The admin "set password" form is not available
        self.assertEqual(
            self.client.get(url('password_change', target)).status_code, 403
        )

        response = self.client.post(
            url('password_change', target),
            {'password1': 'Hijacked-pw-987!', 'password2': 'Hijacked-pw-987!'},
        )
        self.assertEqual(response.status_code, 403)

        # Cannot delete the account
        self.assertEqual(self.client.get(url('delete', target)).status_code, 403)
        self.assertEqual(
            self.client.post(url('delete', target), {'post': 'yes'}).status_code, 403
        )

        # Bulk delete action is refused if it includes a superuser account
        response = self.client.post(
            reverse('admin:auth_user_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [target.pk, regular.pk],
                'post': 'yes',
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(user_model.objects.filter(pk=regular.pk).exists())

        target.refresh_from_db()
        self.assertEqual(target.email, 'root@example.org')
        self.assertTrue(target.check_password('root-password-123'))
        self.assertTrue(target.is_active)

    def test_admin(self):
        """Test the admin URL."""
        my_token = self.helper(
            model=ApiToken, model_kwargs={'user': self.user, 'name': 'test-token'}
        )
        self.assertTrue(
            my_token.token.endswith(
                f'-{datetime.datetime.now().date().isoformat().replace("-", "")}'
            )
        )
        self.assertTrue(my_token.validate(my_token.token))
        # Additionally test str fnc
        self.assertEqual(str(my_token), my_token.token)

    def test_owner_admin_search(self):
        """Test search functionality in OwnerAdmin."""
        from django.contrib.admin.sites import site
        from django.contrib.auth import get_user_model
        from django.test import RequestFactory

        from users.admin import OwnerAdmin

        owner_admin = OwnerAdmin(Owner, site)
        request = RequestFactory().get('/admin/')
        request.user = self.user

        # Create distinct user and group
        test_user = get_user_model().objects.create_user(
            username='searchable_user',
            first_name='Searchy',
            last_name='Tester',
            email='searchy@example.com',
            password='password',
        )
        test_group = Group.objects.create(name='SearchableGroup')

        user_owner = Owner.get_owner(test_user)
        group_owner = Owner.get_owner(test_group)

        # Empty search returns full queryset
        qs, use_distinct = owner_admin.get_search_results(
            request, Owner.objects.all(), ''
        )
        self.assertFalse(use_distinct)
        self.assertIn(user_owner, qs)
        self.assertIn(group_owner, qs)

        # Search by username
        qs, use_distinct = owner_admin.get_search_results(
            request, Owner.objects.all(), 'searchable_user'
        )
        self.assertTrue(use_distinct)
        self.assertIn(user_owner, qs)
        self.assertNotIn(group_owner, qs)

        # Search by first name
        qs, _ = owner_admin.get_search_results(request, Owner.objects.all(), 'Searchy')
        self.assertIn(user_owner, qs)
        self.assertNotIn(group_owner, qs)

        # Search by last name
        qs, _ = owner_admin.get_search_results(request, Owner.objects.all(), 'Tester')
        self.assertIn(user_owner, qs)
        self.assertNotIn(group_owner, qs)

        # Search by email
        qs, _ = owner_admin.get_search_results(
            request, Owner.objects.all(), 'searchy@example.com'
        )
        self.assertIn(user_owner, qs)
        self.assertNotIn(group_owner, qs)

        # Search by group name
        qs, _ = owner_admin.get_search_results(
            request, Owner.objects.all(), 'SearchableGroup'
        )
        self.assertIn(group_owner, qs)
        self.assertNotIn(user_owner, qs)

        # Search non-existent term
        qs, _ = owner_admin.get_search_results(
            request, Owner.objects.all(), 'nonexistentxyzterm'
        )
        self.assertEqual(qs.count(), 0)

    def test_usersession_admin_delete(self):
        """Deleting a UserSession via the admin must log the user out."""
        from django.contrib.auth import get_user_model
        from django.contrib.sessions.models import Session

        from allauth.usersessions.models import UserSession
        from rest_framework.test import APIClient

        victim = get_user_model().objects.create_user(
            username='victim', password='password'
        )
        me_url = reverse('api-user-me')

        def login_victim():
            """Log in as the victim user and return the client and its UserSession."""
            client = APIClient()
            client.login(username='victim', password='password')
            self.assertEqual(client.get(me_url).status_code, 200)
            # client.login() bypasses the allauth signal which tracks the session
            session = UserSession.objects.create(
                user=victim, session_key=client.session.session_key, ip='127.0.0.1'
            )
            return client, session

        def check_logged_out(client, session):
            """Check the victim session has been ended."""
            self.assertFalse(UserSession.objects.filter(pk=session.pk).exists())
            self.assertFalse(Session.objects.filter(pk=session.session_key).exists())
            self.assertIn(client.get(me_url).status_code, [401, 403])

        # Single object delete view
        client, session = login_victim()
        self.client.post(
            reverse('admin:usersessions_usersession_delete', args=[session.pk]),
            {'post': 'yes'},
        )
        check_logged_out(client, session)

        # Bulk "delete selected" action
        client, session = login_victim()
        self.client.post(
            reverse('admin:usersessions_usersession_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [session.pk],
                'post': 'yes',
            },
        )
        check_logged_out(client, session)

    def test_owner_admin_autocomplete(self):
        """Test admin autocomplete endpoint for SalesOrder responsible field."""
        url = reverse('admin:autocomplete')
        response = self.get(
            url,
            data={
                'term': self.user.username,
                'app_label': 'order',
                'model_name': 'salesorder',
                'field_name': 'responsible',
            },
            expected_code=200,
        )
        data = response.json()
        self.assertIn('results', data)
        user_owner = Owner.get_owner(self.user)
        owner_ids = [res['id'] for res in data['results']]
        self.assertIn(str(user_owner.pk), owner_ids)


class SuperuserTargetAdminTest(AdminTestCase):
    """Non-superuser staff cannot use the admin to access credentials which belong to a superuser.

    Otherwise a staff user with the 'admin' role could (for example) issue an
    API token for a superuser account, and act as that superuser.
    """

    def setUp(self):
        """Create a superuser target, and downgrade the test user to 'staff + admin role'."""
        super().setUp()

        from django.contrib.auth import get_user_model

        user_model = get_user_model()

        self.root = user_model.objects.create_user(
            username='root_user',
            email='root@example.org',
            password='root-password-123',
            is_superuser=True,
            is_staff=True,
        )

        self.regular = user_model.objects.create_user(
            username='regular_user', email='regular@example.org', password='pw-123456'
        )

        self.user.is_superuser = False
        self.user.is_staff = True
        self.user.save()

        for role in ['admin.view', 'admin.add', 'admin.change', 'admin.delete']:
            self.assignRole(role)

    def token_data(self, user, key):
        """Form data for the ApiToken admin 'add' view."""
        return {
            'key': key,
            'user': user.pk,
            'name': 'admin-token',
            'expiry': (datetime.date.today() + datetime.timedelta(days=30)).isoformat(),
            'metadata': 'null',
        }

    def test_api_token_add(self):
        """An API token cannot be created for a superuser account."""
        url = reverse('admin:users_apitoken_add')

        # Control: a token can be created for a regular user
        response = self.client.post(
            url, self.token_data(self.regular, 'inv-regular-token-key-1234')
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ApiToken.objects.filter(
                user=self.regular, key='inv-regular-token-key-1234'
            ).exists()
        )

        # A token cannot be created for the superuser account
        response = self.client.post(
            url, self.token_data(self.root, 'inv-attacker-chosen-key-1234')
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Select a valid choice')
        self.assertFalse(ApiToken.objects.filter(user=self.root).exists())

        # Control: a superuser can still create a token for a superuser account
        self.user.is_superuser = True
        self.user.save()

        response = self.client.post(
            url, self.token_data(self.root, 'inv-superuser-token-key-1234')
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ApiToken.objects.filter(user=self.root).exists())

    def test_api_token_existing(self):
        """Existing superuser tokens cannot be viewed, changed or deleted."""
        root_token = ApiToken.objects.create(user=self.root, name='root-token')
        regular_token = ApiToken.objects.create(user=self.regular, name='regular-token')

        # Not shown in the list view
        response = self.client.get(reverse('admin:users_apitoken_changelist'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'regular-token')
        self.assertNotContains(response, 'root-token')

        # Change and delete views are not accessible
        for view in ['change', 'delete']:
            url = reverse(f'admin:users_apitoken_{view}', args=[root_token.pk])
            self.assertNotEqual(self.client.get(url).status_code, 200)

        self.client.post(
            reverse('admin:users_apitoken_change', args=[root_token.pk]),
            {'revoked': 'on', 'metadata': 'null'},
        )
        self.client.post(
            reverse('admin:users_apitoken_delete', args=[root_token.pk]),
            {'post': 'yes'},
        )

        # Bulk delete only affects the tokens the user can access
        self.client.post(
            reverse('admin:users_apitoken_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [root_token.pk, regular_token.pk],
                'post': 'yes',
            },
        )

        root_token.refresh_from_db()
        self.assertFalse(root_token.revoked)

    def test_email_address(self):
        """An email address cannot be added to (or verified for) a superuser account."""
        from allauth.account.models import EmailAddress

        url = reverse('admin:account_emailaddress_add')

        def data(user, email):
            return {'user': user.pk, 'email': email, 'verified': 'on', 'primary': 'on'}

        # Control: regular user
        response = self.client.post(url, data(self.regular, 'new@example.org'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            EmailAddress.objects.filter(
                user=self.regular, email='new@example.org'
            ).exists()
        )

        # Superuser account
        response = self.client.post(url, data(self.root, 'attacker@example.org'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            EmailAddress.objects.filter(email='attacker@example.org').exists()
        )

        # The "make verified" bulk action ignores superuser addresses
        address = EmailAddress.objects.create(
            user=self.root, email='unverified@example.org', verified=False
        )

        self.client.post(
            reverse('admin:account_emailaddress_changelist'),
            {'action': 'make_verified', '_selected_action': [address.pk]},
        )

        address.refresh_from_db()
        self.assertFalse(address.verified)

    def test_totp_device(self):
        """The TOTP secret for a superuser account cannot be viewed."""
        from django_otp.plugins.otp_totp.models import TOTPDevice

        device = TOTPDevice.objects.create(user=self.root, name='root-device')
        regular_device = TOTPDevice.objects.create(
            user=self.regular, name='regular-device'
        )

        for view in ['config', 'qrcode']:
            response = self.client.get(
                reverse(f'admin:otp_totp_totpdevice_{view}', args=[device.pk])
            )
            self.assertEqual(response.status_code, 403)

            # Control
            response = self.client.get(
                reverse(f'admin:otp_totp_totpdevice_{view}', args=[regular_device.pk])
            )
            self.assertEqual(response.status_code, 200)

    def test_oauth2_token(self):
        """An OAuth2 access token cannot be created for a superuser account."""
        from oauth2_provider.models import get_access_token_model

        model = get_access_token_model()

        response = self.client.post(
            reverse('admin:oauth2_provider_accesstoken_add'),
            {
                'user': self.root.pk,
                'token': 'attacker-chosen-oauth-token-value',
                'expires_0': '2099-01-01',
                'expires_1': '00:00:00',
                'scope': 'a:superuser',
            },
        )
        # Note: django-oauth-toolkit may also disallow adding tokens via the admin
        self.assertIn(response.status_code, [200, 403])
        self.assertFalse(model.objects.filter(user=self.root).exists())

        # An existing superuser token cannot be viewed (or revoked)
        token = model.objects.create(
            user=self.root,
            token='existing-oauth-token-value-123456',
            expires=datetime.datetime(2099, 1, 1, tzinfo=datetime.UTC),
            scope='a:superuser',
        )

        response = self.client.get(
            reverse('admin:oauth2_provider_accesstoken_change', args=[token.pk])
        )
        self.assertNotEqual(response.status_code, 200)
        self.assertTrue(model.objects.filter(pk=token.pk).exists())

    def test_protected_admins(self):
        """Every registered admin for a user-owned credential model is protected.

        This guards against new (or third-party) admin classes which expose
        a 'user' field to staff accounts without the superuser restriction.
        """
        from django.contrib import admin
        from django.contrib.auth import get_user_model
        from django.test import RequestFactory

        from users.admin import SuperuserTargetAdminMixin

        user_model = get_user_model()

        request = RequestFactory().get('/')
        request.user = self.user

        # Models where a 'user' field only records data attribution or
        # per-user preferences, and cannot be used to act as that user
        not_credentials = {
            'common_apicallrecord',
            'common_barcodescanresult',
            'common_dataoutput',
            'common_inventreeusersetting',
            'common_notificationmessage',
            'common_webhookendpoint',
            'importer_dataimportsession',
            'stock_stockitemtestresult',
            'users_tipresult',
            'usersessions_usersession',
        }

        unprotected = []

        for model, model_admin in admin.site._registry.items():
            if model is user_model:
                continue

            field_names = [
                f.name
                for f in model._meta.get_fields()
                if f.concrete
                and (f.many_to_one or f.one_to_one)
                and f.related_model is user_model
            ]

            if 'user' not in field_names:
                continue

            label = f'{model._meta.app_label}_{model._meta.model_name}'

            if label in not_credentials:
                continue

            if isinstance(model_admin, SuperuserTargetAdminMixin):
                continue

            if model_admin.has_view_permission(
                request
            ) or model_admin.has_add_permission(request):
                unprotected.append(label)

        self.assertEqual(unprotected, [])

        # Sanity check: the known credential models are protected
        for label in [
            'users.ApiToken',
            'account.EmailAddress',
            'socialaccount.SocialAccount',
            'mfa.Authenticator',
            'otp_totp.TOTPDevice',
            'otp_static.StaticDevice',
            'oauth2_provider.AccessToken',
            'oauth2_provider.RefreshToken',
            'oauth2_provider.Grant',
            'oauth2_provider.IDToken',
            'oauth2_provider.Application',
        ]:
            self.assertIsInstance(
                admin.site.get_model_admin(apps.get_model(label)),
                SuperuserTargetAdminMixin,
            )


class UserProfileTest(InvenTreeAPITestCase):
    """Tests for the user profile API endpoints."""

    def test_regional_locale(self):
        """Profile locale overrides and clearing do not change UI language."""
        from common.settings import set_global_setting

        set_global_setting('REGIONAL_LOCALE', 'en-NL')
        url = reverse('api-user-profile')
        response = self.patch(url, {'language': 'en', 'regional_locale': 'de_DE'})
        self.assertEqual(response.data['regional_locale'], 'de-DE')
        self.assertEqual(response.data['regional_locale_info']['code'], 'de-DE')
        self.assertEqual(response.data['language'], 'en')
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.regional_locale, 'de-DE')

        for value in ['xx-ZZ', 'en-US-u-ca-buddhist']:
            response = self.patch(url, {'regional_locale': value}, expected_code=400)
            self.assertIn('regional_locale', response.data)

        for value in ['', None]:
            response = self.patch(url, {'regional_locale': value})
            self.assertFalse(response.data['regional_locale'])
            self.assertEqual(response.data['regional_locale_info']['code'], 'en-NL')
            self.assertEqual(response.data['language'], 'en')

        metadata = self.options(url).data['actions']['GET']['regional_locale']
        self.assertNotIn('choices', metadata)

        type(self.user.profile).objects.filter(user=self.user).update(
            regional_locale='invalid'
        )
        response = self.get(reverse('api-user-me'))
        self.assertEqual(
            response.data['profile']['regional_locale_info']['code'], 'en-NL'
        )

    def test_profile_retrieve(self):
        """Test retrieving the user profile."""
        response = self.client.get(reverse('api-user-profile'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('language', response.data)
        self.assertIn('theme', response.data)
        self.assertIn('widgets', response.data)
        self.assertIn('displayname', response.data)
        self.assertIn('position', response.data)
        self.assertIn('status', response.data)
        self.assertIn('location', response.data)
        self.assertIn('active', response.data)
        self.assertIn('contact', response.data)
        self.assertIn('type', response.data)
        self.assertIn('organisation', response.data)
        self.assertIn('primary_group', response.data)

    def test_profile_update(self):
        """Test updating the user profile."""
        data = {
            'language': 'en',
            'theme': {'color': 'blue'},
            'widgets': {'widget1': 'value1'},
            'displayname': 'Test User',
            'status': 'Active',
            'location': 'Test Location',
            'active': True,
            'contact': 'test@example.com',
            'type': 'internal',
            'organisation': 'Test Organisation',
            'primary_group': self.group.pk,
        }
        response = self.patch(reverse('api-user-profile'), data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['language'], data['language'])
        self.assertEqual(response.data['theme'], data['theme'])
        self.assertEqual(response.data['widgets'], data['widgets'])
        self.assertEqual(response.data['displayname'], data['displayname'])
        self.assertEqual(response.data['status'], data['status'])
        self.assertEqual(response.data['location'], data['location'])
        self.assertEqual(response.data['active'], data['active'])
        self.assertEqual(response.data['contact'], data['contact'])
        self.assertEqual(response.data['type'], data['type'])
        self.assertEqual(response.data['organisation'], data['organisation'])
        self.assertEqual(response.data['primary_group'], data['primary_group'])

    def test_primary_group_validation(self):
        """Test that primary_group is a group that the user is a member of."""
        new_group = Group.objects.create(name='New Group')
        profile = self.user.profile
        profile.primary_group = new_group
        profile.save()
        self.assertIsNone(profile.primary_group)

    def test_validate_primary_group_on_save(self):
        """Test validate_primary_group_on_save signal handler."""
        group = Group.objects.create(name='Test Group')
        self.user.groups.add(group)
        profile = self.user.profile
        profile.primary_group = group
        profile.save()

        # Ensure primary_group is set correctly
        self.assertEqual(profile.primary_group, group)

        # Remove user from group and save group
        self.user.groups.remove(group)

        # Ensure primary_group is set to None
        profile.refresh_from_db()
        self.assertIsNone(profile.primary_group)

    def test_validate_primary_group_on_delete(self):
        """Test validate_primary_group_on_delete signal handler."""
        group = Group.objects.create(name='Test Group')
        self.user.groups.add(group)
        profile = self.user.profile
        profile.primary_group = group
        profile.save()

        # Ensure primary_group is set correctly
        self.assertEqual(profile.primary_group, group)

        # Delete group
        group.delete()

        # Ensure primary_group is set to None
        profile.refresh_from_db()
        self.assertIsNone(profile.primary_group)

    def test_tip_backfill_race(self):
        """Test that backfilling tip results tolerates records created concurrently."""
        tip_id = KNOWN_IDS[0]

        TipResult.objects.create(user=self.user, tip_id=tip_id)

        # Simulate another request creating the record after the existing IDs are checked
        mock_qs = mock.Mock()
        mock_qs.values_list.return_value = []

        with mock.patch.object(TipResult.objects, 'filter', return_value=mock_qs):
            TipResult.backfill(self.user)

        results = TipResult.objects.filter(user=self.user)

        self.assertEqual(results.filter(tip_id=tip_id).count(), 1)
        self.assertEqual(set(results.values_list('tip_id', flat=True)), set(KNOWN_IDS))


class UserProfileMetadataPermissionTests(InvenTreeAPITestCase):
    """Tests for the generic metadata endpoint against the UserProfile model."""

    def setUp(self):
        """Create a second user with their own profile."""
        from django.contrib.auth import get_user_model

        super().setUp()

        self.other_user = get_user_model().objects.create_user(
            username='other_metadata_user', password='password'
        )

    def _metadata_url(self, pk):
        return reverse(
            'api-generic-metadata', kwargs={'model': 'userprofile', 'pk': pk}
        )

    def test_own_profile_metadata_is_accessible(self):
        """A user can read/write their own profile metadata via the generic endpoint."""
        url = self._metadata_url(self.user.profile.pk)
        self.get(url, expected_code=200)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=200)

    def test_other_users_profile_metadata_is_denied(self):
        """A user cannot read/write another user's profile metadata via the generic endpoint."""
        url = self._metadata_url(self.other_user.profile.pk)
        self.get(url, expected_code=403)
        self.patch(url, {'metadata': {'x': 1}}, expected_code=403)


class MfaEnforcedTest(TestCase):
    """Tests for the mfa_enforced helper function."""

    def test_setting(self):
        """MFA enforcement follows the LOGIN_ENFORCE_MFA global setting."""
        from users.authentication import mfa_enforced

        with self.settings(MFA_ENABLED=True), mock.patch.dict('os.environ', {}):
            # Ensure the environment variable is not set (restored after the block)
            os.environ.pop('INVENTREE_LOGIN_ENFORCE_MFA', None)

            set_global_setting('LOGIN_ENFORCE_MFA', False)
            self.assertFalse(mfa_enforced())

            set_global_setting('LOGIN_ENFORCE_MFA', True)
            self.assertTrue(mfa_enforced())

            set_global_setting('LOGIN_ENFORCE_MFA', False)

        # Never enforced if MFA support is disabled on the server
        with (
            self.settings(MFA_ENABLED=False),
            mock.patch.dict('os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': 'True'}),
        ):
            self.assertFalse(mfa_enforced())

    def test_environment(self):
        """The environment variable overrides the setting, and is parsed as a boolean."""
        from users.authentication import mfa_enforced

        set_global_setting('LOGIN_ENFORCE_MFA', False)

        with self.settings(MFA_ENABLED=True):
            for value in ['True', 'true', '1', 'yes']:
                with mock.patch.dict(
                    'os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': value}
                ):
                    self.assertTrue(mfa_enforced(), value)

            # "False-y" values must not enforce MFA
            set_global_setting('LOGIN_ENFORCE_MFA', True)

            for value in ['False', 'false', '0', 'no']:
                with mock.patch.dict(
                    'os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': value}
                ):
                    self.assertFalse(mfa_enforced(), value)

        set_global_setting('LOGIN_ENFORCE_MFA', False)


class SuperuserOnlyAdminTest(AdminTestCase):
    """Models which may contain credentials for any user are only available to superusers.

    Otherwise a staff user with the 'admin' role could (for example) read a
    password reset link from the email log, and take over a superuser account.
    """

    def setUp(self):
        """Create an instance of each restricted model."""
        super().setUp()

        from django_mailbox.models import Mailbox, Message, MessageAttachment

        from common.models import EmailMessage, WebhookMessage

        email = EmailMessage.objects.create(
            subject='Password reset',
            body='https://example.org/set-password?key=secret-reset-key',
            to='root@example.org',
            sender='server@example.org',
            priority=3,
        )
        mailbox = Mailbox.objects.create(
            name='inbox', uri='imap+ssl://user:secret-mail-pw@mail.example.org'
        )
        message = Message.objects.create(
            mailbox=mailbox,
            subject='inbound',
            message_id='1',
            from_header='a@example.org',
            to_header='b@example.org',
            body='Subject: inbound\n\nHello',
        )

        self.email = email
        self.mailbox = mailbox
        self.instances = [
            email,
            email.thread,
            WebhookMessage.objects.create(host='example.org'),
            mailbox,
            message,
            MessageAttachment.objects.create(message=message, document='file.txt'),
        ]

    def admin_url(self, instance, view):
        """Return the admin URL for the given model instance."""
        args = [instance.pk] if view in ['change', 'delete'] else []
        meta = instance._meta
        return reverse(f'admin:{meta.app_label}_{meta.model_name}_{view}', args=args)

    def test_staff(self):
        """A staff user has no access, even with every 'admin' role permission."""
        from django.contrib import admin
        from django.contrib.auth import get_user_model
        from django.test import RequestFactory

        self.user.is_superuser = False
        self.user.is_staff = True
        self.user.save()

        for role in ['admin.view', 'admin.add', 'admin.change', 'admin.delete']:
            self.assignRole(role)

        request = RequestFactory().get('/')
        request.user = get_user_model().objects.get(pk=self.user.pk)

        # Control: the user does hold the underlying model permissions
        self.assertTrue(request.user.has_perm('common.view_emailmessage'))
        self.assertTrue(request.user.has_perm('django_mailbox.view_mailbox'))

        for instance in self.instances:
            with self.subTest(model=instance._meta.label):
                model_admin = admin.site.get_model_admin(type(instance))

                self.assertFalse(model_admin.has_module_permission(request))
                self.assertFalse(model_admin.has_add_permission(request))
                self.assertFalse(model_admin.has_view_permission(request, instance))
                self.assertFalse(model_admin.has_change_permission(request, instance))
                self.assertFalse(model_admin.has_delete_permission(request, instance))

        # Check the actual response for the most sensitive models
        for instance in [self.email, self.mailbox]:
            for view in ['changelist', 'change']:
                response = self.client.get(self.admin_url(instance, view))
                self.assertEqual(response.status_code, 403)

        # Models are not listed on the admin index page
        response = self.client.get(reverse('admin:index'))
        self.assertContains(response, reverse('admin:users_apitoken_changelist'))

        for instance in self.instances:
            self.assertNotContains(response, self.admin_url(instance, 'changelist'))

    def test_superuser(self):
        """A superuser retains access, and the message logs remain read-only."""
        self.user.is_superuser = True
        self.user.is_staff = True
        self.user.save()

        for instance in self.instances:
            for view in ['changelist', 'change']:
                with self.subTest(model=instance._meta.label, view=view):
                    response = self.client.get(self.admin_url(instance, view))
                    self.assertEqual(response.status_code, 200)

        self.assertContains(
            self.client.get(self.admin_url(self.email, 'change')), 'secret-reset-key'
        )

        for view in ['add', 'delete']:
            response = self.client.get(self.admin_url(self.email, view))
            self.assertEqual(response.status_code, 403)

            response = self.client.get(self.admin_url(self.mailbox, view))
            self.assertEqual(response.status_code, 200)
