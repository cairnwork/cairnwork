"""#2047 review round 7 (xfam r7): a doctest encoding that only pytest can resolve (a codec a
candidate conftest registers at runtime, or a name no stdlib codec knows) fails closed; probing
reads text codecs only (a byte-to-byte codec never crashes a scan); identical decoded text is
parsed once. Shapes only; synthetic repos, verdicts via the shared harness."""

from __future__ import annotations

import base64
import codecs
import doctest
from pathlib import Path

from test_candidate_narrow_1941 import verdict

from cairnwork import candidate_txt_doctest as mod

P = ">>> import sys\n>>> sys.path.insert(0, '.')\n"
# The same doctest with `>` written as byte 0x01: only a codec registered at runtime reads it
X_MAP_DOC = P.replace(">", "\x01").encode("latin-1")
SBASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}
REGISTER_CONFTEST = (
    "import codecs\n"
    "codecs.register(lambda name: None)\n"
    "def pytest_configure(config):\n"
    "    config._inicache['doctest_encoding'] = 'x-map'\n"
    "    config.option.doctestglob = ['*.rst']\n"
)


def _check(base, cand):
    cand = {**cand, "deep/calc.py": "VALUE = 2\n"}
    return verdict({**SBASE, **base}, cand, list(cand), {"tests/test_n.py": "import calc\n"})


def _text_codecs():
    names = set(mod._stdlib_codec_names()) | set(mod._PROBE_HEAD)
    out = []
    for name in sorted(names):
        try:
            if codecs.lookup(name)._is_text_encoding:
                out.append(name)
        except LookupError:
            pass
    return out


def test_probe_encodings_are_text_codecs_only():
    """Byte-to-byte codecs (base64_codec, hex_codec, ...) are never probed (r7 finding 2)."""
    not_text = [e for e in mod._PROBE_ENCODINGS if not codecs.lookup(e)._is_text_encoding]
    assert not_text == []


def test_base64_text_does_not_crash_the_probe(monkeypatch):
    """A file whose bytes are base64 of a doctest: the base64 probe decodes to bytes and must not
    raise out of the scan (r7 finding 2). No text encoding reads examples, so none found."""
    raw = base64.encodebytes(P.encode("ascii"))
    monkeypatch.setattr(mod, "read_git_bytes", lambda *a: raw)
    assert mod._example_encodings(Path("."), "c", "tests/test_b64.txt", "utf-8-sig") == []


def test_base64_text_file_is_accepted_end_to_end():
    raw = base64.encodebytes(P.encode("ascii"))
    assert _check({}, {"tests/test_b64.txt": raw}) == "ACCEPTED"


def test_parses_each_distinct_decoded_text_once(monkeypatch):
    """Identical decoded text is parsed once (r7 finding 4): the parser runs once per distinct
    text, not once per probed codec."""
    raw = P.encode("utf-8")
    texts = set()
    for enc in dict.fromkeys(("utf-8-sig", *mod._PROBE_ENCODINGS)):
        try:
            texts.add(raw.decode(enc))
        except (LookupError, ValueError):
            pass
    calls = []
    real = doctest.DocTestParser.get_examples

    def counting(self, string, *args, **kwargs):
        calls.append(string)
        return real(self, string, *args, **kwargs)

    monkeypatch.setattr(doctest.DocTestParser, "get_examples", counting)
    monkeypatch.setattr(mod, "read_git_bytes", lambda *a: raw)
    mod._example_encodings(Path("."), "c", "tests/test_a.txt", "utf-8-sig")
    assert len(calls) == len(set(calls))
    assert len(calls) <= len(texts)


def test_registered_codec_conftest_refused():
    """A candidate conftest registers a codec and names it as doctest_encoding; the doc's examples
    are only in that codec, which no stdlib probe reads (r7 finding 1, the concrete case)."""
    assert _check(
        {"conftest.py": REGISTER_CONFTEST},
        {"docs/a.rst": X_MAP_DOC},
    ).startswith("REFUSED")


def test_unknown_ini_encoding_refused():
    """The configured doctest_encoding names no stdlib text codec; examples exist only in it."""
    assert _check(
        {
            "pytest.ini": "[pytest]\naddopts = -o doctest_encoding=x-unknown\n",
            "conftest.py": (
                "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n"
            ),
        },
        {"docs/a.rst": X_MAP_DOC},
    ).startswith("REFUSED")


def test_honest_utf8_conftest_encoding_accepted():
    """A conftest names a stdlib encoding and registers nothing: the honest case stays accepted."""
    assert (
        _check(
            {
                "conftest.py": (
                    "def pytest_configure(config):\n"
                    "    config._inicache['doctest_encoding'] = 'utf-8'\n"
                    "    config.option.doctestglob = ['*.rst']\n"
                )
            },
            {"docs/a.rst": b">>> import json\n>>> json.dumps(1)\n"},
        )
        == "ACCEPTED"
    )


def test_text_codec_set_excludes_byte_codecs():
    assert "base64_codec" not in _text_codecs()
    assert "utf-16-le" in _text_codecs()
