"""#1888 (Refs #1886): the secret scan treats every key name that fix added (auth, credential(s),
cred(s), bearer, userinfo, session, cookie) as a secret name. At the end of a name it counts in any
letter case, with any ``-``/``_`` spacing, a glued prefix, a plural, trailing digits or a qualifier
such as ``_value``; as its own separator or camelCase piece it counts with other pieces after it.
The control: a name built of ordinary words that hold no credential word stays non-secret."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from experimental.pause.secrets_scan import scan

_KEYS = (
    "auth",
    "credential",
    "credentials",
    "cred",
    "creds",
    "bearer",
    "userinfo",
    "session",
    "cookie",
)
_PREFIX = st.sampled_from(("", "my", "db", "app", "x", "http", "user"))
_QUALIFIERS = ("", "value", "hash", "old", "new", "prod", "dev", "test", "base", "pem", "v2", "7")
_AFTER = st.sampled_from(("file", "name", "dir", "store", "data", "path"))
_SEP = st.sampled_from(("", "_", "-"))
# the value rules of the scan: quoted 6+ characters, or 16+ unquoted
_VALUE = st.one_of(
    st.from_regex(r"[a-z]{4}[0-9]{4,12}", fullmatch=True).map(lambda v: f'"{v}"'),
    st.from_regex(r"[a-z]{10}[0-9]{6,14}", fullmatch=True),
)
# (template, category the scan reports)
_FORMS = (
    ("{n}={v}", "assigned_secret"),
    ("{n}: {v}", "assigned_secret"),
    ("{n} := {v}", "assigned_secret"),
    ("{n} => {v}", "assigned_secret"),
    ('{{"{n}": {v}}}', "assigned_secret"),
    ("--{n} {v}", "flag_secret"),
    ("--{n}={v}", "flag_secret"),
)
_FIXED = '"abcd1234"'


@st.composite
def _name_ending_in(draw, word: str) -> str:
    """A name that ends in ``word``: prefix, spacing inside it, plural, qualifier, any case."""
    spaced = word[0] + "".join(draw(_SEP) + ch for ch in word[1:])
    plural = draw(st.sampled_from(("", "s")))
    qualifier = draw(st.sampled_from(_QUALIFIERS))
    name = draw(_PREFIX) + draw(_SEP) + spaced + plural + draw(_SEP) + qualifier
    upper = draw(st.lists(st.booleans(), min_size=len(name), max_size=len(name)))
    name = "".join(c.upper() if up else c for c, up in zip(name, upper, strict=True))
    return name.strip("-") or word


@st.composite
def _name_with_piece(draw, word: str) -> str:
    """``word`` as its own piece with another piece after it, so it is not the end of the name."""
    pieces = [p for p in (draw(_PREFIX), word + draw(st.sampled_from(("", "s")))) if p]
    pieces.append(draw(_AFTER))
    style = draw(st.sampled_from(("snake", "upper", "kebab", "camel")))
    if style == "camel":
        return pieces[0] + "".join(p.capitalize() for p in pieces[1:])
    if style == "kebab":
        return "-".join(pieces)
    joined = "_".join(pieces)
    return joined.upper() if style == "upper" else joined


@st.composite
def _secret_line(draw, names) -> tuple[str, str]:
    word = draw(st.sampled_from(_KEYS))
    template, category = draw(st.sampled_from(_FORMS))
    return template.format(n=draw(names(word)), v=draw(_VALUE)), category


@given(case=_secret_line(_name_ending_in))
@example(case=(f"auth={_FIXED}", "assigned_secret"))
@example(case=(f"credential={_FIXED}", "assigned_secret"))
@example(case=(f"credentials={_FIXED}", "assigned_secret"))
@example(case=(f"cred={_FIXED}", "assigned_secret"))
@example(case=(f"creds={_FIXED}", "assigned_secret"))
@example(case=(f"bearer={_FIXED}", "assigned_secret"))
@example(case=(f"userinfo={_FIXED}", "assigned_secret"))
@example(case=(f"session={_FIXED}", "assigned_secret"))
@example(case=(f"cookie={_FIXED}", "assigned_secret"))
@example(case=(f"--My-User_Info-v2 {_FIXED}", "flag_secret"))
def test_a_name_ending_in_an_added_key_is_a_secret(case):
    text, category = case
    assert category in scan(text), f"not refused: {text!r} -> {scan(text)}"


@given(case=_secret_line(_name_with_piece))
@example(case=(f"auth_file={_FIXED}", "assigned_secret"))
@example(case=(f"credential_file={_FIXED}", "assigned_secret"))
@example(case=(f"CREDENTIALS_PATH={_FIXED}", "assigned_secret"))
@example(case=(f"cred-store: {_FIXED}", "assigned_secret"))
@example(case=(f"credsFile={_FIXED}", "assigned_secret"))
@example(case=(f"--bearer-data {_FIXED}", "flag_secret"))
@example(case=(f"userinfo_name={_FIXED}", "assigned_secret"))
@example(case=(f"mySessionStore={_FIXED}", "assigned_secret"))
@example(case=(f"cookie_dir={_FIXED}", "assigned_secret"))
def test_an_added_key_as_its_own_piece_is_a_secret(case):
    text, category = case
    assert category in scan(text), f"not refused: {text!r} -> {scan(text)}"


_HELD = (*_KEYS, "key", "token", "secret", "pass", "pwd")
_ORDINARY = st.from_regex(r"[a-z]{1,8}", fullmatch=True).filter(
    lambda w: not any(k in w for k in _HELD)
)


@given(
    words=st.lists(_ORDINARY, min_size=1, max_size=3),
    sep=_SEP,
    form=st.sampled_from(_FORMS),
    value=_VALUE,
)
@example(words=["color", "name"], sep="_", form=_FORMS[0], value=_FIXED)
@example(words=["health"], sep="", form=_FORMS[5], value=_FIXED)
def test_a_name_of_ordinary_words_is_not_a_secret(words, sep, form, value):
    name = sep.join(words)
    if any(k in name.replace("_", "").replace("-", "") for k in _HELD):
        return  # two ordinary words may spell a key where they join
    text = form[0].format(n=name, v=value)
    assert scan(text) == [], f"refused: {text!r}"
