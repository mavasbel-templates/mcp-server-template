from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from support import HMAC_KEY, ISSUER, b64, good_claims, make_token, raises

from mcp_server_template.domain import completion, keys, locale, notes, records, secrets, token
from mcp_server_template.domain.errors import (
    BadInputError,
    ComplianceError,
    MissingError,
)
from mcp_server_template.domain.messages import EN

LOCALES = Path(__file__).resolve().parents[2] / "src/mcp_server_template/locales"


# errors --------------------------------------------------------------------


def test_error_exit_codes_and_payload() -> None:
    error = BadInputError("k", name="n")
    assert (str(error), error.key, error.params) == ("k", "k", {"name": "n"})
    assert (BadInputError.exit_code, MissingError.exit_code, ComplianceError.exit_code) == (2, 3, 4)


# notes (UC-MCP-01 / UC-MCP-N1) --------------------------------------------------


def test_note_key_trims_and_prefixes() -> None:
    """UC-MCP-01: a valid name maps to its store key."""
    assert notes.note_key("  welcome ") == "notes/welcome"
    assert notes.note_name("notes/welcome") == "welcome"


def test_note_key_rejects_separator_and_bad_grammar() -> None:
    """UC-MCP-N1: a separator or invalid characters are rejected as bad input."""
    with raises(BadInputError, "note.name_invalid", name="a/b"):
        notes.note_key(" a/b ")
    with raises(BadInputError, "key.invalid", key="a\\b"):
        notes.note_key("a\\b")


def test_authorize_write() -> None:
    """UC-MCP-N1: read-only default, empty or wrong token are denied; the match is allowed."""
    with raises(notes.WriteDeniedError, "write.read_only"):
        notes.authorize_write(False, "t", "t")
    with raises(notes.WriteDeniedError, "write.bad_token"):
        notes.authorize_write(True, "", "")
    with raises(notes.WriteDeniedError, "write.bad_token"):
        notes.authorize_write(True, "expected", "provided")
    notes.authorize_write(True, "expected", "expected")
    assert notes.WriteDeniedError.exit_code == 4
    assert notes.NoteNotFoundError.exit_code == 3


# records (UC-MCP-ORM) -------------------------------------------------------


def test_record_name_trims_and_validates() -> None:
    """UC-MCP-ORM-01: a record name is trimmed and shares the key grammar."""
    assert records.record_name("  welcome ") == "welcome"
    with raises(BadInputError, "record.name_invalid", name="a/b"):
        records.record_name(" a/b ")
    with raises(BadInputError, "key.invalid", key=".."):
        records.record_name("..")
    assert records.RecordNotFoundError.exit_code == 3


# keys ----------------------------------------------------------------------


@pytest.mark.parametrize("key", ["a", "a/b", "A-z_0.9/x", ".env"])
def test_validate_key_accepts(key: str) -> None:
    """UC-MCP-STORE-01: key grammar accepts segments of [A-Za-z0-9._-]."""
    assert keys.validate_key(key) == key


@pytest.mark.parametrize("key", ["", "a/", "/a", "a//b", ".", "a/..", "a b", "a\\b"])
def test_validate_key_rejects(key: str) -> None:
    """UC-MCP-STORE-N1: empty segments, dot segments and other characters are rejected."""
    with raises(BadInputError, "key.invalid", key=key):
        keys.validate_key(key)


@pytest.mark.parametrize("bucket", ["abc", "a.b-c", "0" * 63])
def test_validate_bucket_accepts(bucket: str) -> None:
    """UC-MCP-OBJ-01: S3 bucket rule."""
    assert keys.validate_bucket(bucket) == bucket


@pytest.mark.parametrize("bucket", ["ab", "Abc", "-ab", "ab-", "0" * 64])
def test_validate_bucket_rejects(bucket: str) -> None:
    """UC-MCP-OBJ-N1: invalid bucket names are bad input."""
    with raises(BadInputError, "bucket.invalid", bucket=bucket):
        keys.validate_bucket(bucket)


def test_etag_is_sha256_hex() -> None:
    assert keys.etag(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


# locale --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "tag"),
    [
        ("es_MX.UTF-8", "es-MX"),
        ("EN", "en"),
        ("pt-br", "pt-BR"),
        ("", ""),
        ("de.UTF-8", "de"),
        ("-x", "X"),
        ("zh_hant_tw", "zh-HANT-TW"),
    ],
)
def test_normalize_tag(raw: str, tag: str) -> None:
    """UC-MCP-I18N-01: POSIX locale names normalise to BCP 47 tags."""
    assert locale.normalize_tag(raw) == tag


def test_fallback_chain_and_candidates() -> None:
    assert locale.candidates("es_MX") == ["es-MX", "es"]
    assert locale.candidates("pt_BR_x") == ["pt-BR-X", "pt"]
    assert locale.fallback_chain("es_MX") == ["es-MX", "es", "en"]
    assert locale.fallback_chain("en") == ["en"]


