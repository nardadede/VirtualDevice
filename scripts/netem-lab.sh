#!/usr/bin/env bash
# Isolated Linux tc experiment. Never attach qdiscs to a host interface.
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
PYTHON=${VD_NETEM_PYTHON:-"$ROOT/.venv/bin/python"}
PROFILE_LIST=baseline,delay100,loss1,outage
SAMPLE_SECONDS=15
die() { printf 'Netem experiment: %s\n' "$*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --smoke) PROFILE_LIST=baseline; SAMPLE_SECONDS=3; shift ;;
        --profiles) [[ -n ${2-} ]] || die '--profiles requires a comma-separated list'; PROFILE_LIST=$2; shift 2 ;;
        --seconds) [[ -n ${2-} ]] || die '--seconds requires an integer'; SAMPLE_SECONDS=$2; shift 2 ;;
        --help) printf '%s\n' 'Usage: sudo bash scripts/netem-lab.sh [--smoke] [--profiles baseline,delay50,delay100,delay250,loss1,loss5,outage] [--seconds 15]'; exit 0 ;;
        *) die "Unknown option: $1 (see --help)" ;;
    esac
done
[[ $(uname -s) == Linux ]] || die 'Requires native Linux network namespaces; Windows/Git Bash cannot run tc netem.'
[[ $EUID -eq 0 ]] || die 'Run with sudo: namespace and qdisc creation require root/CAP_NET_ADMIN.'
for command in ip tc; do command -v "$command" >/dev/null || die "Missing $command; install Linux iproute2."; done
[[ -x $PYTHON ]] || die "Python not found at $PYTHON; create the project .venv or set VD_NETEM_PYTHON."
[[ $SAMPLE_SECONDS =~ ^[0-9]{1,3}$ ]] || die '--seconds must be 1..300.'
SAMPLE_SECONDS=$((10#$SAMPLE_SECONDS))
((SAMPLE_SECONDS >= 1 && SAMPLE_SECONDS <= 300)) || die '--seconds must be 1..300.'
IFS=, read -r -a PROFILES <<< "$PROFILE_LIST"
[[ ${#PROFILES[@]} -ge 1 && ${#PROFILES[@]} -le 7 ]] || die 'Select 1..7 profiles.'
for profile in "${PROFILES[@]}"; do
    case "$profile" in baseline|delay50|delay100|delay250|loss1|loss5|outage) ;; *) die "Unknown profile: $profile" ;; esac
done
[[ $(printf '%s\n' "${PROFILES[@]}" | sort -u | wc -l) -eq ${#PROFILES[@]} ]] || die 'Duplicate profiles are not allowed.'
cd "$ROOT"
"$PYTHON" -c 'import httpx, uvicorn, websockets, virtualdevice' || die 'Install the project and requirements-dev.lock into the selected Python.'
RUN_DIR=$(mktemp -d "$ROOT/.local/netem-XXXXXXXX" 2>/dev/null) || {
    mkdir -p "$ROOT/.local"; RUN_DIR=$(mktemp -d "$ROOT/.local/netem-XXXXXXXX");
}
SUFFIX="$$-$RANDOM"
SERVER_NS="vd-netem-s-$SUFFIX"; AGENT_NS="vd-netem-a-$SUFFIX"
SERVER_OWNED=0; AGENT_OWNED=0; PIDS=()
owns_pid() {
    local key value
    [[ -r /proc/$1/status ]] || return 1
    while read -r key value; do
        if [[ $key == PPid: ]]; then [[ $value == "$$" ]]; return; fi
    done < "/proc/$1/status"
    return 1
}
stop_processes() {
    local pid attempt alive
    for pid in "${PIDS[@]}"; do owns_pid "$pid" && kill -TERM "$pid" 2>/dev/null || true; done
    for attempt in {1..50}; do
        alive=0; for pid in "${PIDS[@]}"; do owns_pid "$pid" && alive=1; done
        ((alive)) || break; sleep 0.1
    done
    for pid in "${PIDS[@]}"; do owns_pid "$pid" && kill -KILL "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
    PIDS=()
}
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    stop_processes
    if ((AGENT_OWNED)); then ip netns delete "$AGENT_NS" || status=1; fi
    if ((SERVER_OWNED)); then ip netns delete "$SERVER_NS" || status=1; fi
    printf 'Evidence retained: %s\n' "$RUN_DIR"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ip netns add "$SERVER_NS" || die 'Cannot create server namespace; check Linux namespace privileges.'
SERVER_OWNED=1
ip netns add "$AGENT_NS" || die 'Cannot create Agent namespace; existing namespaces will never be deleted.'
AGENT_OWNED=1
# Both ends are created inside owned namespaces; no host interface is touched.
ip -n "$SERVER_NS" link add vd-server type veth peer name vd-agent netns "$AGENT_NS"
ip -n "$SERVER_NS" addr add 192.0.2.1/30 dev vd-server
ip -n "$AGENT_NS" addr add 192.0.2.2/30 dev vd-agent
for namespace in "$SERVER_NS" "$AGENT_NS"; do ip -n "$namespace" link set lo up; done
ip -n "$SERVER_NS" link set vd-server up
ip -n "$AGENT_NS" link set vd-agent up
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export NO_PROXY=127.0.0.1,localhost,192.0.2.1,192.0.2.2 no_proxy=127.0.0.1,localhost,192.0.2.1,192.0.2.2
export VD_AGENT_TOKEN VD_AGENT_KEYS VD_ADMIN_PASSWORD VD_NETEM_PASSWORD
VD_AGENT_TOKEN=$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(32))')
VD_AGENT_KEYS=$("$PYTHON" -c 'import json,os; print(json.dumps({"netem-lab":os.environ["VD_AGENT_TOKEN"]}))')
VD_ADMIN_PASSWORD=$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(32))')
VD_NETEM_PASSWORD=$VD_ADMIN_PASSWORD
export VD_ADMIN_EMAIL=netem@localhost VD_DEMO=false VD_SECURE_COOKIES=false VD_ALLOWED_ORIGINS=http://127.0.0.1:8000
"$PYTHON" - "$RUN_DIR/environment.json" "$SAMPLE_SECONDS" "$SERVER_NS" "$AGENT_NS" "${PROFILES[@]}" <<'PY'
import importlib.metadata, json, platform, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps({
    "captured_at": datetime.now(timezone.utc).isoformat(), "simulated": True,
    "platform": platform.platform(), "python": platform.python_version(),
    "tc": subprocess.check_output(["tc", "-V"], text=True).strip(),
    "packages": {p: importlib.metadata.version(p) for p in ("fastapi", "uvicorn", "websockets", "httpx")},
    "profiles": sys.argv[5:], "sample_seconds": int(sys.argv[2]),
    "namespaces": {"server": sys.argv[3], "agent": sys.argv[4]},
    "outage_seconds": 40, "outage_recovery_seconds": 45,
    "topology": "192.0.2.1/30 coordinator <-> 192.0.2.2/30 simulated Agent; observer on server loopback",
    "impairment": "Native tc netem, both namespace veth egress directions; no host interfaces or routes",
    "transport": "Plain WS explicitly allowed only in isolated namespaces; shared host clock",
    "maximum_capacity_established": False,
}, indent=2), encoding="utf-8")
PY
netem() {
    ip netns exec "$SERVER_NS" tc qdisc replace dev vd-server root netem "$@" || die 'tc netem unavailable; check sch_netem and CAP_NET_ADMIN.'
    ip netns exec "$AGENT_NS" tc qdisc replace dev vd-agent root netem "$@"
}
stats() {
    ip netns exec "$SERVER_NS" tc -s -j qdisc show dev vd-server > "$PROFILE_DIR/$1-server-qdisc.json"
    ip netns exec "$AGENT_NS" tc -s -j qdisc show dev vd-agent > "$PROFILE_DIR/$1-agent-qdisc.json"
}
event() {
    "$PYTHON" -c 'import datetime,json,sys; print(json.dumps({"event":sys.argv[1],"at":datetime.datetime.now(datetime.timezone.utc).isoformat()}))' "$1" >> "$PROFILE_DIR/events.jsonl"
}
pause() { sleep "$1" & PIDS+=("$!"); wait "${PIDS[-1]}"; unset 'PIDS[-1]'; }
for profile in "${PROFILES[@]}"; do
    PROFILE_DIR="$RUN_DIR/$profile"; mkdir "$PROFILE_DIR"
    case "$profile" in
        baseline|outage) netem delay 0ms ;;
        delay*) netem delay "${profile#delay}ms" ;;
        loss*) netem loss "${profile#loss}%" ;;
    esac
    export VD_DATABASE="$PROFILE_DIR/server.sqlite"
    ip netns exec "$SERVER_NS" "$PYTHON" -m uvicorn virtualdevice.server.app:app --host 0.0.0.0 --port 8000 --ws-max-size 8388608 --log-level warning > "$PROFILE_DIR/server.log" 2>&1 & PIDS+=("$!")
    ip netns exec "$AGENT_NS" "$PYTHON" -m virtualdevice.agent --server ws://192.0.2.1:8000 --id netem-lab --name 'Netem simulator' --token-env VD_AGENT_TOKEN --simulate --allow-insecure --state-dir "$PROFILE_DIR/agent" > "$PROFILE_DIR/agent.log" 2>&1 & PIDS+=("$!")
    if ! ip netns exec "$SERVER_NS" "$PYTHON" - <<'PY'
