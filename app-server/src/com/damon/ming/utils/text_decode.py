# app-server/src/com/damon/ming/utils/text_decode.py
"""文本文件编码解码工具：UTF-8（含 BOM）→ GB18030 回退。

GB18030 是 GBK 的超集，覆盖中文 Windows 环境常见编码。
"""

import codecs

TEXT_ENCODINGS = ("utf-8-sig", "gb18030")


def decode_text(data: bytes) -> str:
    """按 UTF-8 → GB18030 顺序解码文本字节；全部失败时抛 ValueError。"""
    for encoding in TEXT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("文本文件编码无效（支持 UTF-8 / GB18030）")


def detect_text_encoding(data: bytes) -> str:
    """探测文本字节的编码名称，供需要 encoding 参数的解析器使用。

    data 可以是文件前缀样本；使用增量解码器（final=False）避免样本
    截断多字节字符导致误判。无法判定时返回 utf-8-sig，由后续解析报错。
    """
    for encoding in TEXT_ENCODINGS:
        try:
            codecs.getincrementaldecoder(encoding)(errors="strict").decode(
                data, final=False
            )
            return encoding
        except UnicodeDecodeError:
            continue
    return TEXT_ENCODINGS[0]
