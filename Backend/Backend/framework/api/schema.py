"""统一响应的 OpenAPI 序列化器。"""

from rest_framework import serializers

from Backend.framework.api.error_codes import ERROR_CODE_CHOICES


class BaseEnvelopeSerializer(serializers.Serializer):
    code = serializers.IntegerField(help_text="与 HTTP 状态码对齐")
    message = serializers.CharField(help_text="可直接展示的提示文案")
    requestId = serializers.CharField(help_text="请求全链路追踪 ID")


class ApiErrorInfoSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=ERROR_CODE_CHOICES, help_text="已登记的业务错误码")
    detail = serializers.CharField(help_text="完整错误描述")
    fieldErrors = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()),
        required=False,
        help_text="按请求字段路径归类的校验错误",
    )


class ErrorEnvelopeSerializer(BaseEnvelopeSerializer):
    data = serializers.DictField(  # type: ignore[assignment]
        child=serializers.JSONField(), help_text="附加业务数据，缺省为空对象"
    )
    error = ApiErrorInfoSerializer()


def api_responses(success, *error_statuses: int):
    """记录接口主要错误状态及统一的错误体。"""
    return {
        200: success,
        **dict.fromkeys(error_statuses, ErrorEnvelopeSerializer),
        "default": ErrorEnvelopeSerializer,
    }
