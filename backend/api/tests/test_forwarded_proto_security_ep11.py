from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from api.middleware import TrustedForwardedProtoMiddleware


class TrustedForwardedProtoMiddlewareTests(SimpleTestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()

    @override_settings(
        SECURE_TRUSTED_PROXY_IPS=("10.0.0.2",),
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
    )
    def test_untrusted_peer_cannot_spoof_https(self) -> None:
        request = self.factory.get("/", HTTP_X_FORWARDED_PROTO="https")
        request.META["REMOTE_ADDR"] = "198.51.100.7"
        middleware = TrustedForwardedProtoMiddleware(
            lambda current_request: HttpResponse(str(current_request.is_secure()))
        )

        response = middleware(request)

        self.assertEqual(response.content, b"False")
        self.assertNotIn("HTTP_X_FORWARDED_PROTO", request.META)

    @override_settings(
        SECURE_TRUSTED_PROXY_IPS=("10.0.0.2",),
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
    )
    def test_trusted_proxy_can_mark_https(self) -> None:
        request = self.factory.get("/", HTTP_X_FORWARDED_PROTO="https")
        request.META["REMOTE_ADDR"] = "10.0.0.2"
        middleware = TrustedForwardedProtoMiddleware(
            lambda current_request: HttpResponse(str(current_request.is_secure()))
        )

        response = middleware(request)

        self.assertEqual(response.content, b"True")
        self.assertEqual(request.META["HTTP_X_FORWARDED_PROTO"], "https")
