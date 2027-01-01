from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_hostname: str
    database_port: str
    database_password: str
    database_name: str
    database_username: str
    secret_key: str
    algorithm: str
    access_token_expire_minutes: int
    groq_api_key: str

    # Step 2: Ingestion Agent settings (Gemini optional hai)
    gemini_api_key: Optional[str] = None
    google_api_key: Optional[str] = None
    gemini_vision_model: str = "gemini-3.5-flash-lite"
    groq_whisper_model: str = "whisper-large-v3-turbo"
    groq_summary_model: str = "openai/gpt-oss-120b"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
