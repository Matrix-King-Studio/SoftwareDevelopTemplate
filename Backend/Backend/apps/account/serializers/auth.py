"""
账户相关序列化器。

包含:
- ``RegisterSerializer``：注册参数校验(username/password1/password2)
- ``LoginSerializer``：登录参数校验(username/password)
- ``RefreshTokenSerializer``：刷新令牌参数校验(refresh_token)
- ``UserInfoSerializer``：用户信息输出(供前端展示与本地缓存)

字段契约与前端 ``Frontend/src/types/auth.ts`` 对应,改动需前后端同步。
"""

import unicodedata

from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import serializers

from account.models import User
from Backend.framework.api.error_codes import ErrorCode
from Backend.framework.api.schema import BaseEnvelopeSerializer


class UserInfoSerializer(serializers.ModelSerializer):
    """用户信息输出序列化器。

    对应前端 ``UserInfo`` 类型,登录/获取当前用户接口的 ``data.user`` 即此结构。
    """

    # 允许未绑定邮箱时返回空字符串 "",避免 OpenAPI 标注 format: email 导致契约校验冲突
    email = serializers.CharField(
        read_only=True, allow_blank=True, help_text="绑定邮箱（未绑定时为空字符串）"
    )
    roles = serializers.SerializerMethodField(help_text="当前用户拥有的角色列表(RBAC)")

    class Meta:
        model = User
        fields = ["id", "username", "email", "roles"]
        read_only_fields = fields

    def get_roles(self, obj: User) -> list[str]:
        return obj.roles


class RegisterSerializer(serializers.Serializer):
    """注册参数校验。

    前端注册表单提交 username / password1 / password2(可选 email),
    此处完成格式校验(复用模型 UnicodeUsernameValidator + NFKC 规范化)、
    用户名唯一性校验、两次密码一致性校验,
    以及 ``settings.AUTH_PASSWORD_VALIDATORS`` 中的密码规则
    (至少 8 位、不能过于常见、不能全为数字、不能与用户名过于相似)。
    """

    username = serializers.CharField(
        max_length=150,
        validators=[UnicodeUsernameValidator()],
        help_text="用户名",
    )
    email = serializers.EmailField(
        required=False,
        allow_blank=True,
        default="",
        help_text="可选:绑定邮箱(用于密码重置身份核验与通知)",
    )
    password1 = serializers.CharField(
        write_only=True, help_text="密码,至少 8 位,不能过于常见、全为数字或与用户名相似"
    )
    password2 = serializers.CharField(write_only=True, help_text="确认密码")

    def validate_username(self, value):
        """规范化用户名并校验唯一性。"""
        normalized = unicodedata.normalize("NFKC", value)
        if User.objects.filter(username=normalized).exists():
            raise serializers.ValidationError(
                "该用户名已被注册", code=ErrorCode.AUTH_USERNAME_TAKEN.value
            )
        return normalized

    def validate_email(self, value):
        return value.strip().lower()

    def validate(self, attrs):
        """两次密码一致性校验,再执行 Django 密码规则。"""
        if attrs["password1"] != attrs["password2"]:
            raise serializers.ValidationError(
                {"password2": ["两次输入的密码不一致"]},
                code=ErrorCode.AUTH_PASSWORD_MISMATCH.value,
            )
        candidate = User(username=attrs["username"], email=attrs.get("email", ""))
        try:
            # django-stubs 将 user 参数绑定到 AUTH_USER_MODEL。校验器读取业务用户的字段。
            validate_password(attrs["password1"], user=candidate)  # type: ignore[arg-type]
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                {"password1": list(exc.messages)},
                code=ErrorCode.AUTH_PASSWORD_POLICY_VIOLATION.value,
            ) from exc
        return attrs

    def create(self, validated_data):
        """通过 UserManager 创建用户,并优雅处理并发注册导致的唯一索引冲突。"""
        try:
            return User.objects.create_user(
                username=validated_data["username"],
                password=validated_data["password1"],
                email=validated_data.get("email", ""),
            )
        except IntegrityError as exc:
            raise serializers.ValidationError(
                {"username": ["该用户名已被注册"]}, code=ErrorCode.AUTH_USERNAME_TAKEN.value
            ) from exc


class LoginSerializer(serializers.Serializer):
    """登录参数校验(用户名 + 密码)。"""

    username = serializers.CharField(help_text="用户名")
    password = serializers.CharField(write_only=True, help_text="密码")


class RefreshTokenSerializer(serializers.Serializer):
    """刷新令牌参数校验。"""

    refresh_token = serializers.CharField(help_text="登录时返回的 refresh_token")


