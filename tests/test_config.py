"""Tests for reading the settings file."""

import pytest

from twicecheck.config import ConfigError, load

GOOD = """
base_url: http://localhost:8000/
database_url: postgresql://u:p@localhost/db
checks:
  - name: pay
    request: {method: post, path: /pay, json: {id: 1}}
    twice: true
"""


def write(tmp_path, text):
    path = tmp_path / "twicecheck.yml"
    path.write_text(text)
    return path


def test_good_file_loads(tmp_path):
    config = load(write(tmp_path, GOOD))

    assert config.base_url == "http://localhost:8000"  # trailing slash removed
    assert config.checks[0].request.method == "POST"  # made upper case
    assert config.checks[0].twice is True
    assert config.checks[0].same_moment == 0


def test_missing_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load(tmp_path / "nope.yml")


def test_missing_database_url_is_a_clear_error(tmp_path):
    text = GOOD.replace("database_url: postgresql://u:p@localhost/db\n", "")
    with pytest.raises(ConfigError, match="database_url"):
        load(write(tmp_path, text))


def test_check_that_tests_nothing_is_rejected(tmp_path):
    text = GOOD.replace("    twice: true\n", "")
    with pytest.raises(ConfigError, match="tests nothing"):
        load(write(tmp_path, text))


def test_together_check_is_loaded(tmp_path):
    from twicecheck.config import load

    settings = tmp_path / "t.yml"
    settings.write_text(
        "base_url: http://x\ndatabase_url: postgresql://x\nchecks:\n"
        "  - together:\n"
        "      - {method: post, path: /a, json: {n: 1}}\n"
        "      - {method: post, path: /b}\n"
    )
    check = load(settings).checks[0]
    assert [r.path for r in check.together] == ["/a", "/b"]
    assert check.name == "POST /a + POST /b"


def test_together_needs_exactly_two_requests(tmp_path):
    import pytest

    from twicecheck.config import ConfigError, load

    settings = tmp_path / "t.yml"
    settings.write_text(
        "base_url: http://x\ndatabase_url: postgresql://x\nchecks:\n"
        "  - together:\n      - {method: post, path: /a}\n"
    )
    with pytest.raises(ConfigError):
        load(settings)
