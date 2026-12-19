#!/usr/bin/env python3
"""Reads GPU sensors with nvidia-smi and posts them to the panel. Read-only on the hardware: it
never changes fan, power or clock settings: the panel only reads the hardware it watches. Uses only
the standard library.

Config (environment) on the machine that runs the panel: PANEL_URL (default the local nginx),
PANEL_HOST (else the first ALLOWED_HOSTS) and AGENT_TOKEN (else /var/lib/gpu-platform/agent.token,
if one was put there by hand). The panel's "Add machine" command, run on that machine, writes
PANEL_URL, PANEL_HOST and AGENT_TOKEN to /etc/gpu-platform/agent.env, which its unit loads.

On a machine added with the panel's install command (https://<panel>/agent/install.sh <code>)
the service sets AGENT_ENV_FILE=/etc/gpu-platform/agent.env, which install.sh wrote from the
panel's answer: PANEL_URL, AGENT_TOKEN, AGENT_OS (linux or hiveos) and MINER_KIND=none, so the
agent only finds the cards and sends their readings; it starts and stops nothing.
Legacy: a machine set up by an older install may also have MINER_KIND (srbminer or kryptex),
MINER_START, MINER_PROCESS and MINER_USER there (a new code keeps them). Then the agent stops and
starts that miner itself as the panel asks. The command it runs is only ever MINER_START from that
file, never anything in a reply. On Linux it controls only the miner it started itself, in the
transient unit gpu-panel-miner, deciding each minute from what really runs; it never ends a
process by name, and a miner started by hand (a process named exactly MINER_PROCESS) is left alone.
Without AGENT_OS and MINER_KIND (the machine that runs the panel) the choice goes to mining.wanted
for gpu-miner-control.sh (legacy too: the panel no longer offers a mining switch, so the reply
keeps asking for mining).
"""

import csv
import io
import json
import os
import posixpath
import shlex
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

TOKEN_FILE = "/var/lib/gpu-platform/agent.token"
MINING_FILE = "/var/lib/gpu-platform/mining.wanted"
# HiveOS: the last choice carried out ("on" or "off"). Under /run, so a reboot clears it.
MINER_STATE_FILE = "/run/gpu-platform/miner.state"
# Linux: when this agent last started the miner unit, to notice a miner that exits at once.
STARTED_FILE = "/run/gpu-platform/miner.started"
RESTART_GAP_SECONDS = 300
PROC_ROOT = "/proc"
COMM_LEN = 15  # the kernel keeps this much of a process name
# The one miner this agent starts and stops runs in this transient unit, so it outlives the agent's
# one-shot run, and stopping the unit ends its whole process tree.
MINER_UNIT = "gpu-panel-miner"
HAND_MINER = ("a miner started by hand is running outside the panel's control; the panel leaves "
              "it alone")
# Only used to notice a miner started by hand (never to stop one). A process in one of these
# control groups belongs to a container (a renter's, perhaps), so it doesn't count; nor does one in
# the panel's own miner unit, which is not started by hand.
CONTAINER_MARKS = ("docker", "containerd", "kubepods", "libpod", "lxc")
OWN_UNIT_MARK = f"/{MINER_UNIT}.service"
# Words in a start command that launch the miner rather than being it.
LAUNCHERS = {"sh", "bash", "dash", "zsh", "env", "exec", "nohup", "setsid", "nice", "stdbuf",
             "sudo", "runuser", "su", "python", "python3", "screen", "tmux"}
# Two unrelated public resolvers: the rig is online if it can open a connection to either.
INTERNET_CHECKS = (("1.1.1.1", 443), ("8.8.8.8", 443))
FIELDS = (
    "index,name,temperature.gpu,temperature.memory,fan.speed,utilization.gpu,power.draw,"
    "memory.used,memory.total,uuid,pci.bus_id"
)


def number(text):
    """nvidia-smi prints [N/A] or [Not Supported] when a card has no such sensor: that stays
    empty, never zero."""
    text = text.strip()
    try:
        float(text)
    except ValueError:
        return None
    return text


