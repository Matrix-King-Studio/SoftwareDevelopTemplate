"""
文件上传安全校验工具。

防护要点:
1. 限制文件体积上限,防止内存/磁盘 DoS
2. 后缀名白名单校验,禁止可执行脚本或 HTML/SVG 等高危扩展名
3. 文件头部魔数(Magic Bytes)校验,防止攻击者把木马/HTML 改后缀为 ``.png``/``.jpg`` 绕过
4. 生成按日期分片 + UUID 的安全存储路径,彻底杜绝路径穿越(``../``)与文件名碰撞
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from rest_framework.exceptions import ValidationError

# 每种标准格式对应的魔数校验函数
_MAGIC_VALIDATORS: dict[str, tuple[bytes, ...]] = {
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "gif": (b"GIF87a", b"GIF89a"),
    "pdf": (b"%PDF-",),
    "zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    "docx": (b"PK\x03\x04",),
    "xlsx": (b"PK\x03\x04",),
    "pptx": (b"PK\x03\x04",),
}

DEFAULT_ALLOWED_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "gif", "webp", "pdf"})
_SAFE_DIR_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_-]{0,63}$")


def detect_magic_type(header: bytes) -> str | None:
    """根据文件头字节识别常见真实文件类型,无法识别返回 None。"""
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"
    for ext, signatures in _MAGIC_VALIDATORS.items():
        if any(header.startswith(sig) for sig in signatures):
            return ext
    return None


def _matches_extension_magic(ext: str, header: bytes) -> bool:
    if ext == "webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    signatures = _MAGIC_VALIDATORS.get(ext)
    if signatures is None:
        return True
    return any(header.startswith(sig) for sig in signatures)


def validate_uploaded_file(
    uploaded_file: Any,
    *,
    allowed_extensions: Iterable[str] = DEFAULT_ALLOWED_EXTENSIONS,
    max_size_bytes: int = 10 * 1024 * 1024,
    check_magic: bool = True,
) -> str:
    """校验上传文件并返回规范化后的小写后缀名(不含点)。

    校验不通过统一抛出 DRF ``ValidationError``,由全局异常处理器转为标准 400 响应。
    """
    if uploaded_file is None:
        raise ValidationError("上传文件不能为空")

    raw_name = getattr(uploaded_file, "name", "") or ""
    filename = os.path.basename(raw_name).strip()
    if not filename or "." not in filename:
        raise ValidationError("文件名无效或缺少扩展名")

    ext = Path(filename).suffix.lstrip(".").lower()
    allowed = {item.lstrip(".").lower() for item in allowed_extensions}
    if ext not in allowed:
        raise ValidationError(f"不支持的文件类型 .{ext}，仅允许: {', '.join(sorted(allowed))}")

    size = getattr(uploaded_file, "size", None)
    if size is None or size <= 0:
        raise ValidationError("上传文件内容不能为空")
    if size > max_size_bytes:
        max_mb = max_size_bytes / (1024 * 1024)
        raise ValidationError(f"文件大小超过上限（最大 {max_mb:.1f} MB）")

    if check_magic:
        pos = uploaded_file.tell() if hasattr(uploaded_file, "tell") else None
        try:
            header = uploaded_file.read(16)
        finally:
            if pos is not None and hasattr(uploaded_file, "seek"):
                uploaded_file.seek(pos)
        if not isinstance(header, bytes) or not _matches_extension_magic(ext, header):
            raise ValidationError("文件内容与扩展名不匹配，疑似非法文件")

    return ext


def build_safe_upload_path(category: str, extension: str) -> str:
    """生成隔离存储相对路径: ``<category>/<YYYY>/<MM>/<uuid>.<ext>``。"""
    cleaned_category = category.strip("/")
    if not _SAFE_DIR_PATTERN.fullmatch(cleaned_category) or ".." in cleaned_category.split("/"):
        raise ValueError(f"非法的上传分类目录: {category!r}")
    cleaned_ext = extension.lstrip(".").lower()
    if not re.fullmatch(r"[a-z0-9]{1,16}", cleaned_ext):
        raise ValueError(f"非法的扩展名: {extension!r}")

    now_utc = datetime.now(timezone.utc)
    return f"{cleaned_category}/{now_utc:%Y/%m}/{uuid4().hex}.{cleaned_ext}"
