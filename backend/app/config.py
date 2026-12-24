from __future__ import annotations

import os
import re
import tempfile
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.engine import URL, make_url

_DEV_MIGRATION_PASSWORD = "billbridge_dev_password"
_DEV_APP_PASSWORD = "billbridge_app_dev_password"
_PG_IDENTIFIER_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def validate_pg_identifier(value: str, label: str = "identifier") -> str:
    """Validate a lowercase PostgreSQL identifier to prevent unsafe SQL interpolation."""
    if not _PG_IDENTIFIER_RE.match(value):
        raise ValueError(
            f"Invalid PostgreSQL {label}: {value!r}. "
            "Must start with a lowercase letter or underscore and contain only [a-z0-9_]."
        )
    return value


def build_postgres_url(
    *,
    username: str,
    password: str,
    host: str,
    port: int,
    database: str,
) -> URL:
    """Build a SQLAlchemy PostgreSQL+psycopg URL safely without string concatenation."""
    if not username:
        raise ValueError("Database username must not be empty.")
    if not password:
        raise ValueError("Database password must not be empty.")
    if not host:
        raise ValueError("Database host must not be empty.")
    if not database:
        raise ValueError("Database name must not be empty.")
    if not (1 <= port <= 65535):
        raise ValueError(f"Database port must be between 1 and 65535, got {port}.")

    return URL.create(
        drivername="postgresql+psycopg",
        username=username,
        password=password,
        host=host,
        port=port,
        database=database,
    )


