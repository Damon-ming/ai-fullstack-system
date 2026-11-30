"""Base64 编码工具，用于在文本协议中承载二进制数据。"""

import base64 as _base64


def encode_base64(value: bytes) -> str:
    """将字节编码为 ASCII Base64 文本。"""
    return _base64.b64encode(value).decode("ascii")


def decode_base64(value: str) -> bytes:
    """将 Base64 文本解码为原始字节。"""
    return _base64.b64decode(value)
