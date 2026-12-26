"""#2215 (#1888): a placeholder followed by another argument or word is still a placeholder."""

from __future__ import annotations

import pytest

from experimental.pause.secrets_scan import Scanner


@pytest.mark.parametrize(
    "text",
    [
        "curl --cookie <cookie> https://example.com",
        "tool --session $SESSION --verbose",
        "SESSION=${SESSION} ./run.sh",
        "Set auth=<token> before running.",
        'curl --cookie "<cookie>" https://example.com/api/v1',
        "curl --cookie <cookie> -v http://localhost:8000/login",
        "tool --session ${SESSION} --dry-run -v",
        "cookie=$COOKIE python app.py",
        "Set --auth <token>, then retry.",
        "Pass --session <session-id> to resume the run.",
        "(run with --cookie <cookie> --insecure)",
    ],
)
def test_placeholder_with_ordinary_arguments_or_prose_passes(text: str) -> None:
    assert not Scanner().scan(text)


_S = "hunter2hunter2"


@pytest.mark.parametrize(
    "tail",
    [
        _S,
        f" {_S}",
        f" --verbose {_S}",
        f" --password {_S}",
        f" --token={_S}",
        f" password={_S}",
        " 'correcthorse'",
        ' "correcthorse"',
        " correcthorsebatterystaple",
        " Xk9fQ2",
        " aGVsbG8gd29ybGQ",
        " qZrTpLmNvB",
        f" https://user:{_S}@example.com",
        f" https://example.com/?k={_S}",
        f" https://example.com/{_S}",
        f" ./{_S}",
        " || echo",
        " + extra",
        " \\",
        " = other",
        " -pmysecret",
        " password swordfish",
        " password: swordfish",
        " token abcdefghijkl",
        " Bearer abcdefghijkl",
        " https://a8f3k29dk3jf83jd73hf8.example.com",
        " https://x.a8f3k29dk3jf.example.com/login",
    ],
)
@pytest.mark.parametrize("head", ["cookie = <cookie>", "SESSION=${SESSION}", "--auth $AUTH"])
def test_a_secret_or_code_beside_a_placeholder_is_still_refused(head: str, tail: str) -> None:
    assert Scanner().scan(head + tail), (head, tail)


@pytest.mark.parametrize(
    "text",
    [
        'session = os.getenv("S") --verbose',
        'cookie = os.environ["C"] then',
        "auth = load_it() then",
        "password = <x> --verbose",
        "session_token=<x> ./run.sh",
    ],
)
def test_code_lookups_and_old_words_keep_their_old_verdict(text: str) -> None:
    assert Scanner().scan(text)
