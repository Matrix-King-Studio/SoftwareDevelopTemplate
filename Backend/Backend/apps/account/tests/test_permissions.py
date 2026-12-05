from django.test import override_settings
from django.urls import path
from rest_framework.test import APITestCase

from account.models import User
from Backend.common.access.token_service import TokenService
from Backend.common.api.views import StandardAPIView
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
