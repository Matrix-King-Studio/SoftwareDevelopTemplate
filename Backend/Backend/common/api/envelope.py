"""
统一响应结构的构建,以及 DRF 错误详情到字符串的展开。

本模块不依赖 DRF 视图模块:``EnvelopeJSONRenderer`` 会在 DRF 定义 APIView 时被导入,
若从 api.py / exception_handler.py 取这些函数会形成循环导入。

统一结构::

    {"code": <HTTP 状态码>, "message": "<提示>", "data": <数据>, "requestId": "<请求 ID>"}

错误响应的 data 固定为 ``{"detail": "<详细错误信息>"}``。
"""

from rest_framework.settings import api_settings

from Backend.common.logging.request_id import get_request_id

_FALLBACK_MESSAGE = "请求处理失败"


class Envelope(dict):
    """已是统一结构的响应体。``EnvelopeJSONRenderer`` 据此识别,不再二次包装。"""


def build_payload(code, message, data=None):
    """构建统一响应体,自动注入当前请求的 requestId。"""
    return Envelope(
        code=code,
        message=message,
        data={} if data is None else data,
        requestId=get_request_id(),
    )


def build_error_data(message, detail=None, extra=None):
    """构建错误响应的 data:``detail`` 始终为字符串,未提供时与 message 相同。

    Parameters
    ----------
    message : str
        错误提示,``detail`` 缺省时作为详细信息
    detail : str | None
        详细错误信息
    extra : dict | None
        需要额外返回的机器可读字段(如重试时间),与 ``detail`` 合并
    """
    data = dict(extra) if extra else {}
    data["detail"] = message if detail is None else str(detail)
    return data


def _iter_errors(detail, path=""):
    """深度优先展开 DRF 错误详情,逐条产出 ``(字段路径, 错误信息)``。

    例如 ``{"items": [{}, {"name": ["该字段是必填项。"]}]}`` 产出
    ``("items[1].name", "该字段是必填项。")``;``non_field_errors`` 不计入路径。
    """
    if isinstance(detail, dict):
        for key, value in detail.items():
            if key == api_settings.NON_FIELD_ERRORS_KEY:
                child = path
            elif isinstance(key, int):  # ListField 子项错误以下标为键
                child = f"{path}[{key}]"
            else:
                child = f"{path}.{key}" if path else str(key)
            yield from _iter_errors(value, child)
    elif isinstance(detail, list):
        for index, item in enumerate(detail):
            if isinstance(item, dict | list):
                yield from _iter_errors(item, f"{path}[{index}]")
            else:
                yield path, str(item)
    else:
        yield path, str(detail)


def flatten_errors(detail):
    """把 DRF 错误详情展开为 ``["字段路径: 错误信息", ...]``,无路径的错误不带前缀。"""
    return [f"{path}: {message}" if path else message for path, message in _iter_errors(detail)]


def build_error_envelope(status_code, raw, *, unwrap_detail=True):
    """把 DRF 风格的错误详情转换为统一错误结构:message 取第一条,detail 列出全部。

    ``unwrap_detail``:非校验错误被 DRF 包成 ``{"detail": "..."}``,取出内部值,避免出现
    ``detail: `` 前缀;校验错误应传 False,保留名为 detail 的字段前缀。
    """
    if unwrap_detail and isinstance(raw, dict) and set(raw) == {"detail"}:
        raw = raw["detail"]
    messages = flatten_errors(raw) or [_FALLBACK_MESSAGE]
    return build_payload(
        status_code, messages[0], build_error_data(messages[0], "; ".join(messages))
    )
