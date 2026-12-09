#!/usr/bin/env python3
"""Process-group daemon and macOS caffeinate manager for The Night Shift."""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


def daemons_file(workspace: Path) -> Path:
    return workspace / ".night-shift" / "daemons.json"


def load_daemons(workspace: Path) -> Dict[str, Any]:
    path = daemons_file(workspace)
    if not path.exists():
        return {"daemons": [], "caffeinate_pid": None}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"daemons": [], "caffeinate_pid": None}


def save_daemons(workspace: Path, data: Dict[str, Any]) -> None:
    path = daemons_file(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def wait_for_health(url: str, timeout_s: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if 200 <= resp.status < 500:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _kill_pgid_or_pid(pid: int, pgid: Optional[int], grace_s: float = 4.0) -> bool:
    """Terminate a process group (or PID fallback) cleanly, escalating to SIGKILL."""
    target = pgid if pgid and pgid > 0 else pid
    use_pg = bool(pgid and pgid > 0)

    def _alive() -> bool:
        try:
            waited_pid, _ = os.waitpid(pid, os.WNOHANG)
            if waited_pid == pid:
                return False
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    if not _alive():
        return True

    try:
        if use_pg:
            os.killpg(target, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False

    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if not _alive():
            return True
        time.sleep(0.2)

    try:
        if use_pg:
            os.killpg(target, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False

    time.sleep(0.2)
    return not _alive()


def start_daemon(
    workspace: Path,
    name: str,
    command: str,
    port: Optional[int] = None,
    health_url: Optional[str] = None,
    wait_s: float = 25.0,
) -> Dict[str, Any]:
    if port is not None and is_port_in_use(port):
        raise RuntimeError(f"Port {port} is already in use before starting '{name}'.")

    log_dir = workspace / ".night-shift" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"daemon-{name}.log"
    with open(log_path, "ab") as log_file:
        proc = subprocess.Popen(
            command,
            cwd=str(workspace),
            shell=True,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    pgid = os.getpgid(proc.pid)

    entry = {
        "name": name,
        "command": command,
        "pid": proc.pid,
        "pgid": pgid,
        "port": port,
        "health_url": health_url,
        "log_path": str(log_path),
        "started_at": datetime.now(timezone.utc).isoformat(),
    }

    data = load_daemons(workspace)
    data["daemons"] = [d for d in data.get("daemons", []) if d.get("name") != name]
    data["daemons"].append(entry)
    save_daemons(workspace, data)

    if health_url:
        ok = wait_for_health(health_url, timeout_s=wait_s)
        if not ok:
            stop_daemon(workspace, name)
            raise RuntimeError(
                f"Daemon '{name}' failed health check at {health_url} within {wait_s}s. See {log_path}"
            )
    return entry


def stop_daemon(workspace: Path, name: str) -> bool:
    data = load_daemons(workspace)
    remaining: List[Dict[str, Any]] = []
    stopped = True
    for entry in data.get("daemons", []):
        if entry.get("name") == name:
            ok = _kill_pgid_or_pid(entry["pid"], entry.get("pgid"))
            stopped = stopped and ok
        else:
            remaining.append(entry)
    data["daemons"] = remaining
    save_daemons(workspace, data)
    return stopped


def stop_daemons(workspace: Path) -> Dict[str, Any]:
    """Stop all tracked daemons while preserving `caffeinate_pid`."""
    data = load_daemons(workspace)
    results: List[Dict[str, Any]] = []
    for entry in data.get("daemons", []):
        ok = _kill_pgid_or_pid(entry["pid"], entry.get("pgid"))
        results.append({"name": entry.get("name"), "pid": entry.get("pid"), "stopped": ok})
    save_daemons(workspace, {"daemons": [], "caffeinate_pid": data.get("caffeinate_pid")})
    return {"daemons_stopped": results, "caffeinate_preserved": data.get("caffeinate_pid") is not None}


def stop_all(workspace: Path) -> Dict[str, Any]:
    res = stop_daemons(workspace)
    data = load_daemons(workspace)
    caff_pid = data.get("caffeinate_pid")
    caff_stopped = True
    if caff_pid:
        caff_stopped = _kill_pgid_or_pid(int(caff_pid), None, grace_s=1.0)

    save_daemons(workspace, {"daemons": [], "caffeinate_pid": None})
    return {"daemons_stopped": res["daemons_stopped"], "caffeinate_stopped": caff_stopped}


def start_caffeinate(workspace: Path, watch_pid: Optional[int] = None) -> Optional[int]:
    if sys.platform != "darwin":
        return None
    cmd = ["caffeinate", "-ims"]
    if watch_pid:
        cmd.extend(["-w", str(watch_pid)])
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    data = load_daemons(workspace)
    data["caffeinate_pid"] = proc.pid
    save_daemons(workspace, data)
    return proc.pid


def main() -> int:
    parser = argparse.ArgumentParser(description="Night Shift daemon & caffeinate controller")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="Start a tracked local daemon")
    p_start.add_argument("--name", required=True)
    p_start.add_argument("--command", required=True)
    p_start.add_argument("--port", type=int, default=None)
    p_start.add_argument("--health-url", default=None)
    p_start.add_argument("--wait", type=float, default=25.0)

    p_stop = sub.add_parser("stop", help="Stop a named daemon")
    p_stop.add_argument("--name", required=True)

    sub.add_parser("stop-daemons", help="Stop all tracked daemons (keep caffeinate alive)")
    sub.add_parser("stop-all", help="Stop all tracked daemons and caffeinate")
    sub.add_parser("status", help="Show tracked daemons")

    p_caff = sub.add_parser("caffeinate", help="Start macOS caffeinate -ims")
    p_caff.add_argument("--watch-pid", type=int, default=None)

    args = parser.parse_args()
    ws = Path(args.workspace).resolve()

    if args.cmd == "start":
        entry = start_daemon(ws, args.name, args.command, args.port, args.health_url, args.wait)
        print(json.dumps(entry, indent=2))
    elif args.cmd == "stop":
        ok = stop_daemon(ws, args.name)
        print(json.dumps({"name": args.name, "stopped": ok}))
        return 0 if ok else 1
    elif args.cmd == "stop-daemons":
        res = stop_daemons(ws)
        print(json.dumps(res, indent=2))
    elif args.cmd == "stop-all":
        res = stop_all(ws)
        print(json.dumps(res, indent=2))
    elif args.cmd == "status":
        print(json.dumps(load_daemons(ws), indent=2))
    elif args.cmd == "caffeinate":
        pid = start_caffeinate(ws, args.watch_pid)
        print(json.dumps({"caffeinate_pid": pid}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