import os, time, httpx
deadline = time.monotonic() + 35
with httpx.Client(base_url="http://127.0.0.1:8000", timeout=1, trust_env=False) as client:
    authenticated = False
    while time.monotonic() < deadline:
        try:
            if not authenticated:
                result = client.post("/api/auth/login", json={"email":"netem@localhost", "password":os.environ["VD_NETEM_PASSWORD"]})
                result.raise_for_status()
                authenticated = True
            result = client.get("/api/devices")
            result.raise_for_status()
            if any(d["id"] == "netem-lab:sim-esp32" and d["online"] and d["last_seq"] > 0 for d in result.json()["devices"]):
                client.post("/api/auth/logout").raise_for_status()
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    else:
        raise SystemExit("Coordinator/Agent did not become ready within 35 seconds")
PY
    then die "Startup failed; inspect $PROFILE_DIR/server.log and agent.log"; fi
    duration=$SAMPLE_SECONDS; [[ $profile != outage ]] || duration=90
    event measurement_started
    ip netns exec "$SERVER_NS" "$PYTHON" scripts/measure.py --url http://127.0.0.1:8000 --email netem@localhost --password-env VD_NETEM_PASSWORD --device netem-lab:sim-esp32 --duration "$duration" --output "$PROFILE_DIR/measurement.json" > "$PROFILE_DIR/measurement.stdout.log" 2>&1 & PIDS+=("$!")
    measurement_pid=$!
    if [[ $profile == outage ]]; then
        pause 5; netem loss 100%; event outage_applied
        pause 40; stats blackout; netem delay 0ms; event outage_restored
    fi
    wait "$measurement_pid" || die "Measurement failed; inspect $PROFILE_DIR/measurement.stdout.log"
    unset 'PIDS[-1]'
    event measurement_completed; stats final
    stop_processes
    printf 'Completed simulated native-netem profile: %s\n' "$profile"
done
