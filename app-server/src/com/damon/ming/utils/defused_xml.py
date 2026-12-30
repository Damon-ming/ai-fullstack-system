# app-server/src/com/damon/ming/utils/defused_xml.py
"""lxml 的防 XML 攻击解析入口（Bandit B320 合规）。

defusedxml.lxml 返回的仍是真实 lxml 元素，QName/iter/iterancestors
等 lxml API 全部可用；模块本身已 deprecated，这里集中抑制警告。
"""

import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    from defusedxml.lxml import fromstring as _defused_fromstring


def parse_xml(blob: bytes | str):
    """用 defusedxml.lxml 解析 XML，返回 lxml 元素。"""
    return _defused_fromstring(blob)
