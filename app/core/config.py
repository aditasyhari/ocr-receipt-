# app/core/config.py
import os
from pydantic_settings import BaseSettings
from pydantic import Field

class Settings(BaseSettings):
    # App Config
    PROJECT_NAME: str = "OCR Expense System"
    API_V1_STR: str = "/api/v1"
    WEBHOOK_URL: str
    
    # Database Config (Wajib diisi di .env)
    POSTGRES_SERVER: str 
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_DB: str
    POSTGRES_PORT: str = "5432" # Default port postgres

    # Telegram Config
    TELEGRAM_BOT_TOKEN: str

    # Google Config
    google_api_key: str | None = Field(default=None, validation_alias="GOOGLE_API_KEY")
    gemini_api_key: str | None = Field(default=None, validation_alias="GEMINI_API_KEY")

    # Computed Property: Membuat URL koneksi otomatis
    @property
    def SQLALCHEMY_DATABASE_URI(self) -> str:
        return f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

    class Config:
        # Pydantic akan mencari file .env di folder root project
        env_file = ".env"
        # case_sensitive = True

settings = Settings()