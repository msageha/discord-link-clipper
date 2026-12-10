import asyncio
import logging

import aiohttp
import discord

from clipper.extract import create_session, find_urls
from clipper.pipeline import clip
from settings import Settings

logger = logging.getLogger(__name__)

# 元のメッセージに付けるリアクション。処理済みかどうかもこれで判定する。
_PROCESSING = "⏳"
_DONE = "✅"
_FAILED = "❌"
# ユーザーがメッセージに付けると、そのメッセージを取り込み直す。
_RETRY = "🔁"
# Discord のメッセージの上限 (2000 文字) に収める。
_MAX_ERROR_CHARS = 300
_MAX_REPLY_CHARS = 1900


class ClipperBot(discord.Client):
    def __init__(self, settings: Settings, *, session: aiohttp.ClientSession) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self._settings = settings
        self._session = session
        # 取り込みは 1 件ずつ行う。並行すると、同じメッセージや同じ URL を重複して処理しうる。
        self._lock = asyncio.Lock()

    async def on_ready(self) -> None:
        # 停止中に投稿されたメッセージを、投稿順に取り込む。処理済みの境界を決めて途中で打ち切ると、
        # 起動の直後に届いた新しい投稿が先に処理されたときに、それより前の未処理を取りこぼすので、履歴全体を見る。
        # 履歴の取得が途中で失敗しても、それまでに見つけたものは取り込んである。
        try:
            channel = await self._fetch_channel()
            async for message in channel.history(limit=None, oldest_first=True):
                if message.author.bot or _is_processed(message):
                    continue
                try:
                    await self._clip_message(message, retry=False)
                # 1 件の Discord API の失敗 (削除されたメッセージなど) で、残りの取り込みを止めない。
                except discord.HTTPException:
                    logger.exception("Failed to process message %s", message.id)
        # 履歴を読み切れないまま動き続けると、未処理のメッセージが次の起動まで残る。
        # 失敗の種類 (HTTP エラー・タイムアウトなど) によらず終了し、launchd (KeepAlive) に再起動させて読み直す。
        except Exception:
            logger.exception(
                "Failed to catch up on the channel history; exiting to retry"
            )
            await self.close()

    async def on_message(self, message: discord.Message) -> None:
        if message.channel.id == self._settings.discord_channel_id:
            await self._clip_message(message, retry=False)

    async def on_raw_reaction_add(
        self, payload: discord.RawReactionActionEvent
    ) -> None:
        is_retry_request = (
            payload.channel_id == self._settings.discord_channel_id
            and str(payload.emoji) == _RETRY
            and self.user is not None
            and payload.user_id != self.user.id
        )
        if is_retry_request:
            channel = await self._fetch_channel()
            await self._clip_message(
                await channel.fetch_message(payload.message_id), retry=True
            )

    async def _fetch_channel(self) -> discord.TextChannel:
        channel = await self.fetch_channel(self._settings.discord_channel_id)
        if not isinstance(channel, discord.TextChannel):
            raise TypeError(f"Channel {channel.id} is not a text channel")
        return channel

    async def _clip_message(self, message: discord.Message, *, retry: bool) -> None:
        # リンクの無いメッセージは、最新の状態を取り直す前に外す。起動時の取り込みは履歴全体を見るので、
        # 取り直すと会話のメッセージごとに Discord API を呼ぶことになる。
        if message.author.bot or not find_urls(message.content):
            return
        async with self._lock:
            # 待っている間に別の経路 (起動時の取り込み・再試行) で処理されたり、編集されたりしていないか、
            # 最新の状態で確かめる。
            try:
                message = await message.channel.fetch_message(message.id)
            except discord.NotFound:
                return
            urls = find_urls(message.content)
            if not urls:
                return
            if _is_processed(message):
                if not retry:
                    return
                for reaction in message.reactions:
                    if reaction.me and str(reaction.emoji) in {_DONE, _FAILED}:
                        await message.remove_reaction(reaction.emoji, self._me)
            await message.add_reaction(_PROCESSING)
            failures = [
                failure
                for url in urls
                if (failure := await self._clip_url(url, message))
            ]
            await message.remove_reaction(_PROCESSING, self._me)
            if failures:
                await message.add_reaction(_FAILED)
                reply = (
                    "取り込めなかったリンクがあります。"
                    f"{_RETRY} を付けると取り込み直します。\n" + "\n".join(failures)
                )
                # 失敗の内容は外部のサービスの応答を含むので、メンションとして解釈させない。
                await message.reply(
                    reply[:_MAX_REPLY_CHARS],
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            else:
                await message.add_reaction(_DONE)

    async def _clip_url(self, url: str, message: discord.Message) -> str | None:
        """URL を取り込み、失敗したらその内容を返す。"""
        try:
            path = await clip(
                url,
                session=self._session,
                notes_dir=self._settings.notes_dir,
                clipped_at=message.created_at,
                discord_url=message.jump_url,
            )
        # 1 つのリンクの失敗 (外部サービスの応答の変化を含む) で、同じメッセージのほかのリンクと bot を止めない。
        except Exception as error:
            logger.exception("Failed to clip %s", url)
            return f"- <{url}>: {type(error).__name__}: {error}"[:_MAX_ERROR_CHARS]
        logger.info("Clipped %s to %s", url, path.name)
        return None

    @property
    def _me(self) -> discord.ClientUser:
        # discord.py の型ではログイン前の None を含むが、ログイン後のイベントからだけ呼ばれる。
        assert self.user is not None  # noqa: S101
        return self.user


def _is_processed(message: discord.Message) -> bool:
    return any(
        reaction.me and str(reaction.emoji) in {_DONE, _FAILED}
        for reaction in message.reactions
    )


async def _run(settings: Settings) -> None:
    async with (
        create_session() as session,
        ClipperBot(settings, session=session) as bot,
    ):
        await bot.start(settings.discord_bot_token.get_secret_value())


def main() -> None:
    discord.utils.setup_logging(root=True)
    asyncio.run(_run(Settings()))


if __name__ == "__main__":
    main()
