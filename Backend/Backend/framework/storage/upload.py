"""
文件上传安全校验工具。

防护要点:
1. 限制文件体积上限,防止内存/磁盘 DoS
2. 后缀名白名单校验,禁止可执行脚本或 HTML/SVG 等高危扩展名
3. 文件头部魔数(Magic Bytes) **Fail-closed** 校验(未知后缀一律拒绝,避免配置失误放行 SVG/HTML)
4. 针对 ZIP / Office 文档进行 ZIP Slip(路径穿越 ``..``)、ZIP Bomb(解压体积与压缩比上限)与
   OOXML 结构校验;针对图片进行基础多态脚本特征(``<script``/``<svg``)拦截
5. 生成按日期分片 + UUID 的安全存储路径,彻底杜绝路径穿越与文件名碰撞
"""

from __future__ import annotations

import io
import os
import re
import zipfile
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from rest_framework.exceptions import ValidationError

from Backend.framework.api.error_codes import ErrorCode

# 每种标准格式对应的魔数签名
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

_IMAGE_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "gif", "webp"})
_OOXML_REQUIRED_ENTRIES: dict[str, str] = {
    "docx": "word/",
    "xlsx": "xl/",
    "pptx": "ppt/",
}
_ARCHIVE_EXTENSIONS = frozenset({"zip", "docx", "xlsx", "pptx"})
_POLYGLOT_MARKERS = (b"<script", b"<svg", b"javascript:", b"<!doctype html", b"<html")

DEFAULT_ALLOWED_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "gif", "webp", "pdf"})
_SAFE_DIR_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_-]{0,63}$")
_MAX_ARCHIVE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
_MAX_ARCHIVE_RATIO = 100.0
_MAX_ARCHIVE_ENTRIES = 2000


class _FileValidationError(ValidationError):
    default_code = ErrorCode.FILE_VALIDATION_ERROR.value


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
        # Fail-closed: 未注册魔数校验器的扩展名默认拒绝,防止业务误放开 svg/html 等高危格式
        return False
    return any(header.startswith(sig) for sig in signatures)


def _validate_archive_structure(ext: str, content: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ARCHIVE_ENTRIES:
                raise _FileValidationError("压缩包内文件数量过多")
            total_uncompressed = 0
            names: list[str] = []
            for info in infos:
                name = info.filename
                names.append(name)
                normalized = name.replace("\\", "/")
                if normalized.startswith("/") or ".." in normalized.split("/"):
                    raise _FileValidationError("压缩包包含非法路径条目")
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                    raise _FileValidationError("压缩包解压体积超过安全上限")
                if (
                    info.compress_size > 0
                    and (info.file_size / info.compress_size) > _MAX_ARCHIVE_RATIO
                ):
                    raise _FileValidationError("压缩包压缩比异常，疑似压缩炸弹")

            if ext in _OOXML_REQUIRED_ENTRIES:
                required_prefix = _OOXML_REQUIRED_ENTRIES[ext]
                if "[Content_Types].xml" not in names or not any(
                    item.startswith(required_prefix) for item in names
                ):
                    raise _FileValidationError("文档内部结构与扩展名不匹配")
    except zipfile.BadZipFile as exc:
        raise _FileValidationError("压缩包或办公文档结构已损坏") from exc


def _validate_polyglot_markers(sample: bytes) -> None:
    lowered = sample.lower()
    if any(marker in lowered for marker in _POLYGLOT_MARKERS):
        raise _FileValidationError("文件内容包含高危脚本特征，已拒绝上传")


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
        raise _FileValidationError("上传文件不能为空", code=ErrorCode.FILE_REQUIRED.value)

    raw_name = getattr(uploaded_file, "name", "") or ""
    filename = os.path.basename(raw_name).strip()
    if not filename or "." not in filename:
        raise _FileValidationError("文件名无效或缺少扩展名")

    ext = Path(filename).suffix.lstrip(".").lower()
    allowed = {item.lstrip(".").lower() for item in allowed_extensions}
    if ext not in allowed:
        raise _FileValidationError(
            f"不支持的文件类型 .{ext}，仅允许: {', '.join(sorted(allowed))}",
            code=ErrorCode.FILE_TYPE_NOT_ALLOWED.value,
        )

    size = getattr(uploaded_file, "size", None)
    if size is None or size <= 0:
        raise _FileValidationError("上传文件内容不能为空", code=ErrorCode.FILE_EMPTY.value)
    if size > max_size_bytes:
        max_mb = max_size_bytes / (1024 * 1024)
        raise _FileValidationError(
            f"文件大小超过上限（最大 {max_mb:.1f} MB）", code=ErrorCode.FILE_TOO_LARGE.value
        )

    if check_magic:
        pos = uploaded_file.tell() if hasattr(uploaded_file, "tell") else None
        try:
            if hasattr(uploaded_file, "seek"):
                uploaded_file.seek(0)
            header = uploaded_file.read(16)
            if not isinstance(header, bytes) or not _matches_extension_magic(ext, header):
                raise _FileValidationError("文件内容与扩展名不匹配，疑似非法文件")

            if ext in _IMAGE_EXTENSIONS:
                tail = uploaded_file.read(64 * 1024)
                if isinstance(tail, bytes):
                    _validate_polyglot_markers(header + tail)
            elif ext in _ARCHIVE_EXTENSIONS:
                rest = uploaded_file.read()
                if isinstance(rest, bytes):
                    _validate_archive_structure(ext, header + rest)
        finally:
            if pos is not None and hasattr(uploaded_file, "seek"):
                uploaded_file.seek(pos)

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