def _normalize_explicit_url(raw_url: str) -> URL:
    url = make_url(raw_url)
    if url.drivername in ("postgresql", "postgres"):
        url = url.set(drivername="postgresql+psycopg")
    elif url.drivername != "postgresql+psycopg":
        raise ValueError(
            f"Unsupported database driver {url.drivername!r}; expected 'postgresql+psycopg'."
        )
    if not url.database:
        raise ValueError("Explicit database URL must include a database name.")
    return url


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class DatabaseSettings:
    """Centralized, secret-safe PostgreSQL configuration for runtime, migrations, and tests."""

    environment: str = "development"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_db: str = "billbridge"
    migration_user: str = "billbridge"
    migration_password: str = field(default=_DEV_MIGRATION_PASSWORD, repr=False)
    app_user: str = "billbridge_app"
    app_password: str = field(default=_DEV_APP_PASSWORD, repr=False)
    test_postgres_db: str = "billbridge_test"
    explicit_database_url: str | None = field(default=None, repr=False)
    explicit_migration_url: str | None = field(default=None, repr=False)
    sql_echo: bool = False

    def __post_init__(self) -> None:
        validate_pg_identifier(self.migration_user, "migration_user")
        validate_pg_identifier(self.app_user, "app_user")
        if self.app_user == self.migration_user:
            raise ValueError(
                "APP_DB_USER and POSTGRES_USER must be distinct roles to enforce RLS isolation."
            )
        if not (1 <= self.postgres_port <= 65535):
            raise ValueError(
                f"POSTGRES_PORT must be between 1 and 65535, got {self.postgres_port}."
            )
        if self.environment == "production":
            self._validate_production_settings()

    def _validate_production_settings(self) -> None:
        runtime_password = self.runtime_url.password
        if not runtime_password or runtime_password == _DEV_APP_PASSWORD:
            raise ValueError(
                "Production environment cannot use an empty or default local runtime password."
            )
        migration_password = self.migration_url.password
        if not migration_password or migration_password == _DEV_MIGRATION_PASSWORD:
            raise ValueError(
                "Production environment cannot use an empty or default local migration password."
            )

    @property
    def runtime_url(self) -> URL:
        """Connection URL for the non-privileged runtime application role."""
        if self.explicit_database_url:
            return _normalize_explicit_url(self.explicit_database_url)
        return build_postgres_url(
            username=self.app_user,
            password=self.app_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def migration_url(self) -> URL:
        """Connection URL for the administrative/migration role."""
        if self.explicit_migration_url:
            return _normalize_explicit_url(self.explicit_migration_url)
        return build_postgres_url(
            username=self.migration_user,
            password=self.migration_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def test_runtime_url(self) -> URL:
        """Runtime connection URL targeting the isolated test database."""
        self._assert_distinct_test_db()
        return build_postgres_url(
            username=self.app_user,
            password=self.app_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.test_postgres_db,
        )

    @property
    def test_migration_url(self) -> URL:
        """Migration connection URL targeting the isolated test database."""
        self._assert_distinct_test_db()
        return build_postgres_url(
            username=self.migration_user,
            password=self.migration_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.test_postgres_db,
        )

    def _assert_distinct_test_db(self) -> None:
        if self.test_postgres_db == self.postgres_db:
            raise ValueError(
                "TEST_POSTGRES_DB must not equal POSTGRES_DB; "
                "refusing to run integration tests against the development database."
            )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> DatabaseSettings:
        """Load DatabaseSettings from environment variables (defaults to os.environ)."""
        source = os.environ if env is None else env
        raw_port = source.get("POSTGRES_PORT", "5432")
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ValueError(f"POSTGRES_PORT must be an integer, got {raw_port!r}.") from exc

        return cls(
            environment=source.get("APP_ENV", "development").strip().lower(),
            postgres_host=source.get("POSTGRES_HOST", "127.0.0.1").strip(),
            postgres_port=port,
            postgres_db=source.get("POSTGRES_DB", "billbridge").strip(),
            migration_user=source.get("POSTGRES_USER", "billbridge").strip(),
            migration_password=source.get("POSTGRES_PASSWORD", _DEV_MIGRATION_PASSWORD),
            app_user=source.get("APP_DB_USER", "billbridge_app").strip(),
            app_password=source.get("APP_DB_PASSWORD", _DEV_APP_PASSWORD),
            test_postgres_db=source.get("TEST_POSTGRES_DB", "billbridge_test").strip(),
            explicit_database_url=source.get("DATABASE_URL") or None,
            explicit_migration_url=source.get("MIGRATION_DATABASE_URL") or None,
            sql_echo=_parse_bool(source.get("DB_ECHO"), default=False),
        )


@dataclass(frozen=True)
class AuthSettings:
    """Centralized cookie, CSRF, and session lifetime configuration."""

    environment: str = "development"
    session_cookie_name: str = "billbridge_session"
    csrf_cookie_name: str = "billbridge_csrf"
    csrf_header_name: str = "X-CSRF-Token"
    cookie_path: str = "/"
    cookie_samesite: str = "lax"
    cookie_secure: bool = False
    session_ttl_seconds: int = 86400

    def __post_init__(self) -> None:
        if self.session_ttl_seconds <= 0:
            raise ValueError("SESSION_TTL_SECONDS must be a positive integer.")
        if self.environment == "production" and not self.cookie_secure:
            raise ValueError("AUTH_COOKIE_SECURE must be true in production.")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AuthSettings:
        """Load AuthSettings from environment variables (defaults to os.environ)."""
        source = os.environ if env is None else env
        environment = source.get("APP_ENV", "development").strip().lower()
        default_secure = environment == "production"
        cookie_secure = _parse_bool(source.get("AUTH_COOKIE_SECURE"), default=default_secure)

        raw_ttl = source.get("SESSION_TTL_SECONDS", "86400")
        try:
            ttl_seconds = int(raw_ttl)
        except ValueError as exc:
            raise ValueError(f"SESSION_TTL_SECONDS must be an integer, got {raw_ttl!r}.") from exc

        return cls(
            environment=environment,
            cookie_secure=cookie_secure,
            session_ttl_seconds=ttl_seconds,
        )


@dataclass(frozen=True)
class StorageSettings:
    """Centralized local storage and upload limit configuration."""

    local_storage_root: Path
    max_upload_size_bytes: int = 10_485_760

    def __post_init__(self) -> None:
        if self.max_upload_size_bytes <= 0:
            raise ValueError("MAX_UPLOAD_SIZE_BYTES must be a positive integer.")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> StorageSettings:
        source = os.environ if env is None else env
        raw_root = source.get("STORAGE_LOCAL_ROOT", "").strip()
        root = (
            Path(raw_root).resolve()
            if raw_root
            else (Path(tempfile.gettempdir()) / "billbridge-storage").resolve()
        )
        raw_max = source.get("MAX_UPLOAD_SIZE_BYTES", "10485760").strip()
        try:
            max_bytes = int(raw_max)
        except ValueError as exc:
            raise ValueError(f"MAX_UPLOAD_SIZE_BYTES must be an integer, got {raw_max!r}.") from exc

        return cls(
            local_storage_root=root,
            max_upload_size_bytes=max_bytes,
        )


@dataclass(frozen=True)
class WorkerSettings:
    """Centralized background worker polling, backoff, and lease configuration."""

    worker_id: str
    poll_interval_seconds: float = 1.0
    lease_timeout_seconds: int = 300
    recovery_interval_seconds: float = 60.0
    base_backoff_seconds: float = 5.0
    max_backoff_seconds: float = 300.0

    def __post_init__(self) -> None:
        if not self.worker_id.strip():
            raise ValueError("WORKER_ID must not be empty.")
        if self.poll_interval_seconds <= 0:
            raise ValueError("WORKER_POLL_INTERVAL_SECONDS must be positive.")
        if self.lease_timeout_seconds <= 0:
            raise ValueError("WORKER_LEASE_TIMEOUT_SECONDS must be positive.")
        if self.recovery_interval_seconds <= 0:
            raise ValueError("WORKER_RECOVERY_INTERVAL_SECONDS must be positive.")
        if self.base_backoff_seconds <= 0:
            raise ValueError("WORKER_BASE_BACKOFF_SECONDS must be positive.")
        if self.max_backoff_seconds < self.base_backoff_seconds:
            raise ValueError("WORKER_MAX_BACKOFF_SECONDS must be >= WORKER_BASE_BACKOFF_SECONDS.")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> WorkerSettings:
        source = os.environ if env is None else env
        raw_worker_id = source.get("WORKER_ID", "").strip()
        worker_id = raw_worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"

        return cls(
            worker_id=worker_id,
            poll_interval_seconds=float(source.get("WORKER_POLL_INTERVAL_SECONDS", "1.0")),
            lease_timeout_seconds=int(source.get("WORKER_LEASE_TIMEOUT_SECONDS", "300")),
            recovery_interval_seconds=float(source.get("WORKER_RECOVERY_INTERVAL_SECONDS", "60.0")),
            base_backoff_seconds=float(source.get("WORKER_BASE_BACKOFF_SECONDS", "5.0")),
            max_backoff_seconds=float(source.get("WORKER_MAX_BACKOFF_SECONDS", "300.0")),
        )


@dataclass(frozen=True)
class PreprocessingSettings:
    """Centralized PDF/image preprocessing and local OCR resource limits."""

    tesseract_cmd: str = "tesseract"
    tesseract_lang: str = "eng"
    max_pdf_pages: int = 25
    max_image_pixels: int = 25_000_000
    max_image_dimension: int = 10_000
    pdf_render_dpi: int = 200
    ocr_timeout_per_page_seconds: float = 15.0
    ocr_timeout_document_seconds: float = 90.0
    min_text_layer_chars: int = 20
    min_text_layer_words: int = 3

    def __post_init__(self) -> None:
        if not self.tesseract_cmd.strip():
            raise ValueError("TESSERACT_CMD must not be empty.")
        if not self.tesseract_lang.strip():
            raise ValueError("TESSERACT_LANG must not be empty.")
        if self.max_pdf_pages <= 0:
            raise ValueError("PREPROCESS_MAX_PDF_PAGES must be positive.")
        if self.max_image_pixels <= 0:
            raise ValueError("PREPROCESS_MAX_IMAGE_PIXELS must be positive.")
        if self.max_image_dimension <= 0:
            raise ValueError("PREPROCESS_MAX_IMAGE_DIMENSION must be positive.")
        if not (72 <= self.pdf_render_dpi <= 400):
            raise ValueError("PREPROCESS_PDF_RENDER_DPI must be between 72 and 400.")
        if self.ocr_timeout_per_page_seconds <= 0 or self.ocr_timeout_document_seconds <= 0:
            raise ValueError("OCR timeouts must be positive.")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PreprocessingSettings:
        source = os.environ if env is None else env
        return cls(
            tesseract_cmd=source.get("TESSERACT_CMD", "tesseract").strip(),
            tesseract_lang=source.get("TESSERACT_LANG", "eng").strip(),
            max_pdf_pages=int(source.get("PREPROCESS_MAX_PDF_PAGES", "25")),
            max_image_pixels=int(source.get("PREPROCESS_MAX_IMAGE_PIXELS", "25000000")),
            max_image_dimension=int(source.get("PREPROCESS_MAX_IMAGE_DIMENSION", "10000")),
            pdf_render_dpi=int(source.get("PREPROCESS_PDF_RENDER_DPI", "200")),
            ocr_timeout_per_page_seconds=float(
                source.get("PREPROCESS_OCR_TIMEOUT_PAGE_SECONDS", "15.0")
            ),
            ocr_timeout_document_seconds=float(
                source.get("PREPROCESS_OCR_TIMEOUT_DOC_SECONDS", "90.0")
            ),
            min_text_layer_chars=int(source.get("PREPROCESS_MIN_TEXT_CHARS", "20")),
            min_text_layer_words=int(source.get("PREPROCESS_MIN_TEXT_WORDS", "3")),
        )


@dataclass(frozen=True)
class ExtractionSettings:
    """Centralized structured invoice extraction provider configuration."""

    provider: str = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    ollama_timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.provider not in {"ollama", "none"}:
            raise ValueError(f"Unsupported EXTRACTION_PROVIDER: {self.provider!r}")
        if self.ollama_timeout_seconds <= 0:
            raise ValueError("OLLAMA_TIMEOUT_SECONDS must be positive.")
        if self.provider == "ollama" and not self.ollama_base_url.startswith(
            ("http://", "https://")
        ):
            raise ValueError("OLLAMA_BASE_URL must start with http:// or https://.")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ExtractionSettings:
        source = os.environ if env is None else env
        raw_timeout = source.get("OLLAMA_TIMEOUT_SECONDS", "60.0").strip()
        try:
            timeout = float(raw_timeout)
        except ValueError as exc:
            raise ValueError(
                f"OLLAMA_TIMEOUT_SECONDS must be a number, got {raw_timeout!r}."
            ) from exc

        return cls(
            provider=source.get("EXTRACTION_PROVIDER", "ollama").strip().lower(),
            ollama_base_url=source.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
            .strip()
            .rstrip("/"),
            ollama_model=source.get("OLLAMA_MODEL", "").strip(),
            ollama_timeout_seconds=timeout,
        )
