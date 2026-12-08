
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    linkedin_redirect_uri: str = ""
    # Public origin used by Telegram review links. This is intentionally
    # separate from the LinkedIn OAuth callback URL.
    public_base_url: str = ""
    controller_url: str = ""

    database_url: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
