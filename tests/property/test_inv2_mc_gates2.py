"""inv2-mc (part 2): NC-008, closed request schema. Labels live in mc.json."""

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from cairnwork import intake_request

SET = settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))  # pyright: ignore[reportArgumentType]
GOOD = "a" * 40


# NC-008 : closed request schema, fail closed with IntakeRefused only --------------------------
def _payload():
    return {
        "idempotency_key": "k",
        "card_hash": "c",
        "title": "t",
        "instructions": "i",
        "repo": "/r",
        "base_commit": GOOD,
        "allowed_files": ["src/a.py"],
        "verifiers": [["v1", ["python3", "-m", "pytest", "-q", "tests/test_x.py"]]],
    }


json_vals = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=5)),
    lambda k: st.lists(k, max_size=3) | st.dictionaries(st.text(max_size=3), k, max_size=3),
    max_leaves=5,
)


@SET
@given(
    key=st.sampled_from(sorted(intake_request.FIELDS | {"test_commit", "origin_url", "zzz"})),
    val=json_vals,
    drop=st.booleans(),
)
def test_nc008_task_from_payload_is_closed_and_total(key, val, drop):
    payload = _payload()
    if drop:
        payload.pop(key, None)
    else:
        payload[key] = val
    try:
        task = intake_request.task_from_payload(payload)
    except intake_request.IntakeRefused:
        return
    assert set(payload) <= intake_request.FIELDS | {"test_commit"}
    assert isinstance(task.allowed_files, tuple) and all(
        isinstance(f, str) for f in task.allowed_files
    )
