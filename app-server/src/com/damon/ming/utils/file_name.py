# app-server/src/com/damon/ming/utils/file_name.py
"""通用文件名片段处理，不决定业务默认名称。"""

import re

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename_component(value: str) -> str:
    """替换非法字符并去掉首尾空格和点；不保证处理系统保留名称。"""
    return _INVALID_FILENAME_CHARS.sub("_", value).strip(" .")
