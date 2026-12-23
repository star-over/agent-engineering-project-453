import re
from typing import Any

LOADER_ERROR = re.compile(
    r"ERR_MODULE_NOT_FOUND|MODULE_NOT_FOUND|Cannot find module|Failed to resolve import"
    r"|does not provide an export|Transform failed"
)


def classify_regression(report: dict[str, Any], exit_code: int) -> dict[str, Any]:
    """Accept only a behavioral failure on the base version, not a loader or runtime error."""
    tests = [test for file in report.get("testResults") or [] for test in file.get("assertionResults") or []]
    failed = [test for test in tests if test.get("status") == "failed"]
    import_failure = any(
        LOADER_ERROR.search(message) for test in failed for message in test.get("failureMessages") or []
    )
    runtime_errors = (report.get("numRuntimeErrorTestSuites") or 0) + int(import_failure)
    return {
        "failedOnBase": exit_code != 0 and len(failed) > 0 and runtime_errors == 0,
        "failedTests": len(failed),
        "runtimeErrors": runtime_errors,
    }
