"""在限流/日志中间件之前识别 Bearer JWT 用户。

Django 的 ``AuthenticationMiddleware`` 只处理会话；DRF 的 JWT 认证发生在视图阶段。
如果等到 DRF 认证，``RateLimitMiddleware`` 看到的 ``request.user`` 永远是匿名用户，
按角色（player/admin/superuser）计数的额度就不会生效。这里提前校验一次并缓存在请求上，
供 DRF 的 ``GipfelJWTAuthentication`` 复用，避免重复查库。
"""

from rest_framework.exceptions import AuthenticationFailed

from apps.global_.accounts.authentication import GipfelJWTAuthentication


class JWTAuthenticationMiddleware:
    """把合法 Bearer token 对应用户提前挂到 request 上（不改变无效 token 的 401 行为）。"""

    def __init__(self, get_response):
        self.get_response = get_response
        self.authenticator = GipfelJWTAuthentication()

    def __call__(self, request):
        self._attach_user(request)
        return self.get_response(request)

    def _attach_user(self, request):
        header = request.META.get('HTTP_AUTHORIZATION')
        if not header or not str(header).lower().startswith('bearer '):
            return
        try:
            result = self.authenticator.authenticate(request)
        except (AuthenticationFailed, TypeError, ValueError):
            # 无效 token 留给 DRF 在视图阶段返回标准 401；限流按匿名处理即可。
            return
        if not result:
            return
        user, validated_token = result
        request.user = user
        request._gipfel_jwt_auth = (
            user,
            validated_token,
            self.authenticator.get_header(request),
        )
