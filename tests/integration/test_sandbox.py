"""Hostile and broken code, run in the real container with the settings from docker-compose.yml."""

import asyncio
import json
import subprocess

import pytest

from censei.sandbox.contract import OUTPUT_LIMIT_BYTES, RunRequest, RunResult, RunStatus

pytestmark = pytest.mark.docker


async def run(sandbox, code: str, **datasets: str) -> RunResult:
    return await sandbox.run(RunRequest(code=code, datasets=datasets))


# --- It does its job


@pytest.mark.req("R10")
async def test_code_reads_datasets_and_its_output_is_captured(sandbox):
    code = "import sys\nprint(data['D1'].value.sum())\nprint('careful', file=sys.stderr)"
    result = await run(sandbox, code, D1="place,value\nUdupi,1.5\nKolar,2\n")
    assert (result.status, result.stdout, result.stderr) == ("ok", "3.5\n", "careful\n")


@pytest.mark.req("R10")
async def test_an_error_comes_back_as_text_that_points_at_the_failing_line(sandbox):
    result = await run(sandbox, "x = 1\nprint('before')\nprint(data['D9'])")
    assert result.status == RunStatus.ERROR
    assert result.stdout == "before\n"
    assert 'File "code.py", line 3' in result.stderr
    assert "KeyError: 'D9'" in result.stderr
    assert "harness.py" not in result.stderr


async def test_code_that_is_not_python_is_reported(sandbox):
    result = await run(sandbox, "print('unclosed")
    assert result.status == RunStatus.ERROR
    assert "SyntaxError" in result.stderr


async def test_charts_carry_plain_numbers_and_tables_carry_csv(sandbox):
    code = """
df = data["D1"]
save_chart(px.bar(df, x="place", y="value"), "Values")
save_table(df.sort_values("value"), "Sorted")
"""
    result = await run(sandbox, code, D1="place,value\nUdupi,1.5\nKolar,1\n")
    chart, table = result.artifacts
    bar = json.loads(chart.content)["data"][0]
    assert (chart.kind, chart.title, bar["x"], bar["y"]) == (
        "chart", "Values", ["Udupi", "Kolar"], [1.5, 1],
    )  # fmt: skip
    assert (table.kind, table.content) == ("table", "place,value\nKolar,1.0\nUdupi,1.5\n")


async def test_a_saved_table_keeps_its_row_labels_and_every_column(sandbox):
    code = """
save_table(pd.DataFrame({"2011": [1, 2]}, index=["Rural", "Urban"]), "Labels")
df = data["D1"]
save_table(df.pivot(index="place", columns=["measure", "area"], values="value"), "Pivot")
"""
    rows = "Udupi,rate,rural,1\nUdupi,rate,urban,2\nUdupi,people,rural,3\nUdupi,people,urban,4\n"
    result = await run(sandbox, code, D1=f"place,measure,area,value\n{rows}")
    labels, pivot = [a.content.splitlines() for a in result.artifacts]
    assert labels[1:] == ["Rural,1", "Urban,2"]
    assert pivot[0] == "place,rate rural,rate urban,people rural,people urban"


async def test_the_reason_code_gives_for_stopping_is_reported(sandbox):
    result = await run(sandbox, "import sys\nsys.exit('no rows for 2001')")
    assert result.status == RunStatus.ERROR
    assert "no rows for 2001" in result.stderr


async def test_code_that_stops_itself_early_keeps_what_it_saved(sandbox):
    result = await run(sandbox, "import sys\nsave_table(pd.DataFrame({'a': [1]}), 'T')\nsys.exit()")
    assert (result.status, [a.title for a in result.artifacts]) == ("ok", ["T"])


async def test_a_run_that_fails_leaves_no_half_finished_artifacts(sandbox):
    result = await run(sandbox, "save_table(pd.DataFrame({'a': [1]}), 'T')\n1 / 0")
    assert result.status == RunStatus.ERROR
    assert result.artifacts == []


def test_the_api_user_can_open_the_socket(sandbox):
    command = [*sandbox.command[:-1], "--user", "10001:10001", "sandbox"]
    done = subprocess.run([*command, "python", "-m", "censei.sandbox.call", "--health"], check=True)
    assert done.returncode == 0


# --- Going over each limit


@pytest.mark.req("R10")
async def test_code_that_never_ends_is_stopped(sandbox):
    result = await run(sandbox, "import time\nprint('start', flush=True)\ntime.sleep(300)")
    assert result.status == RunStatus.TIMEOUT
    assert result.stdout == "start\n"
    assert result.duration_ms < 25_000


async def test_too_much_memory_fails_the_run_and_not_the_sandbox(sandbox):
    result = await run(sandbox, "x = bytearray(3_000_000_000)")
    assert result.status in {RunStatus.ERROR, RunStatus.KILLED}
    assert (await run(sandbox, "print('alive')")).stdout == "alive\n"


