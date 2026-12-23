import asyncio
import contextlib
import os
import signal
import subprocess
import sys
from dataclasses import dataclass

OUTPUT_LIMIT = 256000


@dataclass
class ProcessResult:
    code: int
    stdout: str
    stderr: str


class ProcessError(Exception):
    pass


def kill_group(pid: int, sig: int | None = None) -> None:
    """Stop the whole child process group on POSIX and the process tree on Windows."""
    if sys.platform == "win32":
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=10, check=False)
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, sig if sig is not None else signal.SIGKILL)


async def run_process(
    command: str,
    args: list[str],
    *,
    cwd: str,
    env: dict[str, str] | None = None,
    timeout_ms: int = 60000,
    stdin: str | None = None,
    cancel: asyncio.Event | None = None,
) -> ProcessResult:
    """Run a command in its own process group and stop the whole group on failure."""
    if cancel is not None and cancel.is_set():
        raise ProcessError("PROCESS_ABORTED")
    child = await asyncio.create_subprocess_exec(
        command,
        *args,
        cwd=cwd,
        env=env if env is not None else dict(os.environ),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    failure: list[str] = []

    def fail(reason: str) -> None:
        if not failure:
            failure.append(reason)
        kill_group(child.pid)

    async def collect(stream: asyncio.StreamReader | None, chunks: list[bytes]) -> None:
        if stream is None:
            return
        size = 0
        while data := await stream.read(65536):
            size += len(data)
            chunks.append(data)
            if size > OUTPUT_LIMIT:
                fail("PROCESS_OUTPUT_LIMIT")

    async def feed() -> None:
        if child.stdin is None:
            return
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            if stdin:
                child.stdin.write(stdin.encode())
                await child.stdin.drain()
            child.stdin.close()

    async def watch_cancel() -> None:
        if cancel is not None:
            await cancel.wait()
            fail("PROCESS_ABORTED")

    out: list[bytes] = []
    err: list[bytes] = []
    watcher = asyncio.create_task(watch_cancel())
    work = asyncio.gather(feed(), collect(child.stdout, out), collect(child.stderr, err), child.wait())
    try:
        await asyncio.wait_for(asyncio.shield(work), timeout_ms / 1000)
    except TimeoutError:
        fail("PROCESS_TIMEOUT")
        await work
    except asyncio.CancelledError:
        fail("PROCESS_ABORTED")
        await work
        raise
    finally:
        watcher.cancel()
    if failure:
        raise ProcessError(failure[0])
    return ProcessResult(
        code=child.returncode if child.returncode is not None else 1,
        stdout=b"".join(out).decode(errors="replace"),
        stderr=b"".join(err).decode(errors="replace"),
    )


def clean_environment(home: str) -> dict[str, str]:
    """Environment for application commands without model or GitHub credentials."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": home,
        "LANG": "C.UTF-8",
        "CI": "true",
        "NO_COLOR": "1",
    }
    if "PNPM_HOME" in os.environ:
        env["PNPM_HOME"] = os.environ["PNPM_HOME"]
    return env