def text_or_none(text):
    text = text.strip()
    return text[:64] if text and not text.startswith("[") else None


def whole(text):
    value = number(text)
    return int(float(value)) if value is not None else None


def read_gpus():
    out = subprocess.run(
        ["nvidia-smi", f"--query-gpu={FIELDS}", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=20, check=True,
    ).stdout
    gpus = []
    for row in csv.reader(io.StringIO(out)):
        if len(row) != 11:
            continue
        gpus.append({
            "index": int(row[0]), "name": row[1].strip()[:128], "temp_c": number(row[2]),
            "memory_temp_c": number(row[3]), "fan_percent": number(row[4]),
            "utilization_percent": number(row[5]), "power_w": number(row[6]),
            "memory_used_mb": whole(row[7]), "memory_total_mb": whole(row[8]),
            # The card's own identity, so the panel knows it whichever slot it is moved to.
            "uuid": text_or_none(row[9]), "bus_id": text_or_none(row[10]),
        })
    makers = subsystems()
    for gpu in gpus:
        if gpu["uuid"] in makers:
            gpu["subsystem"] = makers[gpu["uuid"]]
    return gpus


def subsystems():
    """{card UUID: its PCI subsystem ("0x38821462"), which says who made it}. Asked on its own so a
    driver that doesn't know the field leaves the readings as they were."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=uuid,pci.sub_device_id", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=20, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    makers = {}
    for row in csv.reader(io.StringIO(out)):
        if len(row) == 2 and text_or_none(row[0]) and text_or_none(row[1]):
            makers[row[0].strip()] = row[1].strip()[:16]
    return makers


def uptime():
    with open("/proc/uptime", encoding="ascii") as f:
        return int(float(f.read().split()[0]))


def internet():
    """The panel runs on this machine, so posting to it proves nothing about the internet. A rig
    that can't reach the outside can't be rented or mine, and the panel shouldn't count it as
    working. Only opens and closes a connection; nothing is sent."""
    for host, port in INTERNET_CHECKS:
        try:
            with socket.create_connection((host, port), timeout=3):
                return True
        except OSError:
            continue
    return False


def load_env_file(path):
    """KEY=value lines, with values quoted as the shell quotes them (install.sh writes them with
    Python's shlex.quote). Read here rather than by systemd so a start command keeps every quote
    and $ exactly. A line that doesn't parse is skipped."""
    values = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, raw = line.partition("=")
            key = key.strip()
            if not key.isidentifier():
                continue
            try:
                words = shlex.split(raw)
            except ValueError:
                continue
            values[key] = " ".join(words)
    return values


def config():
    cfg = dict(os.environ)
    path = os.environ.get("AGENT_ENV_FILE")
    if path:
        cfg.update(load_env_file(path))
    return cfg


def keep_mining_choice(reply):
    """gpu-miner-control.sh, which runs as root, reads this and carries it out."""
    try:
        wanted = json.loads(reply).get("mining")
        if wanted is not None:
            with open(MINING_FILE, "w", encoding="ascii") as f:
                f.write("on\n" if wanted else "off\n")
    except (OSError, ValueError) as exc:
        print(f"could not keep the mining choice: {type(exc).__name__}", file=sys.stderr)


# ---------------------------------------------------------------- miner control (new machines)


def program_path(command):
    """The first program in a start command, past variable settings, options and launchers such
    as bash or nohup. Used only to pick the miner's working directory when it is an absolute
    path; never to find or stop a process."""
    try:
        words = shlex.split(command or "")
    except ValueError:
        words = (command or "").split()
    for word in words:
        name = word.split("=", 1)[0]
        if "=" in word and name.isidentifier():
            continue
        if word.startswith("-") or posixpath.basename(word) in LAUNCHERS:
            continue
        return word if posixpath.basename(word) else None
    return None


def _not_by_hand(base):
    """In a container, or in the panel's own miner unit."""
    try:
        with open(posixpath.join(base, "cgroup"), encoding="utf-8", errors="replace") as f:
            groups = f.read()
            if OWN_UNIT_MARK in groups or any(mark in groups for mark in CONTAINER_MARKS):
                return True
    except OSError:
        return True  # can't tell: it doesn't count
    try:
        own = os.readlink(posixpath.join(PROC_ROOT, "self", "ns", "pid"))
        return os.readlink(posixpath.join(base, "ns", "pid")) != own
    except OSError:
        return False


def hand_started_miners(cfg):
    """Read-only: processes outside containers and the panel's miner unit whose name
    (/proc/<pid>/comm) is exactly MINER_PROCESS, ignoring case. The kernel keeps 15 characters
    of a name, so the comparison does too. Empty MINER_PROCESS: none are looked for. Never used
    to stop anything."""
    wanted = (cfg.get("MINER_PROCESS") or "").strip().lower()[:COMM_LEN]
    if not wanted:
        return []
    found = []
    try:
        entries = os.listdir(PROC_ROOT)
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        base = posixpath.join(PROC_ROOT, entry)
        try:
            with open(posixpath.join(base, "comm"), encoding="utf-8", errors="replace") as f:
                name = f.read().strip().lower()
        except OSError:
            continue
        if name == wanted and not _not_by_hand(base):
            found.append(int(entry))
    return found


def unit_state():
    """True when the miner unit runs, False when it doesn't, None when systemd can't be asked.
    `show` answers with the state and exit 0 for any unit, even one that doesn't exist (inactive),
    so a failure is only ever systemd's, unlike `is-active`, whose exit codes mix the two."""
    try:
        result = subprocess.run(["systemctl", "show", "-p", "ActiveState", "--value", MINER_UNIT],
                                capture_output=True, text=True, timeout=30,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"could not ask systemd about the miner: {type(exc).__name__}", file=sys.stderr)
        return None
    state = (result.stdout or "").strip() if result.returncode == 0 else ""
    if state in ("active", "activating", "reloading"):
        return True
    if state in ("inactive", "failed", "deactivating"):
        return False
    print(f"could not ask systemd about the miner: exit {result.returncode}", file=sys.stderr)
    return None


def _started_at():
    try:
        with open(STARTED_FILE, encoding="ascii") as f:
            return float(f.read().strip())
    except (OSError, ValueError):
        return None


def _run_file(path, text):
    """Files under /run are gone after a reboot, which is the point."""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(text)
    except OSError as exc:
        print(f"could not write {path}: {type(exc).__name__}", file=sys.stderr)


def _forget_start():
    try:
        os.remove(STARTED_FILE)
    except OSError:
        pass


def start_unit(cfg):
    command = (cfg.get("MINER_START") or "").strip()
    args = ["systemd-run", f"--unit={MINER_UNIT}", "--collect", "--quiet"]
    user = (cfg.get("MINER_USER") or "").strip()
    if user:
        args.append(f"--uid={user}")
    path = program_path(command)
    if path and posixpath.isabs(path):
        args.append(f"--property=WorkingDirectory={posixpath.dirname(path)}")
    args += ["/bin/sh", "-c", command]
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=60,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"could not start the miner: {type(exc).__name__}", file=sys.stderr)
        return
    if result.returncode != 0:
        print(f"could not start the miner: systemd-run exit {result.returncode}", file=sys.stderr)
        return
    _run_file(STARTED_FILE, f"{time.time():.0f}\n")
    print("mining started as chosen on the panel")


def linux_control(wanted, cfg):
    """Every run, from what is really running: no memory of past choices, so a reboot or a crash
    is put right within a minute. Only the unit this agent starts is ever stopped."""
    active = unit_state()
    if active is None:
        return  # unknown: nothing this run
    if not wanted:
        _forget_start()
        if active:
            try:
                subprocess.run(["systemctl", "stop", MINER_UNIT], capture_output=True, text=True,
                               timeout=90, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"could not stop the miner: {type(exc).__name__}", file=sys.stderr)
            if unit_state() is False:
                print("mining stopped as chosen on the panel")
            else:
                print("the miner did not stop; trying again next minute", file=sys.stderr)
        if hand_started_miners(cfg):  # looked for after the stop, which ends the panel's own
            print("mining is off on the panel, but " + HAND_MINER)
        return
    if active:
        return
    if hand_started_miners(cfg):
        print("mining is on on the panel; " + HAND_MINER)
        return
    if not (cfg.get("MINER_START") or "").strip():
        return  # nothing to start with; install.sh said so
    started = _started_at()
    if started is not None:
        print("the miner exited; check that the start command stays in the foreground",
              file=sys.stderr)
        # A start "in the future" (the clock went back) counts as long enough ago.
        if 0 <= time.time() - started < RESTART_GAP_SECONDS:
            return
    start_unit(cfg)


def hive_miner(action):
    """HiveOS's own command: its watchdog would bring back a miner that was simply killed."""
    try:
        result = subprocess.run(["miner", action], capture_output=True, text=True, timeout=90,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"miner {action} failed: {type(exc).__name__}", file=sys.stderr)
        return False
    if result.returncode != 0:
        print(f"miner {action} failed: exit {result.returncode}", file=sys.stderr)
        return False
    return True


def hive_control(wanted):
    """Only on a change since the last one carried out. The record lives under /run, so after a
    reboot (when HiveOS starts its miner again by itself) the panel's choice is carried out anew."""
    target = "on" if wanted else "off"
    try:
        with open(MINER_STATE_FILE, encoding="ascii") as f:
            if f.read().strip() == target:
                return
    except OSError:
        pass
    action = "start" if wanted else "stop"
    if hive_miner(action):  # a failure is tried again next minute
        _run_file(MINER_STATE_FILE, target + "\n")
        print(f"miner {action}: done as chosen on the panel")


def control_miner(wanted, cfg):
    """Kind "none", or a reply without a choice, never runs anything."""
    kind, os_name = cfg.get("MINER_KIND"), cfg.get("AGENT_OS")
    if kind not in ("srbminer", "kryptex") or not isinstance(wanted, bool):
        return
    if os_name == "hiveos":
        hive_control(wanted)
    elif os_name == "linux":
        linux_control(wanted, cfg)


def follow_panel(reply, cfg):
    """Only the reply's `mining` choice is used; whatever else it says about the miner is not."""
    if not (cfg.get("AGENT_OS") and cfg.get("MINER_KIND")):
        keep_mining_choice(reply)
        return
    try:
        wanted = json.loads(reply).get("mining")
    except (ValueError, AttributeError):
        return
    control_miner(wanted, cfg)


def main():
    try:
        cfg = config()
    except OSError as exc:
        print(f"could not read the agent settings: {type(exc).__name__}", file=sys.stderr)
        return 1
    try:
        payload = {"gpus": read_gpus(), "uptime_seconds": uptime(), "internet": internet()}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"could not read GPUs: {type(exc).__name__}", file=sys.stderr)
        return 1
    token = cfg.get("AGENT_TOKEN")
    if not token:
        with open(TOKEN_FILE, encoding="ascii") as f:
            token = f.read().strip()
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token}
    # Only the machine that runs the panel posts to 127.0.0.1 and names the host itself.
    host = cfg.get("PANEL_HOST") or (cfg.get("ALLOWED_HOSTS") or "").split(",")[0].strip()
    if host:
        headers["Host"] = host
    request = urllib.request.Request(
        cfg.get("PANEL_URL", "http://127.0.0.1:8080").rstrip("/") + "/api/telemetry",
        data=json.dumps(payload).encode(), method="POST", headers=headers,
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=15) as resp:
                print(f"sent {len(payload['gpus'])} readings: HTTP {resp.status}")
                follow_panel(resp.read(), cfg)
                return 0
        except urllib.error.HTTPError as exc:
            print(f"panel refused: HTTP {exc.code}", file=sys.stderr)
            return 1
        except OSError as exc:
            print(f"panel unreachable: {type(exc).__name__}", file=sys.stderr)
            time.sleep(5 * (attempt + 1))
    return 1


if __name__ == "__main__":
    sys.exit(main())
