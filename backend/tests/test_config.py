import pytest

from app.config import DatabaseSettings, build_postgres_url

pytestmark = pytest.mark.unit


def test_default_settings_separate_runtime_and_migration_roles() -> None:
    settings = DatabaseSettings.from_env({})

    runtime_url = settings.runtime_url
    migration_url = settings.migration_url

    assert runtime_url.drivername == "postgresql+psycopg"
    assert migration_url.drivername == "postgresql+psycopg"
    assert runtime_url.username == "billbridge_app"
    assert migration_url.username == "billbridge"
    assert runtime_url.database == "billbridge"
    assert settings.test_runtime_url.database == "billbridge_test"


def test_build_postgres_url_encodes_special_characters_safely() -> None:
    url = build_postgres_url(
        username="app_user",
        password="p@ss:word/123?=&",
        host="127.0.0.1",
        port=5432,
        database="billbridge",
    )

    assert url.username == "app_user"
    assert url.password == "p@ss:word/123?=&"
    rendered_masked = url.render_as_string(hide_password=True)
    assert "p@ss:word/123?=&" not in rendered_masked
    assert "***" in rendered_masked


def test_settings_repr_does_not_leak_secrets() -> None:
    settings = DatabaseSettings.from_env(
        {
            "POSTGRES_PASSWORD": "super-secret-admin-pw",
            "APP_DB_PASSWORD": "super-secret-app-pw",
            "DATABASE_URL": "postgresql+psycopg://u:secret-url-pw@localhost:5432/db",
        }
    )

    text = repr(settings)
    assert "super-secret-admin-pw" not in text
    assert "super-secret-app-pw" not in text
    assert "secret-url-pw" not in text


def test_production_rejects_default_passwords() -> None:
    with pytest.raises(ValueError, match="runtime password"):
        DatabaseSettings.from_env({"APP_ENV": "production"})

    with pytest.raises(ValueError, match="migration password"):
        DatabaseSettings.from_env(
            {
                "APP_ENV": "production",
                "APP_DB_PASSWORD": "custom-strong-app-password",
            }
        )


def test_production_rejects_default_passwords_in_explicit_urls() -> None:
    with pytest.raises(ValueError, match="runtime password") as exc_info:
        DatabaseSettings.from_env(
            {
                "APP_ENV": "production",
                "DATABASE_URL": "postgresql+psycopg://billbridge_app:billbridge_app_dev_password@db:5432/billbridge",
                "MIGRATION_DATABASE_URL": "postgresql+psycopg://billbridge:strong-mig-pw@db:5432/billbridge",
            }
        )
    assert "billbridge_app_dev_password" not in str(exc_info.value)

    with pytest.raises(ValueError, match="migration password") as exc_info:
        DatabaseSettings.from_env(
            {
                "APP_ENV": "production",
                "DATABASE_URL": "postgresql+psycopg://billbridge_app:strong-app-pw@db:5432/billbridge",
                "MIGRATION_DATABASE_URL": "postgresql+psycopg://billbridge:billbridge_dev_password@db:5432/billbridge",
            }
        )
    assert "billbridge_dev_password" not in str(exc_info.value)


def test_production_accepts_strong_url_encoded_explicit_urls() -> None:
    settings = DatabaseSettings.from_env(
        {
            "APP_ENV": "production",
            "DATABASE_URL": "postgresql+psycopg://billbridge_app:p%40ss%3Aapp%2F123@db:5432/billbridge",
            "MIGRATION_DATABASE_URL": "postgresql+psycopg://billbridge:p%40ss%3Amig%2F456@db:5432/billbridge",
        }
    )

    assert settings.runtime_url.password == "p@ss:app/123"
    assert settings.migration_url.password == "p@ss:mig/456"


def test_invalid_port_or_role_raises_value_error() -> None:
    with pytest.raises(ValueError, match="POSTGRES_PORT"):
        DatabaseSettings.from_env({"POSTGRES_PORT": "not-an-int"})

    with pytest.raises(ValueError, match="POSTGRES_PORT"):
        DatabaseSettings.from_env({"POSTGRES_PORT": "70000"})

    with pytest.raises(ValueError, match="app_user"):
        DatabaseSettings.from_env({"APP_DB_USER": "bad-role-name;"})

    with pytest.raises(ValueError, match="distinct roles"):
        DatabaseSettings.from_env(
            {
                "POSTGRES_USER": "same_user",
                "APP_DB_USER": "same_user",
            }
        )


def test_test_database_cannot_match_dev_database() -> None:
    settings = DatabaseSettings.from_env(
        {
            "POSTGRES_DB": "billbridge",
            "TEST_POSTGRES_DB": "billbridge",
        }
    )

    with pytest.raises(ValueError, match="TEST_POSTGRES_DB must not equal POSTGRES_DB"):
        _ = settings.test_runtime_url

    with pytest.raises(ValueError, match="TEST_POSTGRES_DB must not equal POSTGRES_DB"):
        _ = settings.test_migration_url
