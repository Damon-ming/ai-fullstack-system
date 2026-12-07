"""生成 URL 安全随机 token。"""

import secrets


def generate_urlsafe_token(nbytes: int) -> str:
    """按指定随机字节数生成 URL 安全 token。"""
    if type(nbytes) is not int or nbytes <= 0:
        raise ValueError("token 随机字节数必须是正整数")
    return secrets.token_urlsafe(nbytes)
