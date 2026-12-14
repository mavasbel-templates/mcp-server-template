from __future__ import annotations

import pytest

from mcp_server_template.domain.notes import (
    WriteDeniedError,
    authorize_write,
    validate_name,
)


def test_validate_name_trims() -> None:
    assert validate_name("  note  ") == "note"


@pytest.mark.parametrize(
    ("name", "error", "message"),
    [
        (123, TypeError, "name must be a string"),
        ("", ValueError, "name must not be empty"),
        ("   ", ValueError, "name must not be empty"),
        ("a/b", ValueError, "path separators"),
        ("a\\b", ValueError, "path separators"),
    ],
)
def test_validate_name_rejects_bad_input(
    name: object, error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        validate_name(name)  # type: ignore[arg-type]


def test_authorize_write_denies_read_only_default() -> None:
    with pytest.raises(WriteDeniedError, match="read-only"):
        authorize_write(False, "token", "token")


def test_authorize_write_denies_missing_expected_token() -> None:
    with pytest.raises(WriteDeniedError, match="invalid confirm token"):
        authorize_write(True, "", "")


def test_authorize_write_denies_mismatch() -> None:
    with pytest.raises(WriteDeniedError, match="invalid confirm token"):
        authorize_write(True, "expected", "provided")


def test_authorize_write_allows_matching_token() -> None:
    authorize_write(True, "expected", "expected")


def test_validate_name_messages_and_note_not_found_payload() -> None:
    import pytest as _pytest

    from mcp_server_template.domain.notes import NoteNotFoundError, validate_name
    from mcp_server_template.infrastructure.memory import InMemoryNoteStore

    with _pytest.raises(TypeError) as type_error:
        validate_name(3)  # type: ignore[arg-type]
    assert str(type_error.value) == "name must be a string"
    with _pytest.raises(ValueError) as blank_error:
        validate_name("  ")
    assert str(blank_error.value) == "name must not be empty or blank"
    with _pytest.raises(ValueError) as separator_error:
        validate_name("a/b")
    assert str(separator_error.value) == "name must not contain path separators"
    with _pytest.raises(NoteNotFoundError) as missing_error:
        InMemoryNoteStore().read("missing")
    assert missing_error.value.args == ("missing",)


def test_authorize_write_messages_are_exact() -> None:
    import pytest as _pytest

    from mcp_server_template.domain.notes import WriteDeniedError, authorize_write

    with _pytest.raises(WriteDeniedError) as caught:
        authorize_write(False, "t", "t")
    assert str(caught.value) == "server is read-only by default"
    with _pytest.raises(WriteDeniedError) as caught:
        authorize_write(True, "", "")
    assert str(caught.value) == "missing or invalid confirm token"
