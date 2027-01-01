"""#1830 (Refs #1826) as a property: ``listing()`` trusts neither field. Reasons are cleaned as
argv is, bytes read as their UTF-8 text, any other non-text item is hidden, and at most MAX_LISTED
items are shown. (Cleaning of text argv items is in regressions/test_regr_text_and_masking.py.)"""

from __future__ import annotations

import unicodedata

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.survivor_argv import MAX_LISTED, Survivors, listing

_FIELD = st.sampled_from(["argv", "reasons"])
_LABEL = {"argv": "argv", "reasons": "reason"}
_HOSTILE = st.sampled_from(["::error::", "##[", "];[", "\x1b[31m", "\x00\n", "\u202e", "\u2028"])
_OTHER = st.one_of(st.none(), st.integers(), st.floats(), st.tuples(st.text()), st.just(object()))


def _shown(field: str, items) -> str:
    """listing() of one field; a raise is returned as text, so it fails the assertion."""
    try:
        return listing(Survivors(1, **{field: tuple(items)}))
    except Exception as exc:  # noqa: BLE001 - "never raises" is part of the property
        return f"raised {type(exc).__name__}: {exc}"


def _body(field: str, out: str) -> str:
    head = f" ({_LABEL[field]}: "
    assert out.startswith(head) and out.endswith(")"), out
    return out[len(head) : -1]


@given(_HOSTILE, st.text(max_size=400))
@example("::error::", "x")  # the bug: a reason reached the log as written
@example("\x1b[31m", "y" * 5000)
def test_a_reason_is_cleaned_and_bounded(marker, tail):
    body = _body("reasons", _shown("reasons", [marker + tail]))
    assert not [c for c in body if c in "[];:"], repr(body)
    assert not [c for c in body if unicodedata.category(c)[0] == "C"], repr(body)
    assert "\u2028" not in body and "\u2029" not in body, repr(body)
    assert len(body) <= 203, len(body)  # ITEM_CHARS (200) and the "..." mark


@given(_FIELD, st.binary(min_size=1, max_size=300))
@example("argv", b"python -m pytest")  # the bug: join() raised on a bytes item
@example("reasons", b"\xff\x00::")
def test_bytes_read_as_their_utf8_text(field, raw):
    assert _shown(field, [raw]) == _shown(field, [raw.decode("utf-8", "replace")])


@given(_FIELD, _OTHER)
@example("argv", None)
@example("reasons", 7)
def test_any_other_item_is_hidden(field, item):
    assert _shown(field, [item, "git"]) == f" ({_LABEL[field]}: (argv hidden), git)"


@given(_FIELD, st.integers(1, 60))
@example("argv", MAX_LISTED + 1)  # the bug: every item was shown
@example("reasons", 1000)
def test_at_most_max_listed_items_are_shown(field, count):
    items = [f"w{n}" for n in range(count)]
    assert _body(field, _shown(field, items)) == ", ".join(items[:MAX_LISTED])
