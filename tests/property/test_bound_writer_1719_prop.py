"""#1719 (Refs #1347) as a property. A file writer that reaches a name through any binding form
(loop, comprehension, ``with``, ``match`` subject, parameter default), where the call detector
cannot follow it, makes an added import-path edit a run-time shadow, as ``w = shutil.copy``
does. The same forms holding only readers, or only the result of a call, do not."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.candidate_alias import runtime_shadow_added

# {v} is the bound value, {n} the name it is bound to
FORMS = [
    "for {n} in ({v},):\n    {n}('a', 'b')",
    "async def f():\n    async for {n} in one({v}):\n        {n}('a', 'b')",
    "[{n}('a', 'b') for {n} in [{v}]]",
    "{{{n}('a', 'b') for {n} in [{v}]}}",
    "{{{n}: 1 for {n} in [{v}]}}",
    "list({n}('a', 'b') for {n} in [{v}])",
    "with ctx({v}) as {n}:\n    {n}('a', 'b')",
    "with ctx(1) as a, ctx({v}) as {n}:\n    {n}('a', 'b')",
    "async def f():\n    async with ctx({v}) as {n}:\n        {n}('a', 'b')",
    "match {v}:\n    case {n}:\n        {n}('a', 'b')",
    "def f({n}={v}):\n    {n}('a', 'b')",
    "def f(*, k, {n}={v}):\n    {n}('a', 'b')",
    "async def f({n}={v}):\n    {n}('a', 'b')",
    "f = lambda {n}={v}: {n}('a', 'b')",
]
WRITERS = [
    ("import shutil", "shutil.copy"),
    ("import shutil", "shutil.move"),
    ("import os", "os.replace"),
    ("import os", "os.link"),
    ("from shutil import copyfileobj", "copyfileobj"),
    ("", "open"),
]
NOT_WRITERS = [
    ("import io", "io.open"),
    ("import os", "os.write"),
    ("", "len"),
    ("", "open('f')"),  # ``open`` is called here, not carried into the name
]
NAMES = st.sampled_from(["w", "op", "f1"])


def _shadow(form: str, bound: tuple[str, str], name: str) -> bool:
    head, value = bound
    body = form.format(n=name, v=value)
    source = f"import sys\n{head}\n{body}\nsys.path.insert(0, 'deep')\n"
    return runtime_shadow_added(None, source.encode())


@given(st.sampled_from(FORMS), st.sampled_from(WRITERS), NAMES)
@example(FORMS[0], WRITERS[0], "w")  # the bug: ``for w in (shutil.copy,)``
@example(FORMS[6], WRITERS[0], "w")
@example(FORMS[9], WRITERS[0], "w")
@example(FORMS[10], WRITERS[0], "w")
@example(FORMS[2], WRITERS[5], "w")
def test_a_writer_bound_without_an_assignment_is_still_a_write(form, writer, name):
    got = _shadow(form, writer, name)
    assert got is True, f"{writer[1]} through {form!r}: {got!r}"


@given(st.sampled_from(FORMS), st.sampled_from(NOT_WRITERS), NAMES)
@example(FORMS[6], NOT_WRITERS[3], "w")
def test_the_same_forms_without_a_writer_are_not_a_write(form, reader, name):
    got = _shadow(form, reader, name)
    assert got is False, f"{reader[1]} through {form!r}: {got!r}"
