import asyncio
import shutil
import sys
from pathlib import Path

import pytest

from incident_agent.process import ProcessError, clean_environment, run_process

NESTED = "import sys, time\nwhile True:\n    open(sys.argv[1], 'a').write('x')\n    time.sleep(0.01)\n"
OUTER = (
    "import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\ntime.sleep(60)\n"
)


def test_cancellation_stops_the_entire_command_group_before_returning(tmp_path: Path) -> None:
    marker = tmp_path / "marker"

    async def scenario() -> str:
        cancel = asyncio.Event()
        env = {**clean_environment(str(tmp_path)), "PATH": str(Path(sys.executable).parent)}
        job = asyncio.create_task(
            run_process(sys.executable, ["-c", OUTER, NESTED, str(marker)], cwd=str(tmp_path), env=env, cancel=cancel)
        )
        for _ in range(200):
            if marker.exists() and marker.read_text():
                break
            await asyncio.sleep(0.02)
        assert marker.read_text()
        cancel.set()
        with pytest.raises(ProcessError, match="PROCESS_ABORTED"):
            await job
        stopped = marker.read_text()
        await asyncio.sleep(0.08)
        return stopped

    stopped = asyncio.run(scenario())
    assert marker.read_text() == stopped
    shutil.rmtree(tmp_path, ignore_errors=True)


def test_application_subprocess_environment_does_not_inherit_model_or_github_credentials() -> None:
    clean = clean_environment("/tmp/isolated-home")
    for name in ("OPENAI_API_KEY", "MODEL_API_KEY", "GH_TOKEN", "GITHUB_TOKEN"):
        assert name not in clean
    assert clean["HOME"] == "/tmp/isolated-home"
