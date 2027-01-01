"""#2042: whether a test commit has a source before it is burned. One decision for both paths: the
worker path (pipeline_judge.tests_unused) and the verify path (verify_candidate_checks) refuse
here, while the commit is still unused, rather than after the burn."""

from typing import Any

from cairnwork import gitprobe

NOT_CONFIGURED_DETAIL = (
    "no verifier-owned origin configured: set origin_url in the state config.json, or "
    "import the tests first (cairnwork-verify import-tests); the repo's own remote "
    "is not used. The test commit was not consumed: retry with the same one."
)
UNREACHABLE_DETAIL = (
    "the verifier-owned origin (origin_url in the state config.json) could not be reached to "
    "fetch the test commit: fix origin_url or the network. The test commit was not consumed: "
    "retry with the same one."
)


def source_problem(task: Any) -> tuple[str, str] | None:
    """None when the test commit can be had: the store holds it (no network), or origin_url is set
    and answers. Otherwise (code, detail): no origin and no stored copy, or an origin that does not
    answer. The probe runs only when the store lacks the commit."""
    store = task.test_store
    if store is not None and store.has(task.test_commit):
        return None
    if not task.origin_url:
        return "TEST_ORIGIN_NOT_CONFIGURED", NOT_CONFIGURED_DETAIL
    if gitprobe.origin_reachable(task.origin_url):
        return None
    return "TEST_ORIGIN_UNREACHABLE", UNREACHABLE_DETAIL