def test_negotiate() -> None:
    """UC-MCP-I18N-01: first accepted tag (exact, then base) wins; default is en."""
    assert locale.negotiate(["fr", "es-MX"], {"en", "es"}) == "es"
    assert locale.negotiate(["es-MX"], {"es-MX", "es"}) == "es-MX"
    assert locale.negotiate(["fr"], {"de"}) == "en"


def test_render() -> None:
    assert locale.render("Hi {name}, {name}!", {"name": "A"}) == "Hi A, A!"
    assert locale.render("no vars", {}) == "no vars"


def test_render_missing_var() -> None:
    """UC-MCP-I18N-N1: a missing placeholder value is bad input."""
    with raises(BadInputError, "locale.missing_var", name="name"):
        locale.render("Hi {name}", {})


def test_lookup_walks_chain() -> None:
    bundles = {"es": {"a": "uno {x}"}, "en": {"a": "one", "b": "two"}}
    assert locale.lookup(bundles.get, "es-MX", "a", {"x": "1"}) == "uno 1"
    assert locale.lookup(bundles.get, "es-MX", "b", {}) == "two"


def test_lookup_missing_key() -> None:
    """UC-MCP-I18N-N1: a key missing in the whole chain is a missing resource."""
    with raises(MissingError, "locale.missing_key", key="zzz"):
        locale.lookup({"en": {"a": "1"}}.get, "fr", "zzz", {})


def test_validate_bundle() -> None:
    assert locale.validate_bundle({"a": "b"}, "en") == {"a": "b"}
    bad: object
    for bad in ([], {"a": 1}, None):
        with raises(BadInputError, "locale.bad_bundle", tag="en"):
            locale.validate_bundle(bad, "en")


def test_shipped_bundles_cover_every_message() -> None:
    """UC-MCP-I18N-01: en.json equals the built-in bundle and es.json has the same keys."""
    english = json.loads((LOCALES / "en.json").read_text(encoding="utf-8"))
    spanish = json.loads((LOCALES / "es.json").read_text(encoding="utf-8"))
    assert english == EN
    assert sorted(spanish) == sorted(EN)


# secrets -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "masked"), [("", "****"), ("12345678", "****"), ("123456789", "1234****")]
)
def test_secret_masks_everywhere(value: str, masked: str) -> None:
    """UC-MCP-SECRETS-01: str and repr are masked; reveal returns the value."""
    secret = secrets.Secret(value)
    assert (str(secret), repr(secret), secret.reveal()) == (masked, masked, value)
    assert f"{secret}" == masked


def test_parse_env_file() -> None:
    """UC-MCP-SECRETS-01: export, comments, blanks and quotes, no interpolation."""
    text = "\n".join(
        [
            "# comment",
            "",
            "A=1",
            "export B=x y",
            "export C='quoted value'",
            'D="dq"',
            "E=$A",
            "F=''",
            "G='",
            "H='mixed\"",
            "  I=spaced  ",
        ]
    )
    assert secrets.parse_env_file(text) == {
        "A": "1",
        "B": "x y",
        "C": "quoted value",
        "D": "dq",
        "E": "$A",
        "F": "",
        "G": "'",
        "H": "'mixed\"",
        "I": "spaced",
    }


@pytest.mark.parametrize(("text", "line"), [("A=1\nnot a line", "2"), ("1A=x", "1")])
def test_parse_env_file_malformed(text: str, line: str) -> None:
    """UC-MCP-SECRETS-N1: a malformed line reports its number only."""
    with raises(BadInputError, "secret.malformed_line", line=line):
        secrets.parse_env_file(text)


def test_parse_vault_shape() -> None:
    document = {"app/db": {"data": {"data": {"password": "pw"}, "metadata": {"version": 1}}}}
    assert secrets.parse_vault_shape(json.dumps(document)) == {"app/db": {"password": "pw"}}


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        '"x"',
        '{"p": 1}',
        '{"p": {"data": {}}}',
        '{"p": {"data": {"data": []}}}',
        '{"p": {"data": {"data": {"k": 1}}}}',
    ],
)
def test_parse_vault_shape_malformed(text: str) -> None:
    """UC-MCP-SECRETS-N1: malformed JSON or shape is bad input."""
    with raises(BadInputError, "secret.malformed_file"):
        secrets.parse_vault_shape(text)


def test_split_name() -> None:
    assert secrets.split_name("app/db#password") == ("app/db", "password")
    assert secrets.split_name("a#b#c") == ("a#b", "c")
    for bad in ("nohash", "#key", "path#"):
        with raises(BadInputError, "secret.bad_name", name=bad):
            secrets.split_name(bad)


# token ---------------------------------------------------------------------

KEY = HMAC_KEY.encode()


def verify(raw: str, now: float = 1000.0) -> dict[str, Any]:
    return token.verify_hs256(raw, KEY, ISSUER, ISSUER, now)


def test_verify_valid_token() -> None:
    """UC-MCP-TOKEN-01: a well-signed HS256 token returns its claims."""
    claims = good_claims(nbf=1000, aud=["other", ISSUER])
    assert verify(make_token(claims)) == claims
    assert verify(make_token(good_claims(exp=1000.5))) == good_claims(exp=1000.5)


