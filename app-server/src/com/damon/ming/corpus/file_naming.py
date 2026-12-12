# app-server/src/com/damon/ming/corpus/file_naming.py
"""知识库文件及提取图片的命名规则；不执行文件系统操作。"""

import re
from pathlib import Path

_USER_DIRECTORY = re.compile(r"\d+-.+")
_UPLOAD_PREFIX = re.compile(r"^[0-9a-f]{32}_")
_UPLOAD_PREFIX_IGNORE_CASE = re.compile(r"^[0-9a-fA-F]{32}_")
_SOURCE_NAME_CHARS = re.compile(r"[^\w.-]+", re.UNICODE)
_IMAGE_DIRECTORY = re.compile(r"(.+)_([0-9a-f]{8})")
_GENERATED_IMAGE = re.compile(r"(?:page|paragraph|slide)\d+_img\d+\.[a-z0-9]+")


def is_user_directory(name: str) -> bool:
    """识别 user_id-user_name 格式的目录名。"""
    return _USER_DIRECTORY.fullmatch(name) is not None


def strip_upload_prefix(name: str, *, ignore_case: bool) -> str:
    """剥除上传文件的 32 位十六进制 ID 前缀，保留调用方的大小写规则。"""
    pattern = _UPLOAD_PREFIX_IGNORE_CASE if ignore_case else _UPLOAD_PREFIX
    return pattern.sub("", name)


def image_source_name(source_path: str | Path) -> str:
    """提取图片生成和孤儿清理共用的来源文档名称。"""
    stem = strip_upload_prefix(Path(source_path).stem, ignore_case=True)
    return _SOURCE_NAME_CHARS.sub("_", stem).strip("._") or "document"


def image_source_directory_name(source_path: str | Path, source_sha256: str) -> str:
    """构造 来源名称_SHA前8位 的图片目录名。"""
    return f"{image_source_name(source_path)}_{source_sha256[:8].lower()}"


def parse_image_source_directory(name: str) -> tuple[str, str] | None:
    """识别图片目录并返回来源名称和短 SHA；不匹配则返回 None。"""
    match = _IMAGE_DIRECTORY.fullmatch(name)
    return (match.group(1), match.group(2)) if match else None


def normalize_image_extension(extension: str) -> str:
    """规范图片扩展名，统一 JPEG 别名。"""
    normalized = re.sub(r"[^a-z0-9]", "", extension.lower()) or "bin"
    return "jpeg" if normalized in {"jpg", "jpe", "jpeg"} else normalized


def embedded_image_name(
    position_name: str, position_number: int, image_number: int, extension: str
) -> str:
    """构造文档内嵌图片名；extension 为已规范化的扩展名。"""
    return f"{position_name}{position_number}_img{image_number}.{extension}"


def is_generated_image_name(name: str) -> bool:
    """识别可清理的 page/paragraph/slide 内嵌图片文件名。"""
    return _GENERATED_IMAGE.fullmatch(name) is not None
