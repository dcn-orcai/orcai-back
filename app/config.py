from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    environment: str = "local"  # local | production
    database_url: str = "postgresql+psycopg://orcai:orcai@db:5432/orcai"
    public_url: str = "http://localhost:8801"  # endereço público do back (MCP e OAuth)
    front_url: str = "http://localhost:8800"
    internal_key: str = "local-internal-key"  # segredo entre o front e o back
    signing_key: str = "local-signing-key"
    compiler_socket: str = "/run/orcai/compiler.sock"
    templates_dir: str = "templates"

    # Login desligado: todo visitante entra na mesma conta. Use false para voltar a exigir login.
    auto_login: bool = True
    auto_login_email: str = "local@orcai.app"
    auto_login_password: str = "orcai-local"

    google_client_id: str = ""
    google_client_secret: str = ""

    smtp_host: str = "mailpit"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    mail_from: str = "Orçaí <nao-responda@orcai.local>"

    max_files_per_user: int = 200
    max_image_bytes: int = 5 * 1024 * 1024
    max_images_per_file: int = 20
    max_blob_bytes_per_file: int = 50 * 1024 * 1024
    auto_versions_kept: int = 100
    trash_days: int = 30

    @property
    def mcp_url(self) -> str:
        return f"{self.public_url}/mcp"

    @model_validator(mode="after")
    def check(self):
        self.public_url = self.public_url.rstrip("/")
        self.front_url = self.front_url.rstrip("/")
        if self.environment == "production":
            for url in (self.public_url, self.front_url):
                if not url.startswith("https://"):
                    raise ValueError("Em produção, PUBLIC_URL e FRONT_URL devem usar HTTPS (RNF-01).")
            for key in (self.internal_key, self.signing_key):
                if key.startswith("local-") or len(key) < 32:
                    raise ValueError("Em produção, use INTERNAL_KEY e SIGNING_KEY com 32 caracteres ou mais.")
        return self


settings = Settings()
