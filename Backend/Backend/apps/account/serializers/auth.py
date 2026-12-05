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


class UserInfoSerializer(serializers.ModelSerializer):
    """用户信息输出序列化器。

    对应前端 ``UserInfo`` 类型,登录/获取当前用户接口的 ``data.user`` 即此结构。
    """

    class Meta:
        model = User
        fields = ["id", "username"]
        read_only_fields = fields


class RegisterSerializer(serializers.Serializer):
    """注册参数校验。

    前端注册表单提交 username / password1 / password2,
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
    password1 = serializers.CharField(
        write_only=True, help_text="密码,至少 8 位,不能过于常见、全为数字或与用户名相似"
    )
    password2 = serializers.CharField(write_only=True, help_text="确认密码")

    def validate_username(self, value):
        """规范化用户名并校验唯一性。"""
        normalized = unicodedata.normalize("NFKC", value)
        if User.objects.filter(username=normalized).exists():
            raise serializers.ValidationError("该用户名已被注册")
        return normalized

    def validate(self, attrs):
        """两次密码一致性校验,再执行 Django 密码规则。"""
        if attrs["password1"] != attrs["password2"]:
            raise serializers.ValidationError("两次输入的密码不一致")
        candidate = User(username=attrs["username"])
        try:
            # django-stubs 将 user 参数绑定到 AUTH_USER_MODEL。校验器读取业务用户的字段。
            validate_password(attrs["password1"], user=candidate)  # type: ignore[arg-type]
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password1": list(exc.messages)}) from exc
        return attrs

    def create(self, validated_data):
        """通过 UserManager 创建用户,并优雅处理并发注册导致的唯一索引冲突。"""
        try:
            return User.objects.create_user(
                username=validated_data["username"],
                password=validated_data["password1"],
            )
        except IntegrityError as exc:
            raise serializers.ValidationError({"username": ["该用户名已被注册"]}) from exc


class LoginSerializer(serializers.Serializer):
    """登录参数校验(用户名 + 密码)。"""

    username = serializers.CharField(help_text="用户名")
    password = serializers.CharField(write_only=True, help_text="密码")


class RefreshTokenSerializer(serializers.Serializer):
    """刷新令牌参数校验。"""

    refresh_token = serializers.CharField(help_text="登录时返回的 refresh_token")
