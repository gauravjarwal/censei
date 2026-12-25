"""Starts each run as its own throwaway user, watches its limits, and removes every trace of it."""

import asyncio
import itertools
import json
import os
import sys
import time
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from censei.sandbox.contract import (
    ARTIFACT_LIMIT_BYTES,
    OUTPUT_LIMIT_BYTES,
    TIME_LIMIT_SECONDS,
    WAIT_LIMIT_SECONDS,
    RunArtifact,
    RunRequest,
    RunResult,
    RunStatus,
)

HARNESS = Path(__file__).with_name("harness.py")
RUNS_AT_ONCE = 2
ENVIRONMENT = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "OPENBLAS_NUM_THREADS": "1"}  # noqa: S108

# A new user id for every run. Users can't see each other's files or stop each other's processes,
# so nothing left over from one run can reach the next.
_user_ids = itertools.cycle(range(20_000, 60_000))
_slots = asyncio.Semaphore(RUNS_AT_ONCE)
_artifacts = TypeAdapter(list[RunArtifact])

# Runs as the throwaway user: stops everything it owns, then deletes its files.
CLEAN_UP = """
import contextlib, os, shutil, signal
try:
    os.kill(-1, signal.SIGKILL)
except ProcessLookupError:
    pass
for entry in os.scandir("/tmp"):
    if entry.stat(follow_symlinks=False).st_uid != os.getuid():
        continue
    if not entry.is_dir(follow_symlinks=False):
        os.unlink(entry.path)
        continue
    os.chmod(entry.path, 0o700)
    for folder, inside, _ in os.walk(entry.path):  # the code may have locked its own folders
        for name in inside:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                with contextlib.suppress(OSError):
                    os.chmod(path, 0o700)
    shutil.rmtree(entry.path, ignore_errors=True)
"""


async def read_up_to(stream: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    """Read to the end but keep only the start, so a flood of output can't fill our memory."""
    kept = bytearray()
    cut = False
    while block := await stream.read(65_536):
        room = limit - len(kept)
        kept += block[:room]
        cut = cut or len(block) > room
    return bytes(kept), cut


async def open_pipe() -> tuple[asyncio.StreamReader, asyncio.BaseTransport, int]:
    read_end, write_end = os.pipe()
    reader = asyncio.StreamReader()
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(read_end, "rb")
    )
    return reader, transport, write_end


async def has_exited(process: asyncio.subprocess.Process) -> None:
    """Unlike `process.wait()`, doesn't also wait for processes the code left behind."""
    while process.returncode is None:  # noqa: ASYNC110 (asyncio has no event for this)
        await asyncio.sleep(0.02)


async def clean_up(user_id: int) -> None:
    cleaner = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-c", CLEAN_UP,
        user=user_id, group=user_id, extra_groups=[], env=ENVIRONMENT,
    )  # fmt: skip
    await cleaner.wait()


class BusyError(Exception):
    """Too many other runs are waiting."""


async def run(request: RunRequest, time_limit: float = TIME_LIMIT_SECONDS) -> RunResult:
    """Turned away if no slot frees up in time. Otherwise the caller would give up first, and its
    abandoned run would still take a slot from the next one."""
    try:
        async with asyncio.timeout(WAIT_LIMIT_SECONDS):
            await _slots.acquire()
    except TimeoutError as error:
        raise BusyError from error
    try:
        return await _run(request, next(_user_ids), time_limit)
    finally:
        _slots.release()


async def _run(request: RunRequest, user_id: int, time_limit: float) -> RunResult:
    started = time.monotonic()
    artifact_reader, artifact_transport, write_end = await open_pipe()
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(HARNESS), str(write_end),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            pass_fds=[write_end],
            user=user_id, group=user_id, extra_groups=[], env=ENVIRONMENT, cwd="/",
        )  # fmt: skip
    finally:
        os.close(write_end)
    assert process.stdin and process.stdout and process.stderr  # noqa: S101
    reading = asyncio.gather(
        read_up_to(process.stdout, OUTPUT_LIMIT_BYTES),
        read_up_to(process.stderr, OUTPUT_LIMIT_BYTES),
        read_up_to(artifact_reader, ARTIFACT_LIMIT_BYTES),
    )
    timed_out = False
    try:
        async with asyncio.timeout(time_limit):
            process.stdin.write(request.model_dump_json().encode())
            process.stdin.close()
            await has_exited(process)
    except TimeoutError:
        timed_out = True
    finally:
        # Also after success: the code may have left processes behind, holding our pipes open.
        await clean_up(user_id)
    (stdout, stdout_cut), (stderr, stderr_cut), (packed, artifacts_cut) = await reading
    artifact_transport.close()
    await process.wait()

    result = RunResult(
        status=status_of(process.returncode, timed_out),
        stdout=stdout.decode(errors="replace"),
        stderr=stderr.decode(errors="replace"),
        output_cut=stdout_cut or stderr_cut,
        duration_ms=round((time.monotonic() - started) * 1000),
    )
    if result.status == RunStatus.OK and packed:
        add_artifacts(result, packed, artifacts_cut)
    return result


def status_of(exit_code: int | None, timed_out: bool) -> RunStatus:
    if timed_out:
        return RunStatus.TIMEOUT
    if exit_code == 0:
        return RunStatus.OK
    return RunStatus.KILLED if exit_code is None or exit_code < 0 else RunStatus.ERROR


def add_artifacts(result: RunResult, packed: bytes, too_big: bool) -> None:
    """The code could have written anything to the pipe, so check it like any outside input."""
    try:
        if too_big:
            raise ValueError("The charts and tables are too big. Save fewer or smaller ones.")
        result.artifacts = _artifacts.validate_python(json.loads(packed))
    except ValidationError:
        result.status, result.stderr = RunStatus.ERROR, "A saved chart or table was not valid."
    except ValueError as error:
        result.status, result.stderr = RunStatus.ERROR, str(error)
