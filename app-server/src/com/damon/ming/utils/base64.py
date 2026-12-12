"""Base64 编码工具，用于在文本协议中承载二进制数据。"""

import base64 as _base64


def encode_base64(value: bytes) -> str:
    """将字节编码为 ASCII Base64 文本。"""
    return _base64.b64encode(value).decode("ascii")


def decode_base64(value: str) -> bytes:
    """将 Base64 文本解码为原始字节。"""
    return _base64.b64decode(value)


def encode_urlsafe_base64(value: bytes) -> str:
    """将字节编码为不带填充符的 URL-safe Base64 文本。"""
    return _base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def decode_urlsafe_base64(value: str) -> bytes:
    """补齐填充符并严格解码 Base64 文本，支持 URL-safe 字符。"""
    padded = value + "=" * (-len(value) % 4)
    return _base64.b64decode(padded, altchars=b"-_", validate=True)