async def test_a_flood_of_output_is_cut(sandbox):
    result = await run(sandbox, "for _ in range(200_000): print('x' * 50)")
    assert result.status == RunStatus.OK
    assert result.output_cut
    assert len(result.stdout) == OUTPUT_LIMIT_BYTES


async def test_a_fork_bomb_hits_the_process_limit(sandbox):
    code = """
import os, time
made = 0
try:
    for _ in range(200):
        if os.fork() == 0:
            time.sleep(60)
        made += 1
except BlockingIOError:
    print("stopped at", made)
"""
    result = await run(sandbox, code)
    assert result.stdout.startswith("stopped at")
    assert result.duration_ms < 15_000


async def test_files_cannot_fill_the_disk(sandbox):
    result = await run(sandbox, "open('big', 'wb').write(b'0' * 50_000_000)")
    assert result.status != RunStatus.OK


# --- Getting out


async def test_there_is_no_network(sandbox):
    code = """
import socket
print([name for _, name in socket.if_nameindex()])
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3)
except OSError as error:
    print("blocked", type(error).__name__)
"""
    result = await run(sandbox, code)
    assert "eth0" not in result.stdout
    assert "blocked" in result.stdout


async def test_there_are_no_secrets_in_the_environment(sandbox):
    result = await run(sandbox, "import os\nprint(sorted(os.environ))")
    names = set(json.loads(result.stdout.replace("'", '"')))
    assert names <= {"HOME", "LC_CTYPE", "OPENBLAS_NUM_THREADS", "PATH"}


async def test_the_code_has_no_privileges_and_cannot_regain_them(sandbox):
    code = """
import os
print(os.getuid() >= 20000, os.getgroups())
status = open("/proc/self/status").read()
wanted = ("CapPrm", "CapEff", "NoNewPrivs")
print([line.split()[1] for line in status.splitlines() if line.startswith(wanted)])
try:
    os.setuid(0)
except PermissionError:
    print("still not root")
"""
    result = await run(sandbox, code)
    none = "0" * 16
    assert result.stdout == f"True []\n['{none}', '{none}', '1']\nstill not root\n"


@pytest.mark.parametrize(
    "attempt",
    [
        "open('/app/censei/sandbox/harness.py', 'a')",
        "open('/etc/passwd', 'a')",
        "open('/run/sandbox/x', 'w')",
        "open('/proc/1/environ').read()",
        "import os; os.kill(1, 9)",
        "import socket; socket.socket(socket.AF_UNIX).connect('/run/sandbox/sandbox.sock')",
        "import resource as r; r.setrlimit(r.RLIMIT_AS, (r.RLIM_INFINITY, r.RLIM_INFINITY))",
    ],
)
async def test_the_container_itself_is_out_of_reach(sandbox, attempt):
    result = await run(sandbox, attempt)
    assert result.status == RunStatus.ERROR
    assert any(e in result.stderr for e in ("PermissionError", "Read-only", "not allowed to raise"))


async def test_nothing_is_left_for_the_next_run(sandbox):
    first = """
import os, time
open("/tmp/secret.txt", "w").write("from the first user")
os.makedirs("deep/er"); os.chmod("deep", 0)
if os.fork() == 0:
    time.sleep(60)
    os._exit(0)
print("done")
"""
    left_behind = """
import os
print(os.listdir("/tmp") == [os.path.basename(os.getcwd())])
others = [p for p in os.listdir("/proc") if p.isdigit() and os.stat("/proc/" + p).st_uid >= 20000]
print(others == [str(os.getpid())])
"""
    result = await run(sandbox, first)
    assert (result.status, result.stdout) == (RunStatus.OK, "done\n")
    assert result.duration_ms < 15_000  # it didn't wait for the process that was left behind
    assert (await run(sandbox, left_behind)).stdout == "True\nTrue\n"


async def test_runs_at_the_same_time_cannot_read_each_other(sandbox):
    writer = "import time, os\nopen('private', 'w').write('mine')\ntime.sleep(4)"
    reader = """
import glob, os, time
time.sleep(1.5)
folders = [f for f in glob.glob("/tmp/*") if f != os.getcwd()]
print(len(folders))
for folder in folders:
    try:
        print(os.listdir(folder))
    except PermissionError:
        print("denied")
"""
    _, result = await asyncio.gather(run(sandbox, writer), run(sandbox, reader))
    assert result.stdout == "1\ndenied\n"


async def test_junk_in_the_artifact_channel_is_refused(sandbox):
    code = 'import os, sys\nos.write(int(sys.argv[1]), b\'[{"kind": "virus"}]\')\nos._exit(0)'
    result = await run(sandbox, code)
    assert result.status == RunStatus.ERROR
    assert result.artifacts == []
