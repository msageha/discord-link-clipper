import logging
import re
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import yaml

from clipper.models import Content, Summary

logger = logging.getLogger(__name__)

# ファイル名に使えない文字、表示されない制御文字 (C0・DEL・C1)、Obsidian のリンクの記法と衝突する文字。
_FILENAME_UNSAFE = re.compile(r'[\\/:*?"<>|#^\[\]\s\x00-\x1f\x7f-\x9f]+')
_MAX_FILENAME_TITLE_CHARS = 80
# 外部の文章と LLM の出力に含まれる Markdown・Obsidian の記法 (画像の埋め込み・HTML・#タグ・コメント・数式など)。
# そのまま書くと、ノートを開いたときに外部の画像を読み込んだり、vault のタグが増えたりする。
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]{}<>#!|~=$%^&])")
_EMBEDDABLE_IMAGE_URL = re.compile(r"^https?://[^\s<>]+$")
_FRONTMATTER_DELIMITER = "---\n"


class NotesIndex(NamedTuple):
    """保存先にある既存のノートの情報。"""

    paths_by_url: dict[str, Path]
    tags: set[str]


def scan_notes(notes_dir: Path) -> NotesIndex:
    """保存先の既存のノートから、URL ごとのパスと使われているタグを集める。"""
    paths_by_url: dict[str, Path] = {}
    tags: set[str] = set()
    for path in sorted(notes_dir.glob("*.md")):
        try:
            frontmatter = _read_frontmatter(path)
        except FileNotFoundError:
            # iCloud の同期や Obsidian での整理で、一覧を取った後に移動・削除されたノート。
            continue
        except yaml.YAMLError, ValueError:
            # 手で編集されたノートの frontmatter が壊れていても、ほかのリンクの取り込みは止めない。
            # そのノートは重複の判定とタグの候補から外れるだけになる。ValueError は、UTF-8 でないファイル
            # (UnicodeDecodeError) と、存在しない日付 (2026-02-31 など) を YAML が日付に変換するときに起きる。
            logger.warning("Skipping note with unreadable frontmatter: %s", path.name)
            continue
        if isinstance(url := frontmatter.get("url"), str):
            paths_by_url[url] = path
        if isinstance(note_tags := frontmatter.get("tags"), list):
            tags.update(str(tag) for tag in note_tags)
    return NotesIndex(paths_by_url=paths_by_url, tags=tags)


def _read_frontmatter(path: Path) -> dict[object, object]:
    """ノートの frontmatter を読む。本文は読まない。frontmatter が無ければ空の dict を返す。"""
    with path.open(encoding="utf-8") as file:
        if file.readline() != _FRONTMATTER_DELIMITER:
            return {}
        lines: list[str] = []
        for line in file:
            if line == _FRONTMATTER_DELIMITER:
                frontmatter = yaml.safe_load("".join(lines))
                return frontmatter if isinstance(frontmatter, dict) else {}
            lines.append(line)
    return {}


def write_note(
    notes_dir: Path,
    *,
    content: Content,
    summary: Summary,
    clipped_at: datetime,
    discord_url: str,
    existing_path: Path | None,
) -> Path:
    """ノートを書き、そのパスを返す。existing_path があればそのノートを置き換える。"""
    # ファイル名の日付と frontmatter の日時を、どちらも Mac のローカル時刻で表す。
    clipped_at = clipped_at.astimezone()
    path = existing_path or _new_note_path(
        notes_dir, clipped_at=clipped_at, title=summary.title
    )
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(
        _render_note(
            content=content,
            summary=summary,
            clipped_at=clipped_at,
            discord_url=discord_url,
        ),
        encoding="utf-8",
    )
    tmp_path.replace(path)
    return path


def _new_note_path(notes_dir: Path, *, clipped_at: datetime, title: str) -> Path:
    safe_title = (
        _FILENAME_UNSAFE.sub(" ", title).strip(" .")[:_MAX_FILENAME_TITLE_CHARS].strip()
    )
    stem = f"{clipped_at:%Y-%m-%d} {safe_title}".strip()
    path = notes_dir / f"{stem}.md"
    suffix = 2
    while path.exists():
        path = notes_dir / f"{stem} ({suffix}).md"
        suffix += 1
    return path


def _render_note(
    *, content: Content, summary: Summary, clipped_at: datetime, discord_url: str
) -> str:
    frontmatter = yaml.safe_dump(
        {
            "title": summary.title,
            "source": str(content.source),
            "url": content.url,
            "author": content.author,
            "published": content.published,
            "clipped": clipped_at.replace(tzinfo=None).isoformat(timespec="minutes"),
            "discord": discord_url,
            "tags": summary.tags,
        },
        allow_unicode=True,
        sort_keys=False,
    )
    images = "".join(
        f"![](<{url}>)\n" for url in content.images if _EMBEDDABLE_IMAGE_URL.match(url)
    )
    key_points = "".join(
        # 改行を含む項目はリストから外れるので、1 行にまとめる。
        f"- {_escape_markdown(' '.join(point.split()))}\n"
        for point in summary.key_points
    )
    original = _quote_callout("本文", content.body) + _quote_callout(
        "文字起こし", content.transcript
    )
    return f"""\
---
{frontmatter}---
{images}
## 要約

{_escape_markdown(summary.summary)}

## 要点

{key_points}
## 元の内容

{original}"""


def _quote_callout(title: str, text: str) -> str:
    """text を折りたたんだ callout にする。text が空なら空文字を返す。"""
    if not text.strip():
        return ""
    quoted = "\n".join(
        f"> {_escape_markdown(line)}".rstrip() for line in text.strip().splitlines()
    )
    return f"> [!quote]- {title}\n{quoted}\n\n"


def _escape_markdown(text: str) -> str:
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)
