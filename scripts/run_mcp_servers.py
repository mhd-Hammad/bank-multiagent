# starts the three mcp servers and stops them again
# python run_mcp_servers.py starts them and waits and ctrl c stops them
# python run_mcp_servers.py --stop stops them even if this window was closed by force
# the process ids are written to a file so a stop never has to guess which processes are ours

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
PID_FILE = Path(__file__).resolve().parent / ".mcp_servers.pids"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fineract_api import read_env, server_env_path  # noqa: E402

# each port is read from that server's own file
SERVERS = {n: int(read_env(server_env_path(n))["MCP_PORT"]) for n in ("accounts", "transactions", "service")}


# true when something accepts connections on the port
def is_up(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


# stops a process and everything it started because on windows the venv python starts a second python
def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def stop() -> None:
    pids = json.loads(PID_FILE.read_text()) if PID_FILE.exists() else {}
    for name, pid in pids.items():
        kill_tree(pid)
        print(f"stopped {name} (pid {pid})")
    PID_FILE.unlink(missing_ok=True)
    time.sleep(1)
    still = [n for n, p in SERVERS.items() if is_up(p)]
    print("still listening:", still if still else "none")


def start() -> None:
    already = [n for n, p in SERVERS.items() if is_up(p)]
    if already:
        sys.exit(f"already running on their ports: {already}. run with --stop first")
    procs = {}
    for name in SERVERS:
        procs[name] = subprocess.Popen([sys.executable, "-m", f"bank_mcp.{name}"], cwd=BACKEND)
        print(f"started {name} (pid {procs[name].pid}) on port {SERVERS[name]}", flush=True)
    PID_FILE.write_text(json.dumps({n: p.pid for n, p in procs.items()}))

    deadline = time.time() + 40
    while time.time() < deadline and not all(is_up(p) for p in SERVERS.values()):
        if any(p.poll() is not None for p in procs.values()):
            break
        time.sleep(0.5)
    down = [n for n, p in SERVERS.items() if not is_up(p)]
    if down:
        print("these did not start:", down, flush=True)
        for p in procs.values():
            kill_tree(p.pid)
        PID_FILE.unlink(missing_ok=True)
        sys.exit(1)
    print("all three servers are up", flush=True)

    try:
        while all(p.poll() is None for p in procs.values()):
            time.sleep(1)
        print("a server exited, stopping the others", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs.values():
            kill_tree(p.pid)
        PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    stop() if "--stop" in sys.argv else start()
