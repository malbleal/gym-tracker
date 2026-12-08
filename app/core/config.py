from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = ""
    secret_key: str = "troque-este-segredo"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24

    admin_email: str = ""
    admin_initial_password: str = ""
    mercadopago_access_token: str = ""
    mercadopago_webhook_secret: str = ""
    app_base_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"

    frontend_origins: str = "http://localhost:3000"


settings = Settings()
