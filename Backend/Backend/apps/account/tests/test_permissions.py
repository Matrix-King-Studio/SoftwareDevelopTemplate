from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings
from django.urls import path
from rest_framework.test import APITestCase

from account.models import User
from Backend.framework.access.permissions import HasRolePermission, IsActiveUser, IsOwnerOrAdmin
from Backend.framework.access.token_service import TokenService
from Backend.framework.api.views import StandardAPIView
from tests.helpers import assert_http_envelope


class _ProtectedView(StandardAPIView):
    def get(self, request):
        return self.success()


urlpatterns = [path("protected/", _ProtectedView.as_view())]


@override_settings(ROOT_URLCONF=__name__)
class DefaultPermissionTests(APITestCase):
    def test_view_requires_bearer_authentication_by_default(self):
        assert_http_envelope(self, self.client.get("/protected/"), 401)

        user = User.objects.create_user(username="api-user")
        access = TokenService.build_access_token(user)
        response = self.client.get("/protected/", HTTP_AUTHORIZATION=f"Bearer {access}")
        assert_http_envelope(self, response, 200)


class AccessPermissionClassTests(SimpleTestCase):
    def test_is_active_user_checks_authentication_and_soft_delete(self):
        perm = IsActiveUser()
        view = SimpleNamespace()
        self.assertFalse(perm.has_permission(SimpleNamespace(user=None), view))
        self.assertFalse(
            perm.has_permission(
                SimpleNamespace(user=SimpleNamespace(is_authenticated=True, is_delete=True)),
                view,
            )
        )
        self.assertTrue(
            perm.has_permission(
                SimpleNamespace(user=SimpleNamespace(is_authenticated=True, is_delete=False)),
                view,
            )
        )

    def test_has_role_permission_matches_required_roles(self):
        perm = HasRolePermission()
        view = SimpleNamespace(required_roles=("admin", "auditor"))

        member = SimpleNamespace(is_authenticated=True, is_delete=False, role="member")
        auditor = SimpleNamespace(is_authenticated=True, is_delete=False, roles=["auditor"])
        staff = SimpleNamespace(is_authenticated=True, is_delete=False, is_staff=True)

        self.assertFalse(perm.has_permission(SimpleNamespace(user=member), view))
        self.assertTrue(perm.has_permission(SimpleNamespace(user=auditor), view))
        self.assertTrue(perm.has_permission(SimpleNamespace(user=staff), view))

    def test_is_owner_or_admin_prevents_idor(self):
        perm = IsOwnerOrAdmin()
        view = SimpleNamespace(owner_field="user_id")

        owner = SimpleNamespace(pk=10, is_authenticated=True, is_delete=False, role="member")
        stranger = SimpleNamespace(pk=20, is_authenticated=True, is_delete=False, role="member")
        admin = SimpleNamespace(pk=99, is_authenticated=True, is_delete=False, role="admin")
        resource = SimpleNamespace(user_id=10)

        self.assertTrue(perm.has_object_permission(SimpleNamespace(user=owner), view, resource))
        self.assertFalse(perm.has_object_permission(SimpleNamespace(user=stranger), view, resource))
        self.assertTrue(perm.has_object_permission(SimpleNamespace(user=admin), view, resource))
