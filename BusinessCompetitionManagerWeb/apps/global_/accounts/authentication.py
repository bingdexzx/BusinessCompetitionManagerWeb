"""JWT 认证：在标准校验外比对 tokenVersion，顶号/改密后旧令牌立即失效。"""

from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken

from apps.common import context as ctx


class GipfelJWTAuthentication(JWTAuthentication):
    """在标准 JWT 认证上追加 tokenVersion 校验，并把用户回填到日志上下文。"""

    def authenticate(self, request):
        # JWTAuthenticationMiddleware 已校验过的请求直接复用，避免同一请求查两次用户表。
        underlying = getattr(request, '_request', request)
        cached = getattr(underlying, '_gipfel_jwt_auth', None)
        if cached is not None:
            user, validated_token, header = cached
            if self.get_header(request) == header:
                ctx.set_log_user(user)
                return user, validated_token
        return super().authenticate(request)

    def get_validated_token(self, raw_token):
        validated = super().get_validated_token(raw_token)
        return validated

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        token_version = validated_token.get('tv')
        if token_version is not None and int(token_version) != user.token_version:
            raise InvalidToken('令牌已失效（tokenVersion 不匹配）')
        ctx.set_log_user(user)
        return user
