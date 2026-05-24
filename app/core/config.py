import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    rsbi_base_url: str = os.getenv("RSBI_BASE_URL", "http://localhost:8080")
    rsbi_username: str = os.getenv("RSBI_USERNAME", "admin")
    rsbi_password: str = os.getenv("RSBI_PASSWORD", "123456")
    rsbi_request_timeout: float = float(os.getenv("RSBI_REQUEST_TIMEOUT", "15"))
    cors_allow_origins: str = os.getenv("CORS_ALLOW_ORIGINS", "*")
    port: int = int(os.getenv("PORT", "8000"))

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allow_origins.split(",") if origin.strip()]


settings = Settings()
