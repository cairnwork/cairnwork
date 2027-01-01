"""#2112 (Issue #2096): the stdlib-alias gate judges a link target under both host semantics, one
that folds names (case, NFC/NFD, sharp s) and one that keeps them exact."""

from __future__ import annotations

import unicodedata
from types import SimpleNamespace

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork import candidate_stdlib_alias as alias

LINK, FILE = "120000", "100644"
ALIAS = "pkg/json.py"  # the standard-library-named link
DIRS = ["", "../pkg/", "../PKG/"]  # how a target reaches the directory it is already in
FILES = ["impl.py", "straße.py", "é.py"]


def _spell(name: str, how: str) -> str:
    return {
        "exact": name,
        "upper": name.upper(),
        "title": name.title(),
        "nfd": unicodedata.normalize("NFD", name),
        "ss": name.replace("ß", "ss"),
        "missing": "gone_" + name,
    }[how]


targets = st.tuples(
    st.sampled_from(DIRS),
    st.sampled_from(["exact", "upper", "title", "nfd", "ss", "missing"]),
)


def _reached(prefix: str, spelled: str, name: str, blob: str, folding: bool) -> str | None:
    """The reference model of one host: the blob that ``prefix + spelled`` names, or None."""

    def key(text: str) -> str:
        return unicodedata.normalize("NFC", text).casefold() if folding else text

    same_dir = prefix == "" or key(prefix) == key("../pkg/")
    return blob if same_dir and key(spelled) == key(name) else None


@settings(deadline=None)
@given(st.sampled_from(FILES), targets, targets, st.booleans())
@example("impl.py", ("", "exact"), ("", "title"), False)  # only an exact host loses the module
@example("impl.py", ("", "title"), ("", "exact"), False)  # only an exact host gains it
@example("impl.py", ("", "title"), ("", "title"), True)  # only a folding host sees the edit
@example("impl.py", ("", "exact"), ("../PKG/", "exact"), False)
@example("é.py", ("", "exact"), ("", "nfd"), False)
@example("straße.py", ("", "exact"), ("", "ss"), False)
@example("impl.py", ("", "exact"), ("", "exact"), True)  # both hosts see the edit
@example("impl.py", ("", "missing"), ("", "missing"), True)  # neither host reaches it
def test_a_change_either_host_semantics_sees_is_reported(
    name: str, old: tuple[str, str], new: tuple[str, str], edited: bool
) -> None:
    """A stdlib-named link is reported exactly when a folding host or an exact host reaches
    different code after the candidate's change, with the reason each such host gives."""
    old_blob, new_blob = "blob-1", "blob-2" if edited else "blob-1"
    old_text, new_text = (prefix + _spell(name, how) for prefix, how in (old, new))
    expected = set()
    for folding in (True, False):
        was = _reached(old[0], _spell(name, old[1]), name, old_blob, folding)
        now = _reached(new[0], _spell(name, new[1]), name, new_blob, folding)
        if was != now:
            reason = alias._CHANGED if now else alias._REMOVED
            expected.add((ALIAS, reason.format(ALIAS)))

    path = f"pkg/{name}"
    after = {path: (FILE, new_blob), ALIAS: (LINK, "link-new" if old_text != new_text else "link")}
    links = {after[ALIAS][1]: new_text.encode(), "link": old_text.encode()}
    changes = []
    if old_text != new_text:
        changes.append(SimpleNamespace(path=ALIAS, before_oid="link", before_mode=LINK))
    if edited:
        changes.append(SimpleNamespace(path=path, before_oid=old_blob, before_mode=FILE))
    own = {change.path for change in changes}
    with pytest.MonkeyPatch.context() as patch:  # the git reads; the judging is the real code
        patch.setattr(alias, "_entries", lambda repo, commit: dict(after))
        patch.setattr(alias, "_read_targets", lambda repo, oids: {o: links[o] for o in oids})
        found = alias.stdlib_alias_changes(None, "candidate", changes, own, frozenset({"json"}))

    assert {(visible, reason) for visible, reason, _where in found} == expected
    assert len(found) == len(set(found))  # a report both semantics make is listed once
