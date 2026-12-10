class ClipError(Exception):
    """リンクの取り込みに失敗した。"""


class ExtractError(ClipError):
    """リンク先から内容を取り出せなかった。"""


class SummarizeError(ClipError):
    """内容を要約できなかった。"""
