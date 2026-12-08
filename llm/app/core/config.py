from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

LLM_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    database_url: str = ""
    controller_url: str = Field(
        default="",
        validation_alias=AliasChoices("CONTROLLER_URL"),
    )
    anthropic_api_key: str = ""
    anthropic_workspace_id: str = ""
    gemini_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    )
    gemini_image_model: str = Field(
        default="gemini-3-pro-image",
        validation_alias=AliasChoices("GEMINI_IMAGE_MODEL"),
    )
    gemini_text_model: str = Field(
        default="gemini-3.6-flash",
        validation_alias=AliasChoices("GEMINI_TEXT_MODEL"),
    )
    claude_model: str = Field(
        default="claude-sonnet-4-6",
        validation_alias=AliasChoices("ANTHROPIC_MODEL", "CLAUDE_MODEL"),
    )

    model_config = SettingsConfigDict(
        env_file=LLM_ENV_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