class ChangePasswordSerializer(serializers.Serializer):
    """修改密码参数校验(校验旧密码、两次新密码一致性与强密码规则)。"""

    old_password = serializers.CharField(write_only=True, help_text="原密码")
    new_password1 = serializers.CharField(write_only=True, help_text="新密码")
    new_password2 = serializers.CharField(write_only=True, help_text="确认新密码")

    def validate_old_password(self, value):
        user = self.context.get("user")
        if user is None or not user.check_password(value):
            raise serializers.ValidationError(
                "原密码不正确", code=ErrorCode.AUTH_OLD_PASSWORD_INVALID.value
            )
        return value

    def validate(self, attrs):
        if attrs["new_password1"] != attrs["new_password2"]:
            raise serializers.ValidationError(
                {"new_password2": ["两次输入的新密码不一致"]},
                code=ErrorCode.AUTH_PASSWORD_MISMATCH.value,
            )
        if attrs["old_password"] == attrs["new_password1"]:
            raise serializers.ValidationError(
                {"new_password1": ["新密码不能与原密码相同"]},
                code=ErrorCode.AUTH_PASSWORD_UNCHANGED.value,
            )
        user = self.context.get("user")
        try:
            validate_password(attrs["new_password1"], user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                {"new_password1": list(exc.messages)},
                code=ErrorCode.AUTH_PASSWORD_POLICY_VIOLATION.value,
            ) from exc
        return attrs


class AuthTokensSerializer(serializers.Serializer):
    """登录/注册/改密成功返回的令牌与用户信息结构(供 OpenAPI 契约生成)。"""

    access_token = serializers.CharField(help_text="短期访问令牌(JWT)")
    refresh_token = serializers.CharField(help_text="长期刷新令牌(JWT,一次性轮换)")
    expires_in = serializers.IntegerField(help_text="access_token 有效秒数")
    user = UserInfoSerializer(help_text="当前用户信息")


class RefreshTokenResultSerializer(serializers.Serializer):
    """刷新令牌接口返回的新令牌对结构(供 OpenAPI 契约生成)。"""

    access_token = serializers.CharField(help_text="新的访问令牌(JWT)")
    refresh_token = serializers.CharField(help_text="轮换后的新刷新令牌(JWT)")
    expires_in = serializers.IntegerField(help_text="access_token 有效秒数")


class AuthTokensEnvelopeSerializer(BaseEnvelopeSerializer):
    data = AuthTokensSerializer()  # type: ignore[assignment]


class RefreshTokenEnvelopeSerializer(BaseEnvelopeSerializer):
    data = RefreshTokenResultSerializer()  # type: ignore[assignment]


class UserInfoEnvelopeSerializer(BaseEnvelopeSerializer):
    data = UserInfoSerializer()  # type: ignore[assignment]


class EmptyEnvelopeSerializer(BaseEnvelopeSerializer):
    data = serializers.DictField(child=serializers.JSONField())  # type: ignore[assignment]


class LogoutSerializer(serializers.Serializer):
    """登出请求参数(默认仅退出当前设备;all_devices=True 退出全部设备)。"""

    all_devices = serializers.BooleanField(
        required=False, default=False, help_text="是否强制退出当前账号的全部已登录设备"
    )


class SessionItemSerializer(serializers.Serializer):
    """单个活跃设备会话摘要。"""

    sid = serializers.CharField(help_text="会话唯一标识")
    device = serializers.CharField(help_text="设备/User-Agent 摘要")
    ip = serializers.CharField(help_text="登录客户端 IP")
    created_at = serializers.CharField(help_text="会话创建时间(ISO-8601 UTC)")
    last_active_at = serializers.CharField(help_text="最近活跃时间(ISO-8601 UTC)")
    is_current = serializers.BooleanField(help_text="是否为当前请求的会话")


class SessionListEnvelopeSerializer(BaseEnvelopeSerializer):
    data = SessionItemSerializer(many=True)  # type: ignore[assignment]


class PasswordResetRequestSerializer(serializers.Serializer):
    """申请密码重置参数(须提供与账号绑定一致的邮箱,防止任意邮箱接管账号)。"""

    username = serializers.CharField(help_text="要重置密码的用户名")
    email = serializers.EmailField(help_text="与该账号绑定的邮箱地址")


class PasswordResetConfirmSerializer(serializers.Serializer):
    """确认密码重置参数(一次性重置令牌 + 新密码)。"""

    username = serializers.CharField(help_text="用户名")
    reset_token = serializers.CharField(write_only=True, help_text="一次性密码重置令牌")
    new_password1 = serializers.CharField(write_only=True, help_text="新密码")
    new_password2 = serializers.CharField(write_only=True, help_text="确认新密码")

    def validate(self, attrs):
        if attrs["new_password1"] != attrs["new_password2"]:
            raise serializers.ValidationError(
                {"new_password2": ["两次输入的新密码不一致"]},
                code=ErrorCode.AUTH_PASSWORD_MISMATCH.value,
            )
        normalized_username = unicodedata.normalize("NFKC", attrs["username"])
        candidate = User(username=normalized_username)
        try:
            validate_password(attrs["new_password1"], user=candidate)  # type: ignore[arg-type]
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                {"new_password1": list(exc.messages)},
                code=ErrorCode.AUTH_PASSWORD_POLICY_VIOLATION.value,
            ) from exc
        return attrs
