# Diagnose and recover MCA Maya MCP

Run outside Maya with the Python environment where this repository is installed:

```powershell
python -m mca_maya_mcp.doctor
```

The doctor reads only the selected server from `~/.codex/config.toml` (default
server name: `mca-maya`). It starts an independent stdio client using that exact
server command. It tests initialize, tools/list, discovery, the live API, and
each of the eight known read-only tools individually. This does not inspect
the already-running Codex host's approvals or cached tool registry.

Options: `--config PATH`, `--server NAME`, `--python WORKER_PYTHON`,
`--timeout 20`, `--output PATH`. The configured Python command is the default
worker interpreter; use `--python` if the server command is a launcher such as
`uv`, rather than Python itself. Python 3.10 is supported via `tomli`.

An installed `py-spy` on PATH is used for live Python stacks. Otherwise supply
`--stack-tool C:/path/to/py-spy.exe`. Process reading may require elevated
permissions. The doctor does not install py-spy, automate windows, submit raw
Maya commands, or change security settings. An unreadable stack is UNTESTED,
not evidence that Maya is healthy. Stack collection is a single sample: an
absent blocking frame does not prove that the process never blocked.

## Results and interpretation

Latest reports: `validation/results/mca_mcp_doctor.json` and `.md` under the
installed checkout, or the chosen `--output`. Timestamped JSON runs are also
kept under `mca_mcp_doctor_history` beside the latest JSON. The previous latest
report is preserved as well. Successful recovery cannot overwrite the only
failure evidence. Reports may include local paths, scene node names and a
process command line; keep them local unless reviewed. They exclude image
base64, MCA output text and server environment variables. Results are gitignored.
File hashes and modification times for the configuration/client and the
expected Maya 2024 startup sources are retained. A bounded startup-log tail
is inspected for known error signatures; only counts are retained, not its
text. Paths are expected installation locations, not proof of which module
the running Maya imported. Changes and timestamps alone do not establish cause.

Tool statuses are PASS, FAIL, BLOCKED, MISSING and UNTESTED. A PASS covers
only that probe and its arguments. Unknown tools are not executed. The node
inspection probe uses a node returned by scene inspection, never a hardcoded
scene name. An empty or unavailable scene query makes it BLOCKED.

The doctor records confirmed observations separately from unknown causes:

| Evidence/code | Meaning and next step |
|---|---|
| `DISCOVERY_MISSING` | The connection file is absent. This does **not** prove that Maya or its editor UI is closed. Open MCA Editor or use explicit recovery. |
| `DISCOVERY_STALE_PID` | The file refers to an exited process. Recover the current session, then test again. |
| `DISCOVERY_INVALID` | Port/PID/JSON cannot be used safely. Do not guess a replacement file. |
| `API_CONNECT_FAILED` | Connection failed at the recorded address. A file alone does not establish a live server. |
| `API_RESPONSE_TIMEOUT` | TCP did not produce a complete reply before the deadline. A deadlock/firewall/dispatcher cause is not proven by a timeout. |
| `COMMAND_PORT_APPROVAL_PENDING` | A live stack contains `CommandPort.postSecurityWarning`; the command is waiting for Maya's security confirmation. Approve only the intended command in Maya. |
| `DOCUMENTATION_FETCH_FAILED` | Documentation uses its own internet path. It can fail while Maya works, or work while Maya is disconnected. |
| `STARTUP_CAUSE_NOT_ESTABLISHED` | Why the original server failed to start is still unknown. Preserve logs/stacks; do not substitute a guess. |

Exit code 0 means all advertised/expected probes passed with no failed checks.
Exit code 1 means a failed, missing, blocked or untested tool, a failed check,
or an inability to establish any tool inventory. Each probe has an isolated
worker. The deadline terminates only the doctor's worker process tree. It
cannot retract an already-submitted request from Maya's main-thread queue.

## Explicit recovery

Run this **only when you want to start/recover MCA Editor's internal API**:

```powershell
python -m mca_maya_mcp.recover --port 50007 --timeout 60
```

The selected port must already exist in the current Maya process. `50007`
and `7001` use MEL; `7002` uses Python. Do not run this against another service.
The helper sends exactly one command. It never opens a raw command port,
disables confirmation, installs anything, changes scene nodes, or restarts
Maya. It opens MCA Editor if its API is unregistered; the editor can restore
its own saved tabs. It starts the existing API implementation, ensures a
main-thread QTimer drains its queue, and refreshes discovery for the current
PID/port. No vendor source files are edited.

Maya may show a Command Port security confirmation. The helper keeps the
connection open while it waits; allow only the intended recovery command.
No automatic approval or warning bypass is performed. Do not select a blanket
approval merely to make the helper pass.

A socket response alone is never success. Recovery requires a unique
token-matching receipt written inside Maya, the current PID/port in discovery,
an active dispatcher and a live `get_state` response. Exit codes: 0 verified,
1 failed, 2 execution unconfirmed before deadline. A command still pending
in Maya can execute after the caller times out; do not repeatedly resend it.

Then run the doctor again. Test viewport and Outliner captures separately.

## Incident evidence: 2026-10-31

The external MCP stdio server initialized and listed all eight tools.
Documentation retrieval worked independently. Six Maya-dependent calls
failed with missing discovery; instance inspection was blocked by its graph
dependency. A live Maya stack showed only command-port threads and no MCA
API server thread at the sampled time. During recovery through MEL port
50007, the main thread was observed inside `postSecurityWarning`; the
request handler was waiting at `CommandPort.py:145`.

After the recovery command was allowed, Maya wrote a receipt identifying its
API port 7003 and an active dispatcher. Actual MCP scene inspection and the
full eight-tool doctor run then passed (exit code 0).

These facts establish the missing internal API and the recovery approval
blocker. They do **not** establish why the server originally failed to start,
whether the editor UI was open throughout, or what changed since the previous
day. No unsupported claim of corruption, firewall failure, or a command-port
implementation defect is made.
