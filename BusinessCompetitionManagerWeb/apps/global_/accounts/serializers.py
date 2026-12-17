"""账号相关序列化器（注册 / JWT / 个人信息）。"""

from django.contrib.auth import get_user_model
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings

from apps.global_.memberships.models import CompetitionMembership
from apps.common.passwords import new_password_error

User = get_user_model()


class MembershipSerializer(serializers.Serializer):
    id = serializers.IntegerField(source='competition.id')
    competitionName = serializers.CharField(source='competition.name')
    competitionStatus = serializers.CharField(source='competition.status')
    identity = serializers.CharField()
    identityLabel = serializers.CharField(source='get_identity_display')
    managedCompanies = serializers.JSONField(source='managed_companies')


class UserSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    username = serializers.CharField(read_only=True)
    email = serializers.EmailField(allow_null=True, default=None)
    displayName = serializers.CharField(source='display_name', default='')
    avatar = serializers.CharField(default='')
    firm = serializers.IntegerField(source='firm_id', allow_null=True, default=None)
    firmName = serializers.CharField(source='firm.name', allow_null=True, default=None)
    isActive = serializers.BooleanField(source='is_active')
    isSuperuser = serializers.BooleanField(source='is_superuser')
    dateJoined = serializers.DateTimeField(source='date_joined')
    memberships = serializers.SerializerMethodField()

    def get_memberships(self, obj):
        qs = (
            CompetitionMembership.objects
            .filter(user=obj, is_active=True)
            .select_related('competition')
            .order_by('-created_at')
        )
        return MembershipSerializer(qs, many=True).data


class RegisterSerializer(serializers.ModelSerializer):
    """注册：真实姓名（``display_name``）必填，全站展示与各类名单都依赖它。"""

    password = serializers.CharField(write_only=True, min_length=8, max_length=128)
    email = serializers.EmailField(required=False, allow_blank=True, allow_null=True)
    displayName = serializers.CharField(
        source='display_name', required=True, allow_blank=False, max_length=100,
        error_messages={
            'required': '请输入真实姓名',
            'blank': '请输入真实姓名',
            'max_length': '真实姓名最长 100 个字符',
        },
    )
    firmId = serializers.IntegerField(source='firm_id', required=False, allow_null=True, default=None)

    class Meta:
        model = User
        fields = ['username', 'password', 'email', 'displayName', 'firmId']

    def validate_email(self, value):
        value = (value or '').strip()
        if not value:
            return None  # 邮箱可选：留空统一存 NULL，避免空串触发 unique 冲突
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('该邮箱已被注册')
        return value

    def validate_password(self, value):
        raw = self.initial_data if isinstance(self.initial_data, dict) else {}
        user = User(
            username=raw.get('username') or '',
            email=raw.get('email') or '',
            display_name=raw.get('displayName') or '',
        )
        error = new_password_error(value, user=user)
        if error:
            raise serializers.ValidationError(error)
        return value

    def validate_firmId(self, value):
        from apps.global_.firms.models import Firm
        if value is not None and not Firm.objects.filter(pk=value).exists():
            raise serializers.ValidationError('商社不存在')
        return value

    def create(self, validated_data):
        firm_id = validated_data.pop('firm_id', None)
        password = validated_data.pop('password')
        user = User(**validated_data)
        user.firm_id = firm_id
        user.set_password(password)
        user.save()
        return user


class GipfelTokenObtainPairSerializer(TokenObtainPairSerializer):
    """签发 JWT，附带 tokenVersion / 用户名（供令牌校验与前端使用）。"""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token['tv'] = user.token_version
        token['username'] = user.username
        token['is_superuser'] = user.is_superuser
        return token


class GipfelTokenRefreshSerializer(TokenRefreshSerializer):
    """刷新令牌时同时校验 tokenVersion：改密/停用后旧 refresh 不能再换新 access。"""

    def validate(self, attrs):
        refresh = self.token_class(attrs['refresh'])
        user_id = refresh.payload.get(api_settings.USER_ID_CLAIM)
        token_version = refresh.payload.get('tv')
        if user_id and token_version is not None:
            user = (
                get_user_model().objects
                .filter(**{api_settings.USER_ID_FIELD: user_id})
                .only('token_version')
                .first()
            )
            if user is not None and int(token_version) != user.token_version:
                raise InvalidToken('令牌已失效（tokenVersion 不匹配）')
        return super().validate(attrs)
