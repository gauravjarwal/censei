"""Keys must not leak through settings errors."""

from censei.config import Settings


def test_a_malformed_secrets_file_never_shows_its_content(tmp_path, monkeypatch, caplog):
    """A key pasted without a name in front of it must not end up in an error or a log."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    (tmp_path / ".env").write_text("sk-pasted-without-a-name\nANTHROPIC_API_KEY=sk-named\n")

    settings = Settings(_env_file=tmp_path / ".env")

    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-named"
    assert "sk-" not in repr(settings)
    assert "sk-" not in caplog.text


def test_the_database_password_is_hidden_when_printed():
    settings = Settings(_env_file=None, postgres_password="hunter2")
    assert "hunter2" not in repr(settings)
    assert "hunter2" not in str(settings.database_url)
