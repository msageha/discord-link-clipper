import asyncio
import errno
import ipaddress
import re
import socket
import tempfile
from datetime import UTC, date, datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any, override
from urllib.parse import urldefrag, urlsplit

import aiohttp
import trafilatura
import yt_dlp
from aiohttp.abc import ResolveResult
from trafilatura.settings import Document
from yarl import URL
from yt_dlp.utils import DownloadError

from clipper.errors import ExtractError
from clipper.models import Content, Source
from clipper.transcribe import transcribe

_URL_PATTERN = re.compile(r"https?://[^\s<>|`]+")
# Discord の Markdown の装飾 (**url**・~~url~~) や文末の句読点が URL の末尾に付いてくるので除く。
# _ は URL の末尾に現れうるので除かない。
_URL_TRAILING_CHARS = ".,!?*~、。」』"
# 埋め込み用の代替ドメイン (fxtwitter など) で共有された投稿も X として扱う。
_X_HOSTS = frozenset(
    {
        "x.com",
        "twitter.com",
        "mobile.twitter.com",
        "mobile.x.com",
        "fxtwitter.com",
        "fixupx.com",
        "vxtwitter.com",
        "fixvx.com",
    }
)
# /<user>/status/<id> のほかに、ユーザー名を含まない /i/web/status/<id> の形がある。
_X_STATUS_PATH = re.compile(r"^/(?:i/web|[^/]+)/status/(\d+)")
# yt-dlp に使わせる extractor (動画 1 本と共有の短縮 URL)。プロフィール・LIVE (投稿の列挙や配信の終わりまで待つ) と、
# 短縮 URL の転送先が TikTok の外のときの generic extractor (任意の宛先を取得する) は使わせない。
_TIKTOK_EXTRACTORS = ["tiktok", r"vm\.tiktok"]
_FXTWITTER_STATUS_URL = "https://api.fxtwitter.com/2/status/{status_id}"
# FxTwitter の応答にある画像・動画の URL は X の CDN のもの。ほかの宛先は取得もノートへの埋め込みもしない。
_X_MEDIA_HOST_SUFFIX = ".twimg.com"
_API_TIMEOUT = aiohttp.ClientTimeout(total=30)
# リダイレクトを含めた記事の取得全体の期限。
_ARTICLE_TIMEOUT_SECONDS = 60
_MAX_REDIRECTS = 10
# 記事の HTML として読み込む上限。超える応答はメモリを守るため失敗にする。
_MAX_HTML_BYTES = 10 * 1024 * 1024
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
# 動画は数百 MB になりうるので、API より長く待つ。
_DOWNLOAD_TIMEOUT = aiohttp.ClientTimeout(total=600)
# 既定の User-Agent を拒否するブログがあるので、ブラウザ互換の値を名乗る。
_ARTICLE_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; discord-link-clipper)"}


class _PublicAddressResolver(aiohttp.ThreadedResolver):
    """公開アドレスだけを返す resolver。

    事前に名前解決して確かめるだけでは、接続時の名前解決で別のアドレス (LAN・loopback) が返りうるので、
    実際の接続に使うアドレスをここで絞る。
    """

    @override
    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        addresses = await super().resolve(host, port, family)
        public = [
            address
            for address in addresses
            if _is_public_address(ipaddress.ip_address(address["host"]))
        ]
        if not public:
            # aiohttp はエラーの表示に strerror を使うので、errno と合わせて渡す。
            raise OSError(errno.EACCES, f"{host} resolves only to non-public addresses")
        return public


def _is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # is_global は multicast の一部と、廃止された IPv6 の site-local (fec0::/10) を含むので、別に除く。
    if isinstance(address, ipaddress.IPv6Address) and address.is_site_local:
        return False
    return address.is_global and not address.is_multicast


def create_session() -> aiohttp.ClientSession:
    """リンク先の取得に使う session を作る。名前で指す接続先は公開アドレスに限る。"""
    # trust_env を有効にすると ~/.netrc の認証情報が任意の宛先に送られうるので、既定の無効のままにする。
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=_PublicAddressResolver())
    )


def find_urls(text: str) -> list[str]:
    """文中の URL を、重複を除いて出現順に返す。"""
    urls = [_strip_url_suffix(match.group(0)) for match in _URL_PATTERN.finditer(text)]
    return list(dict.fromkeys(urls))


def _strip_url_suffix(url: str) -> str:
    # 閉じ括弧は、Markdown のリンク `[text](url)` の終わりなら除き、URL の中の括弧と対になるなら残す。
    while True:
        url = url.rstrip(_URL_TRAILING_CHARS)
        if url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
            continue
        return url


