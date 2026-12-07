"""F08 name-key and message properties of the shadow gate (public entries only).

``find_shadow_file`` compares module names on both normalisation keys (an NFD and an NFC spelling
of one name are one file on APFS, #1714); ``refuse_new_sys_path_mutation`` escapes the paths it
quotes with ``repr`` (#1184). Synthetic repositories only.
"""

from __future__ import annotations

import unicodedata

from hypothesis import given, settings
from hypothesis import strategies as st

from f08_common import base_and_candidate, need, sys_path_verdict

PROP_SETTINGS = settings(max_examples=25, deadline=None)
_ACCENTED = ["café", "naïve", "señor", "über", "résumé"]


@PROP_SETTINGS
@given(
    st.sampled_from(_ACCENTED),
    st.sampled_from(["NFC", "NFD"]),
    st.sampled_from(["NFC", "NFD"]),
    st.booleans(),
)
def test_member_edit_is_a_shadow_when_another_dir_imports_its_name_in_either_unicode_spelling(
    name, import_form, file_form, same_name
):
    """An NFC and an NFD spelling of one name are one file on APFS: a package member imported by
    its name from another directory is a shadow whichever spelling each side uses; a different
    name (here the accent stripped) is not."""
    find = need("cairnwork.candidate_shadow", "find_shadow_file")
    imported = unicodedata.normalize(import_form, name)
    plain = unicodedata.normalize("NFD", name)[0:1] + "".join(
        c for c in unicodedata.normalize("NFD", name)[1:] if c.isascii()
    )
    filed = unicodedata.normalize(file_form, name if same_name else plain)
    path = f"a/{filed}.py"
    base = {"a/__init__.py": "", path: "X = 1\n", "b/x.py": f"import {imported}\n"}
    repo, base_commit, cand = base_and_candidate(base, {path: "X = 2\n"})
    found = find(repo, cand, None, {path: "MODIFY"}, base_commit)
    assert (found == path) == same_name


@PROP_SETTINGS
@given(st.text(alphabet=["a", "b", " ", "'", '"', "\\", "\t", "é"], min_size=0, max_size=4))
def test_rejection_message_quotes_the_path_escaped(stem):
    """The refusal names the offending path as its repr, so a path cannot forge message text."""
    path = f"m{stem}.py"
    body = "import sys\nsys.modules['x'] = None\n"
    reason = sys_path_verdict({"pkg/__init__.py": ""}, {path: body})
    assert reason
    assert f"{path!r}:" in reason
