import os
import json
import tempfile

import pytest
from mempalace.config import MempalaceConfig, sanitize_kg_value, sanitize_name


def test_default_config():
    cfg = MempalaceConfig(config_dir=tempfile.mkdtemp())
    assert "palace" in cfg.palace_path
    assert cfg.collection_name == "mempalace_drawers"


def test_config_from_file():
    tmpdir = tempfile.mkdtemp()
    with open(os.path.join(tmpdir, "config.json"), "w") as f:
        json.dump({"palace_path": "/custom/palace"}, f)
    cfg = MempalaceConfig(config_dir=tmpdir)
    assert cfg.palace_path == "/custom/palace"


def test_env_override():
    os.environ["MEMPALACE_PALACE_PATH"] = "/env/palace"
    cfg = MempalaceConfig(config_dir=tempfile.mkdtemp())
    assert cfg.palace_path == "/env/palace"
    del os.environ["MEMPALACE_PALACE_PATH"]


def test_init():
    tmpdir = tempfile.mkdtemp()
    cfg = MempalaceConfig(config_dir=tmpdir)
    cfg.init()
    assert os.path.exists(os.path.join(tmpdir, "config.json"))


# --- sanitize_name ---


def test_sanitize_name_ascii():
    assert sanitize_name("hello") == "hello"


def test_sanitize_name_latvian():
    assert sanitize_name("Jānis") == "Jānis"


def test_sanitize_name_cjk():
    assert sanitize_name("太郎") == "太郎"


def test_sanitize_name_cyrillic():
    assert sanitize_name("Алексей") == "Алексей"


def test_sanitize_name_rejects_leading_underscore():
    with pytest.raises(ValueError):
        sanitize_name("_foo")


def test_sanitize_name_rejects_path_traversal():
    with pytest.raises(ValueError):
        sanitize_name("../etc/passwd")


def test_sanitize_name_rejects_empty():
    with pytest.raises(ValueError):
        sanitize_name("")


# --- sanitize_kg_value ---


def test_kg_value_accepts_commas():
    assert sanitize_kg_value("Alice, Bob, and Carol") == "Alice, Bob, and Carol"


def test_kg_value_accepts_colons():
    assert sanitize_kg_value("role: engineer") == "role: engineer"


def test_kg_value_accepts_parentheses():
    assert sanitize_kg_value("Python (programming)") == "Python (programming)"


def test_kg_value_accepts_slashes():
    assert sanitize_kg_value("owner/repo") == "owner/repo"


def test_kg_value_accepts_hash():
    assert sanitize_kg_value("issue #123") == "issue #123"


def test_kg_value_accepts_unicode():
    assert sanitize_kg_value("Jānis Bērziņš") == "Jānis Bērziņš"


def test_kg_value_strips_whitespace():
    assert sanitize_kg_value("  hello  ") == "hello"


def test_kg_value_rejects_empty():
    with pytest.raises(ValueError):
        sanitize_kg_value("")


def test_kg_value_rejects_whitespace_only():
    with pytest.raises(ValueError):
        sanitize_kg_value("   ")


def test_kg_value_rejects_null_bytes():
    with pytest.raises(ValueError):
        sanitize_kg_value("hello\x00world")


def test_kg_value_rejects_over_length():
    with pytest.raises(ValueError):
        sanitize_kg_value("a" * 129)


# ── embedding_model config (F1) ────────────────────────────────────────


def test_embedding_model_defaults_to_none(tmp_path, monkeypatch):
    from mempalace.config import MempalaceConfig

    monkeypatch.delenv("MEMPALACE_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("MEMPAL_EMBEDDING_MODEL", raising=False)
    cfg = MempalaceConfig(config_dir=tmp_path)
    assert cfg.embedding_model is None


def test_embedding_model_from_env(tmp_path, monkeypatch):
    from mempalace.config import MempalaceConfig

    monkeypatch.setenv("MEMPALACE_EMBEDDING_MODEL", "multilingual-e5-small")
    cfg = MempalaceConfig(config_dir=tmp_path)
    assert cfg.embedding_model == "multilingual-e5-small"


def test_embedding_model_env_overrides_file(tmp_path, monkeypatch):
    from mempalace.config import MempalaceConfig

    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "config.json").write_text(
        json.dumps({"embedding_model": "paraphrase-multilingual"}), encoding="utf-8"
    )
    monkeypatch.setenv("MEMPALACE_EMBEDDING_MODEL", "multilingual-e5-base")
    cfg = MempalaceConfig(config_dir=tmp_path)
    assert cfg.embedding_model == "multilingual-e5-base"


def test_set_embedding_model_persists(tmp_path, monkeypatch):
    from mempalace.config import MempalaceConfig

    monkeypatch.delenv("MEMPALACE_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("MEMPAL_EMBEDDING_MODEL", raising=False)
    cfg = MempalaceConfig(config_dir=tmp_path)
    cfg.set_embedding_model("multilingual-e5-small")
    written = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert written["embedding_model"] == "multilingual-e5-small"
    assert cfg.embedding_model == "multilingual-e5-small"


def test_set_embedding_model_clear(tmp_path, monkeypatch):
    from mempalace.config import MempalaceConfig

    monkeypatch.delenv("MEMPALACE_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("MEMPAL_EMBEDDING_MODEL", raising=False)
    cfg = MempalaceConfig(config_dir=tmp_path)
    cfg.set_embedding_model("multilingual-e5-small")
    cfg.set_embedding_model(None)
    written = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert "embedding_model" not in written
    assert cfg.embedding_model is None