async def extract(url: str, *, session: aiohttp.ClientSession) -> Content:
    """URL の種類に応じてリンク先の内容を取り出す。

    Raises:
        ExtractError: リンク先から内容を取り出せなかった。
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    if host in _X_HOSTS and (match := _X_STATUS_PATH.match(parts.path)):
        return await _extract_x_status(match.group(1), session=session)
    if host == "tiktok.com" or host.endswith(".tiktok.com"):
        return await asyncio.to_thread(_extract_tiktok, url)
    return await _extract_article(url, session=session)


async def _extract_x_status(
    status_id: str, *, session: aiohttp.ClientSession
) -> Content:
    # X の公式 API は有料なので、認証なしで投稿を JSON で返す FxTwitter の API を使う。
    async with session.get(
        _FXTWITTER_STATUS_URL.format(status_id=status_id),
        timeout=_API_TIMEOUT,
        allow_redirects=False,
    ) as response:
        if response.status != HTTPStatus.OK:
            raise ExtractError(
                f"FxTwitter API returned HTTP {response.status} for status {status_id}"
            )
        status: dict[str, Any] = (await response.json())["status"]

    body = status["text"]
    if (article := status.get("article")) is not None:
        body += f"\n\n{article['title']}\n{article['preview_text']}"
    quote = status.get("quote")
    if quote is not None and quote["type"] == "status":
        body += f"\n\n引用元 @{quote['author']['screen_name']}:\n{quote['text']}"

    media = status.get("media") or {}
    photos = media.get("photos", [])
    videos = media.get("videos", [])
    images = [photo["url"] for photo in photos] + [
        video["thumbnail_url"] for video in videos if video.get("thumbnail_url")
    ]
    transcripts = [
        await _transcribe_remote_video(video["url"], session=session)
        for video in videos
    ]
    author = status["author"]
    return Content(
        source=Source.X,
        # ユーザー名を含む URL は改名で変わるので、投稿の ID だけで決まる URL にする。
        url=f"https://x.com/i/status/{status_id}",
        title="",
        author=f"{author['name']} (@{author['screen_name']})",
        published=_local_date(status["created_timestamp"]),
        body=body,
        transcript="\n\n".join(text for text in transcripts if text),
        images=[url for url in images if _is_x_media_url(url)],
    )


def _is_x_media_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").endswith(
        _X_MEDIA_HOST_SUFFIX
    )


def _local_date(timestamp: float) -> date:
    # ファイル名の日付・clipped と同じく、Mac のローカル時刻の日付にする。
    return datetime.fromtimestamp(timestamp, UTC).astimezone().date()


async def _transcribe_remote_video(url: str, *, session: aiohttp.ClientSession) -> str:
    if not _is_x_media_url(url):
        raise ExtractError(f"Unexpected video URL from FxTwitter: {url}")
    with tempfile.TemporaryDirectory() as tmp_dir:
        video_path = Path(tmp_dir) / "video"
        async with session.get(
            url, timeout=_DOWNLOAD_TIMEOUT, allow_redirects=False
        ) as response:
            if response.status != HTTPStatus.OK:
                raise ExtractError(
                    f"Video download returned HTTP {response.status}: {url}"
                )
            with video_path.open("wb") as file:
                async for chunk in response.content.iter_chunked(1 << 20):
                    file.write(chunk)
        return await asyncio.to_thread(transcribe, video_path)


def _extract_tiktok(url: str) -> Content:
    with tempfile.TemporaryDirectory() as tmp_dir:
        options: dict[str, Any] = {
            # 音声だけの format が無ければ、音声を含む動画を落とす。結合には ffmpeg が要るので、単体の format から選ぶ。
            "format": "ba/b",
            "outtmpl": f"{tmp_dir}/%(id)s.%(ext)s",
            "quiet": True,
            "noprogress": True,
            "socket_timeout": 30,
            "allowed_extractors": _TIKTOK_EXTRACTORS,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=True)
        except DownloadError as error:
            raise ExtractError(f"yt-dlp failed for {url}: {error}") from error
        transcript = transcribe(Path(info["requested_downloads"][0]["filepath"]))

    # yt-dlp の upload_date は UTC の日付なので、投稿の時刻からローカルの日付を求める。
    timestamp = info.get("timestamp")
    return Content(
        source=Source.TIKTOK,
        # 共有の経路で付く query の違いで別のノートにならないよう、投稿者と ID から URL を組む。
        # 投稿者が分からないときの "_" は yt-dlp と同じ。
        url=f"https://www.tiktok.com/@{info.get('uploader') or '_'}/video/{info['id']}",
        title="",
        author=info.get("uploader") or info.get("channel") or "",
        published=_local_date(timestamp) if timestamp is not None else None,
        body=info.get("description") or "",
        transcript=transcript,
        # TikTok のサムネイルの URL は署名付きで期限が切れるので、ノートに埋め込まない。
        images=[],
    )


async def _extract_article(url: str, *, session: aiohttp.ClientSession) -> Content:
    final_url, html = await _fetch_public_html(url, session=session)
    document = await asyncio.to_thread(
        trafilatura.bare_extraction,
        html,
        url=final_url,
        with_metadata=True,
        include_comments=False,
    )
    if not isinstance(document, Document) or not document.text:
        raise ExtractError(f"No article body found in {url}")
    return Content(
        source=Source.ARTICLE,
        # 短縮 URL・見出しへのリンクで共有されても同じノートになるよう、リダイレクト後の URL から fragment を除く。
        url=urldefrag(final_url).url,
        title=document.title or "",
        author=document.author or document.sitename or "",
        # trafilatura は日付を YYYY-MM-DD の形式で返す。
        published=date.fromisoformat(document.date) if document.date else None,
        body=document.text,
        transcript="",
        # 記事が指定する画像はどの宛先でも指せるので、ノートを開いた端末が読み込まないよう埋め込まない。
        images=[],
    )


async def _fetch_public_html(
    url: str, *, session: aiohttp.ClientSession
) -> tuple[str, str | bytes]:
    """公開アドレスの宛先だけを辿って HTML を取得し、最終的な URL と HTML を返す。

    HTTP ヘッダーで文字コードが分かれば文字列で、分からなければバイト列で返す
    (バイト列は trafilatura が <meta charset> などから文字コードを判定する)。

    公開ページから LAN 内の機器 (ルーターの管理画面など) へリダイレクトされても接続しないよう、
    リダイレクトを自前で辿り、各段の宛先を確かめる。
    """
    try:
        async with asyncio.timeout(_ARTICLE_TIMEOUT_SECONDS):
            for _ in range(_MAX_REDIRECTS + 1):
                # aiohttp が接続に使うのと同じ、yarl で正規化した URL の host で宛先を確かめる。
                request_url = URL(url)
                _ensure_public_destination(request_url)
                async with session.get(
                    request_url, headers=_ARTICLE_HEADERS, allow_redirects=False
                ) as response:
                    location = response.headers.get("Location")
                    if response.status in _REDIRECT_STATUSES and location:
                        url = str(response.url.join(URL(location)))
                        continue
                    if response.status != HTTPStatus.OK:
                        raise ExtractError(f"HTTP {response.status} for {url}")
                    if response.content_type not in {
                        "text/html",
                        "application/xhtml+xml",
                    }:
                        raise ExtractError(
                            f"Unsupported content type {response.content_type} for {url}"
                        )
                    html = bytearray()
                    async for chunk in response.content.iter_chunked(1 << 16):
                        html += chunk
                        if len(html) > _MAX_HTML_BYTES:
                            raise ExtractError(
                                f"Response from {url} exceeds {_MAX_HTML_BYTES} bytes"
                            )
                    # 重複の判定に使うので、host の大文字・既定のポートを正規化した URL を返す。
                    return str(response.url), _decode_html(html, response.charset)
    except TimeoutError as error:
        raise ExtractError(
            f"Fetching {url} did not finish within {_ARTICLE_TIMEOUT_SECONDS} seconds"
        ) from error
    raise ExtractError(f"Too many redirects from {url}")


def _decode_html(html: bytearray, charset: str | None) -> str | bytes:
    if charset is None:
        return bytes(html)
    try:
        return html.decode(charset, errors="replace")
    except LookupError:
        # Python が知らない charset の宣言は無いものとして、trafilatura に判定させる。
        return bytes(html)


def _ensure_public_destination(url: URL) -> None:
    if url.scheme not in {"http", "https"} or not url.raw_host:
        raise ExtractError(f"Unsupported URL: {url}")
    # 名前の宛先は _PublicAddressResolver が絞る。IP アドレスの宛先は resolver を通らないので、ここで確かめる。
    # urlsplit では名前に見える host (全角数字など) も、yarl の正規化で IP アドレスになりうる。
    try:
        address = ipaddress.ip_address(url.raw_host)
    except ValueError:
        # aiohttp は : を含む host を IP アドレスとして resolver を通さずに使うので、解析できなければ拒否する。
        if ":" in url.raw_host:
            raise ExtractError(f"Unsupported IP address: {url.raw_host}") from None
        return
    # zone ID は LAN 内の宛先を指すためのもので、公開アドレスには付かない。
    if isinstance(address, ipaddress.IPv6Address) and address.scope_id is not None:
        raise ExtractError(f"{url.raw_host} is not a public address")
    if not _is_public_address(address):
        raise ExtractError(f"{url.raw_host} is not a public address")
