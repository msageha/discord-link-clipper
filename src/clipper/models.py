from datetime import date
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field

# Obsidian のタグに使える形 (https://help.obsidian.md/tags): 空白と、_ - / を除く ASCII の記号を含まず、
# 数字以外の文字を 1 つ以上含む。claude が JSON Schema として解釈できる構文だけで書く。
_OBSIDIAN_TAG_PATTERN = (
    r"^[^\s!-,.:-@\[-^`{-~]*[^\s!-,.:-@\[-^`{-~0-9][^\s!-,.:-@\[-^`{-~]*$"
)


class Source(StrEnum):
    """リンク先の種類。"""

    X = "x"
    TIKTOK = "tiktok"
    ARTICLE = "article"


class Content(BaseModel, frozen=True):
    """リンク先から取り出した内容。"""

    source: Source = Field(description="リンク先の種類")
    url: str = Field(description="同じ内容を指す正規の URL。ノートの重複の判定に使う")
    title: str = Field(description="リンク先が持つタイトル。無ければ空")
    author: str = Field(description="投稿者・著者。分からなければ空")
    published: date | None = Field(description="公開日。分からなければ None")
    body: str = Field(description="本文 (投稿の文章・動画の説明文・記事の本文)")
    transcript: str = Field(description="動画の音声の文字起こし。動画でなければ空")
    images: list[str] = Field(description="ノートに埋め込む画像の URL")


class Summary(BaseModel):
    """リンク先の内容の要約。"""

    title: str = Field(
        max_length=80,
        description="内容が分かる日本語のタイトル。ノートのファイル名にも使う",
    )
    summary: str = Field(
        max_length=600,
        description="何についての内容で、要点は何かを 2〜4 文で述べた日本語の要約",
    )
    key_points: list[str] = Field(
        max_length=5,
        description="あとで読み返すときに役立つ具体的な要点 (日本語、1 項目 1 文)",
    )
    tags: list[Annotated[str, Field(pattern=_OBSIDIAN_TAG_PATTERN)]] = Field(
        min_length=1,
        max_length=5,
        description="内容の分野・技術・話題を表すタグ (文字・数字・_・-・/ だけで、数字だけにしない)。投稿先のサービス名 (X・TikTok など) はタグにしない。既存のタグに同じ意味のものがあれば、その表記を使う",
    )
