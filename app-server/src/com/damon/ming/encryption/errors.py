# app-server/src/com/damon/ming/encryption/errors.py
"""加密原语抛出的技术异常。"""


class EncryptionPrimitiveError(Exception):
    """加密原语无法完成操作。"""
