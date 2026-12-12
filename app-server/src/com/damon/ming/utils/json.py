# app-server/src/com/damon/ming/utils/json.py
"""JSON 序列化工具；调用方显式指定字符转义和紧凑格式。"""

import json as _json


def to_json(value: object, *, ensure_ascii: bool, compact: bool) -> str:
    """序列化为 JSON 文本，保留输入键顺序；不支持的类型直接抛出异常。"""
    separators = (",", ":") if compact else (", ", ": ")
    return _json.dumps(value, ensure_ascii=ensure_ascii, separators=separators)


def to_json_bytes(value: object, *, ensure_ascii: bool, compact: bool) -> bytes:
    """序列化为 UTF-8 编码的 JSON 字节。"""
    return to_json(value, ensure_ascii=ensure_ascii, compact=compact).encode("utf-8")
