"""
DRF 统一响应构建与视图基类。

所有业务视图统一继承 ``StandardAPIView``(禁止直接继承 ``APIView``),
以获得统一响应格式、分页能力与便捷方法。

统一响应格式::

    {
        "code": <HTTP 状态码>,
        "message": "<提示信息>",
        "data": <业务数据>,
        "requestId": "<本次请求唯一 ID>"
    }

错误响应的 ``data`` 固定为 ``{"detail": "<详细错误信息字符串>"}``:
``message`` 是可直接展示给用户的一句话提示,``data.detail`` 是完整的错误描述
(例如全部字段校验错误),两者都是字符串,前端无需解析 DRF 默认的嵌套错误结构。

``requestId`` 由 ``RequestLogMiddleware`` 在请求入口写入 contextvars,
此处构建响应时自动读取注入,实现前后端日志链路关联,无需各视图手动传递。
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Model
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from Backend.common.api.envelope import build_error_data, build_payload
from Backend.common.api.error_codes import ErrorCode, normalize_error_code
from Backend.common.api.pagination import StandardPageNumberPagination

# ═══════════════════════════════════════════════════════════════════════════════
# 统一响应构建工具(结构构建见 Backend/common/api/envelope.py)
# ═══════════════════════════════════════════════════════════════════════════════


def success_response(data=None, message="success", status_code=200):
    """构建统一成功响应。

    Parameters
    ----------
    data : dict | list | None
        业务数据,为 None 时填充空字典 ``{}``
    message : str
        提示信息,默认 ``"success"``
    status_code : int
        HTTP 状态码,默认 ``200``

    Returns
    -------
    Response
        ``{"code", "message", "data", "requestId"}`` 格式响应
    """
    return Response(build_payload(status_code, message, data), status=status_code)


def error_response(
    message,
    status_code=400,
    data=None,
    detail=None,
    *,
    error_code: str | ErrorCode | None = None,
):
    """构建统一错误响应。

    参数顺序与旧版 ``error_response(message, status_code, data)`` 兼容,
    ``detail`` 在第四位,``error_code`` 以关键字传入(缺省按状态码推导默认业务码)。

    Returns
    -------
    Response
        ``{"code", "errorCode", "message", "data": {"detail", ...}, "requestId"}`` 格式响应
    """
    resolved_code = normalize_error_code(error_code, status_code)
    payload = build_payload(
        status_code,
        message,
        build_error_data(message, detail, data),
        error_code=resolved_code,
    )
    return Response(payload, status=status_code)


# ═══════════════════════════════════════════════════════════════════════════════
# 可复用序列化器校验工具
# ═══════════════════════════════════════════════════════════════════════════════


def make_fk_validator(queryset, label, *, allow_null=False):
    """生成 FK 存在性校验方法,可直接赋值为 Serializer 的 ``validate_<field>``。"""

    def validator(self, value):
        if allow_null and value is None:
            return value
        if not queryset.filter(id=value).exists():
            raise serializers.ValidationError(f"{label}不存在")
        return value

    return validator


# ═══════════════════════════════════════════════════════════════════════════════
# 统一视图基类
# ═══════════════════════════════════════════════════════════════════════════════


class StandardAPIView(APIView):
    """项目统一视图基类,为所有接口提供标准化响应与分页能力。

    便捷方法:
    - ``self.success()``：构建统一成功响应
    - ``self.error()``：构建统一错误响应
    - ``self.paginate()``：对查询集执行分页并序列化
    - ``self.get_object_or_404()``：按主键取对象,不存在时抛出 404
    - ``self.update_instance()``：将校验数据批量赋值到模型实例(部分更新)

    业务视图应通过这些便捷方法返回统一结构,避免各接口自行拼接响应体。
    直接返回 ``Response(data)`` 的视图(含 DRF 通用视图、ViewSet)由
    ``EnvelopeJSONRenderer`` 补成统一结构,message 为 ``"success"``。
    """

    pagination_class = StandardPageNumberPagination

    def success(self, data=None, message="success", status_code=200):
        """返回统一成功响应。"""
        return success_response(data=data, message=message, status_code=status_code)

    def error(
        self,
        message,
        status_code=400,
        data=None,
        detail=None,
        *,
        error_code: str | ErrorCode | None = None,
    ):
        """返回统一错误响应,``data.detail`` 缺省与 message 相同。"""
        return error_response(message, status_code, data, detail, error_code=error_code)

    def get_object_or_404(self, model_or_qs, pk, label="资源"):
        """按主键查找记录,不存在时抛出 ``NotFound``,由全局异常处理器返回 404。

        Parameters
        ----------
        model_or_qs : type[Model] | QuerySet
            模型类,或附加了过滤条件的查询集(例如只查当前用户的数据)
        pk : Any
            主键值;类型不合法(如整数主键传入 ``"abc"``)也按不存在处理
        label : str
            资源名称,错误提示为 ``"<label>不存在"``
        """
        if isinstance(model_or_qs, type) and issubclass(model_or_qs, Model):
            queryset = model_or_qs._default_manager.all()
        else:
            queryset = model_or_qs
        try:
            obj = queryset.filter(pk=pk).first()
        except (ValueError, TypeError, DjangoValidationError):
            obj = None
        if obj is None:
            raise NotFound(f"{label}不存在")
        return obj

    def paginate(self, request, queryset, serializer_class, context=None):
        """对查询集执行统一分页并序列化。

        Returns
        -------
        Response
            统一格式响应,data 结构为 ``{"count", "page", "page_size", "results"}``
        """
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        serializer = serializer_class(page, many=True, context=context or {"request": request})
        return self.success(paginator.get_paginated_data(serializer.data))

    @staticmethod
    def update_instance(instance, validated_data, fields):
        """将序列化器校验后的数据批量赋值到模型实例(仅赋值出现的字段)。

        **不自动调用 save()**,调用方在赋值后自行保存,
        以便保存前做额外处理(如密码哈希)。
        """
        for field in fields:
            if field in validated_data:
                setattr(instance, field, validated_data[field])
