"""
账户相关序列化器。

包含:
- ``RegisterSerializer``：注册参数校验(username/password1/password2)
- ``LoginSerializer``：登录参数校验(username/password)
- ``RefreshTokenSerializer``：刷新令牌参数校验(refresh_token)
- ``UserInfoSerializer``：用户信息输出(供前端展示与本地缓存)

字段契约与前端 ``Frontend/src/types/auth.ts`` 对应,改动需前后端同步。
"""

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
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
    此处完成格式校验、用户名唯一性校验、两次密码一致性校验,
    以及 ``settings.AUTH_PASSWORD_VALIDATORS`` 中的密码规则
    (至少 8 位、不能过于常见、不能全为数字、不能与用户名过于相似)。
    """

    username = serializers.CharField(max_length=150, help_text="用户名")
    password1 = serializers.CharField(
        write_only=True, help_text="密码,至少 8 位,不能过于常见、全为数字或与用户名相似"
    )
    password2 = serializers.CharField(write_only=True, help_text="确认密码")

    def validate_username(self, value):
        """用户名唯一性校验。"""
        if User.objects.filter(username=value).exists():
            raise serializers.ValidationError("该用户名已被注册")
        return value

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
        """创建用户(使用 set_password 哈希密码)。"""
        user = User(username=validated_data["username"])
        user.set_password(validated_data["password1"])
        user.save()
        return user


class LoginSerializer(serializers.Serializer):
    """登录参数校验(用户名 + 密码)。"""

    username = serializers.CharField(help_text="用户名")
    password = serializers.CharField(write_only=True, help_text="密码")


class RefreshTokenSerializer(serializers.Serializer):
    """刷新令牌参数校验。"""

    refresh_token = serializers.CharField(help_text="登录时返回的 refresh_token")