@pytest.mark.parametrize(
    "raw",
    [
        "a.b",
        "a.b.c.d",
        f"{b64(b'not json')}.{b64(b'{}')}.x",
        f"{b64(b'[]')}.{b64(b'{}')}.x",
        f"{b64(b'{}')}.{b64(b'[1]')}.x",
        f"{b64(b'{}')}.{b64(b'{}')}.a",
    ],
)
def test_verify_malformed(raw: str) -> None:
    """UC-MCP-TOKEN-N1: not three base64url JSON segments is bad input."""
    with raises(BadInputError, "token.malformed"):
        verify(raw)


@pytest.mark.parametrize(
    "claims", [good_claims(exp="soon"), good_claims(nbf="later"), {"iss": ISSUER, "aud": ISSUER}]
)
def test_verify_malformed_times(claims: dict[str, Any]) -> None:
    with raises(BadInputError, "token.malformed"):
        verify(make_token(claims))


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        (make_token(good_claims(), header={"alg": "none"}), "token.bad_alg"),
        (make_token(good_claims(), header={"alg": "HS512"}), "token.bad_alg"),
        (make_token(good_claims(), header={}), "token.bad_alg"),
        (make_token(good_claims(), key="other-key-not-real"), "token.bad_signature"),
        (make_token(good_claims(exp=999)), "token.expired"),
        (make_token(good_claims(exp=1000)), "token.expired"),
        (make_token(good_claims(nbf=1000.5)), "token.not_yet_valid"),
        (make_token(good_claims(iss="evil")), "token.bad_issuer"),
        (make_token(good_claims(aud="other")), "token.bad_audience"),
        (make_token(good_claims(aud=["other"])), "token.bad_audience"),
        (make_token(good_claims(aud=f"x{ISSUER}x")), "token.bad_audience"),
    ],
)
def test_verify_rejected(raw: str, key: str) -> None:
    """UC-MCP-TOKEN-N1: alg, signature, time, issuer and audience failures are compliance."""
    with raises(ComplianceError, key):
        verify(raw)


def test_verify_padding_lengths() -> None:
    for subject in ("a", "ab", "abc", "abcd"):
        claims = good_claims(sub=subject)
        assert verify(make_token(claims)) == claims


# completion ----------------------------------------------------------------

REQUEST = completion.CompletionRequest(
    "m", (completion.Message("system", "be brief"), completion.Message("user", "hello")), 5
)
RESPONSE = {
    "text": "hi",
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 1, "output_tokens": 2},
}


def test_request_document() -> None:
    assert completion.request_document(REQUEST) == {
        "model": "m",
        "messages": (
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hello"},
        ),
        "max_tokens": 5,
    }


def test_parse_response() -> None:
    """UC-MCP-LLM-01: a response maps to text, stop reason and usage."""
    assert completion.parse_response(RESPONSE) == completion.CompletionResponse(
        "hi", "end_turn", completion.Usage(1, 2)
    )


@pytest.mark.parametrize(
    "document",
    [
        None,
        [],
        {"text": "hi", "stop_reason": "x"},
        {**RESPONSE, "text": 1},
        {**RESPONSE, "stop_reason": None},
        {**RESPONSE, "usage": []},
        {**RESPONSE, "usage": {"input_tokens": 1}},
        {**RESPONSE, "usage": {"input_tokens": "1", "output_tokens": 2}},
        {**RESPONSE, "usage": {"input_tokens": 1, "output_tokens": "2"}},
    ],
)
def test_parse_response_malformed(document: object) -> None:
    """UC-MCP-LLM-N1: malformed response is bad input."""
    with raises(BadInputError, "llm.malformed"):
        completion.parse_response(document)


def test_last_user_message() -> None:
    request = completion.CompletionRequest(
        "m", (completion.Message("user", "first"), completion.Message("assistant", "x")), 1
    )
    assert completion.last_user_message(request) == "first"
    assert completion.last_user_message(REQUEST) == "hello"


def test_match_fixture() -> None:
    other = json.dumps({"match": "other", "response": {}})
    hit = json.dumps({"match": "hello", "response": RESPONSE})
    later = json.dumps({"match": "hello", "response": {**RESPONSE, "text": "later"}})
    text = f"{other}\n\n   \n{hit}\n{later}\n"
    assert completion.match_fixture(text, REQUEST).text == "hi"


def test_match_fixture_no_match() -> None:
    """UC-MCP-LLM-N1: no matching transcript line is a missing resource."""
    with raises(MissingError, "llm.no_match"):
        completion.match_fixture(json.dumps({"match": "x", "response": RESPONSE}), REQUEST)


@pytest.mark.parametrize("line", ["{", '{"response": {}}', '{"match": 1}', '{"match": "hello"}'])
def test_match_fixture_malformed(line: str) -> None:
    with raises(BadInputError, "llm.malformed"):
        completion.match_fixture(line, REQUEST)
