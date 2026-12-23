import pytest

from incident_agent.regression import classify_regression


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("AssertionError: expected 500 to be 200", True),
        ("Error: Missing required search parameter q", True),
        ("Error: Cannot find module '../src/new-helper.ts'", False),
        ("Error: ERR_MODULE_NOT_FOUND", False),
    ],
)
def test_distinguishes_a_behavioral_failure_from_a_loader_error(message: str, expected: bool) -> None:
    report = {"testResults": [{"assertionResults": [{"status": "failed", "failureMessages": [message]}]}]}
    assert classify_regression(report, 1)["failedOnBase"] is expected


def test_does_not_accept_an_unstarted_suite_as_a_reproducing_regression_test() -> None:
    assert classify_regression({"numRuntimeErrorTestSuites": 1, "testResults": []}, 1)["failedOnBase"] is False
