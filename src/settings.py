from pydantic import DirectoryPath, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """環境変数から読む bot の設定。"""

    # 検証エラーの表示に入力値 (token を含む) を載せず、ログに残さない。
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    discord_bot_token: SecretStr = Field(description="Discord bot の token")
    discord_channel_id: int = Field(
        description="リンクを取り込む Discord のテキストチャンネルの ID"
    )
    notes_dir: DirectoryPath = Field(
        description="ノートを書き込む既存のディレクトリ (Obsidian の vault の中のフォルダ)"
    )
