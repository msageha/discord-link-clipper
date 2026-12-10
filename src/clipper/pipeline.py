import asyncio
from datetime import datetime
from pathlib import Path

import aiohttp

from clipper.extract import extract
from clipper.notes import scan_notes, write_note
from clipper.summarize import summarize


async def clip(
    url: str,
    *,
    session: aiohttp.ClientSession,
    notes_dir: Path,
    clipped_at: datetime,
    discord_url: str,
) -> Path:
    """URL の内容を要約してノートに保存し、ノートのパスを返す。同じ URL のノートがあれば置き換える。

    同じ notes_dir への呼び出しは直列に行う (並行すると、同じ URL のノートが重複して作られうる)。
    下の例外のほかに、通信のエラーと、外部のサービスの応答が想定と違うときの解析のエラーをそのまま送出する。

    Raises:
        ExtractError: リンク先から内容を取り出せなかった。
        SummarizeError: 内容を要約できなかった。
    """
    content = await extract(url, session=session)
    known_tags = (await asyncio.to_thread(scan_notes, notes_dir)).tags
    summary = await summarize(content, known_tags=known_tags)
    # 要約の間に Obsidian でノートが改名・移動されうるので、書き換える対象は書く直前に引き直す。
    index = await asyncio.to_thread(scan_notes, notes_dir)
    return await asyncio.to_thread(
        write_note,
        notes_dir,
        content=content,
        summary=summary,
        clipped_at=clipped_at,
        discord_url=discord_url,
        existing_path=index.paths_by_url.get(content.url),
    )
