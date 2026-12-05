"""
统一结构渲染器。

``EnvelopeJSONRenderer`` 是项目唯一的 DRF 渲染器(settings ``DEFAULT_RENDERER_CLASSES``),
只输出 JSON,不提供 DRF 可浏览 API 页面:

- 已是统一结构的响应(``success_response`` / ``error_response`` / 全局异常处理器生成)原样输出
- 视图直接返回 ``Response(data)`` 时(DRF 通用视图、ViewSet、分页的 get_paginated_response)
  补成 ``{"code", "message", "data", "requestId"}``:2xx 的 message 为 ``"success"``;
  4xx/5xx 按全局错误规则生成 message 与 ``data.detail``
- 204、304 按 HTTP 规范不能带响应体,不加包装
"""

from rest_framework.renderers import JSONRenderer

from Backend.common.api.envelope import Envelope, build_error_envelope, build_payload

_NO_BODY_STATUS = frozenset({204, 304})


class EnvelopeJSONRenderer(JSONRenderer):
    """为未包装的响应补上统一结构后再输出 JSON。"""

    def render(self, data, accepted_media_type=None, renderer_context=None):
        response = (renderer_context or {}).get("response")
        if response is not None and not isinstance(data, Envelope):
            status_code = response.status_code
            if status_code >= 400:
                data = build_error_envelope(status_code, data)
            elif not (data is None and status_code in _NO_BODY_STATUS):
                data = build_payload(status_code, "success", data)
        return super().render(data, accepted_media_type, renderer_context)
