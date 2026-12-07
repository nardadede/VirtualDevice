# Reproducible Linux network experiments

`scripts/netem-lab.sh` implements the proposal's §6 network experiment using native Linux `tc netem`. It starts the real coordinator and the actual Python Agent in simulation mode inside two newly created network namespaces. It needs Linux, root namespace/network privileges, `iproute2` (`ip` and `tc`), the kernel's `netem` support, and the project's Python environment including `httpx`. It adds no dependencies or physical-device access.

Prepare the Python environment with the existing setup instructions. From the repository root:

```bash
sudo bash scripts/netem-lab.sh --smoke
sudo bash scripts/netem-lab.sh
sudo bash scripts/netem-lab.sh --profiles baseline,delay50,delay100,delay250,loss1,loss5,outage --seconds 20
```

The script resolves `.venv/bin/python` relative to its own repository, so invocation from another directory also works. To use another installed Python environment, pass its absolute path explicitly:

```bash
sudo env VD_NETEM_PYTHON=/absolute/path/to/python bash scripts/netem-lab.sh --smoke
```

`--smoke` selects a three-second baseline measurement. Default profiles are baseline, 100 ms delay, 1% loss, and an outage. `--seconds` controls ordinary profile measurements (1–300 seconds). Outage always measures for 90 seconds: five seconds before impairment, 40 seconds of 100% packet loss, then approximately 45 seconds for recovery. The blackout exceeds the default heartbeat timeout. Default execution therefore takes roughly two to three minutes including startup and shutdown. Options are applied in order, so a later `--profiles` or `--seconds` overrides the smoke values.

The topology is:

```text
namespace A: coordinator 192.0.2.1/30  <---- veth ---->  192.0.2.2/30: simulated Agent :namespace B
             observer 127.0.0.1:8000
```

Both veth ends are created directly inside the two owned namespaces. No host interface, host qdisc, default route, firewall, or existing namespace is modified. There is no route from the experiment to the outside network. Plain HTTP/WS and the Agent's explicit `--allow-insecure` apply only to this isolated experiment. The random bootstrap password and Agent token are passed through environment variables, never command arguments or measurement metadata. Each profile starts fresh coordinator and Agent state. The retained private SQLite files contain normal password verifiers and session state; share the measurement/counter JSON files when publishing results. The exit/signal trap stops owned child processes and removes only namespaces successfully created by this run; existing namespaces are never adopted or deleted. Run state and evidence are retained, including on failure. As with any process, `SIGKILL` or a host crash cannot execute an exit trap; retained namespace names begin with `vd-netem-s-` and `vd-netem-a-` and must be inspected before any manual cleanup.

Each delay or loss is applied independently to both veth egress directions. For example, `delay100` adds 100 ms in each direction, approximately 200 ms to network round trips. TCP retransmissions may conceal packet loss from application sequence counts; `loss1` does not imply 1% missing serial records. Profile definitions are fixed: baseline (`delay 0ms`), `delay50`, `delay100`, `delay250`, `loss1`, `loss5`, and `outage` (`loss 100%`, then baseline restored). Random loss samples vary between runs; repeat profiles in separate runs before comparing distributions. See the [Linux tc-netem manual](https://man7.org/linux/man-pages/man8/tc-netem.8.html) for impairment semantics and timing limitations.

The printed `.local/netem-XXXXXXXX` directory contains:

| Output | Meaning |
| --- | --- |
| `environment.json` | UTC capture time, Linux/Python/package/`tc` versions, profiles, exact owned namespace names, topology, simulation label and measurement limits; contains no secrets. |
| `<profile>/measurement.json` | `scripts/measure.py` results: observed serial payload rate, arrival age, sequence gaps, browser recovery and Agent replay counts. |
| `<profile>/events.jsonl` | UTC measurement start/end and outage apply/restore timestamps. Impairment timestamps are recorded immediately after the corresponding `tc` changes complete. |
| `<profile>/final-*-qdisc.json` | Native `tc -s -j` counters and qdisc configuration from each namespace after measurement. |
| `outage/blackout-*-qdisc.json` | Blackout packet/drop counters before replacing the qdisc during restoration; replacement resets the counters. |
| Server, Agent and measurement logs; isolated SQLite/state files | Diagnostic evidence if startup, reconnection or measurement fails. Output is private to the executing user (normally root through `sudo`). |

The observer remains on server loopback so the impairment affects Agent-to-server communication. `reconnect_ms` describes browser WebSocket reconnections and may therefore remain empty. `device_unavailable_ms`, when present in the measurement output, measures the selected device's observed offline-to-online interval, including failure detection; it is not pure network reconnection latency. Pair these records with the outage timestamps and `agent_replayed_records` to assess restoration. `browser_recovered_records` measures a different path and must not be substituted for Agent recovery. Arrival age includes buffering and replay. Both namespaces share one host clock, avoiding inter-host clock skew for this experiment.

These are simulated-board tests on one Linux host. They do not establish real UART throughput, ESP32 flash reliability, TLS deployment, cross-computer clock accuracy, or maximum capacity. A zero-gap result means no gap was observed during that finite profile. Preserve missing data and failed runs as failures or incomplete evidence.

Current execution evidence: the harness was authored on Windows, where Linux network namespaces and `tc netem` were unavailable. Git Bash syntax checks and the explicit unsupported-platform rejection can be verified there; they do not constitute a Linux experiment run. Record actual Linux runs and their JSON output before claiming proposal §6 impairment validation.
