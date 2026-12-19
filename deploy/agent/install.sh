#!/usr/bin/env bash
# Adds this Ubuntu/Linux or HiveOS machine to the GPU panel. Run the command the panel shows:
#   curl --proto '=https' --tlsv1.2 -fsSL https://<panel>/agent/install.sh | sudo bash -s -- <code>
#
# It swaps the code for this machine's own token and installs the agent, which finds the cards
# (nvidia-smi) and sends their readings every minute. It never changes fan, power or clock
# settings, never downloads or starts a miner and never touches Docker. Prints nothing secret: the
# token goes straight from the panel's answer into a root-only file.
#
# Run again with a new code from the panel to replace this machine's token (the old one stops).
# A machine set up by an older version keeps the miner settings in its agent.env (legacy).
#
# On the machine that runs the panel (a native install: /etc/gpu-platform/env exists) it only swaps
# the code for the token and turns on the agent that came with the panel; it installs no file of
# its own there.
set -euo pipefail

PANEL_URL='__PANEL_URL__'
APP=/opt/gpu-platform
ETC=/etc/gpu-platform
STATE=/var/lib/gpu-platform
UNIT=gpu-platform-agent
TMP=""

fail() { echo "error: $*" >&2; exit 1; }
cleanup() { [[ -n $TMP ]] && rm -rf "$TMP"; return 0; }

# Everything runs inside main: bash reads this script from the pipe, so nothing runs until all
# of it has arrived, and no command can swallow the rest of it from stdin.
main() {
  local code="${1:-}"
  case $PANEL_URL in
    https://*) ;;
    *) fail "this copy of install.sh has no panel address, because the panel has no public host" \
            "name set (ALLOWED_HOSTS). Set it, then use the install command the panel shows." ;;
  esac
  local usage="curl --proto '=https' --tlsv1.2 -fsSL $PANEL_URL/agent/install.sh | sudo bash -s -- <code from the panel>"
  [[ $EUID -eq 0 ]] || fail "run it as root: $usage"
  [[ $code =~ ^[A-Za-z0-9_-]{16,200}$ ]] || fail "give the code from the panel: $usage"
  # The machine that runs the panel: its agent and unit come with the panel (install-native.sh).
  local panel_host=""
  if [[ -e $ETC/env ]]; then
    panel_host="$(sed -n 's/^ALLOWED_HOSTS=\([^,]*\).*/\1/p' "$ETC/env" | tr -d '[:space:]')"
    [[ $panel_host =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] \
      || fail "this machine runs the panel, but ALLOWED_HOSTS in $ETC/env has no host name." \
              "Nothing was changed and the code was not used."
    [[ -f $APP/bin/gpu-agent.py && -f /etc/systemd/system/$UNIT.service ]] \
      || fail "this machine runs the panel, but its agent is missing: run the panel's" \
              "install-native.sh again first. The code was not used."
  fi
  command -v nvidia-smi >/dev/null \
    || fail "nvidia-smi was not found. Install the NVIDIA driver, then run the command again." \
            "Nothing was changed and the code was not used."
  local tool
  for tool in curl python3 systemctl; do
    command -v "$tool" >/dev/null \
      || fail "$tool was not found. Install it, then run the command again. The code was not used."
  done
  local os=linux
  if [[ -d /hive ]]; then os=hiveos; fi
  local python
  python="$(command -v python3)"

  umask 077
  TMP="$(mktemp -d)"
  trap cleanup EXIT

  if [[ -z $panel_host ]]; then
    echo "==> downloading the agent from $PANEL_URL"
    curl --proto '=https' --tlsv1.2 -fsS --max-time 60 -o "$TMP/gpu-agent.py" \
        "$PANEL_URL/agent/gpu-agent.py" </dev/null \
      || fail "could not download the agent from $PANEL_URL. Check this machine's internet" \
              "connection. The code was not used."
    "$python" -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' \
        "$TMP/gpu-agent.py" </dev/null 2>/dev/null \
      || fail "what came back from $PANEL_URL is not the agent. The code was not used."
  fi

  echo "==> exchanging the code for this machine's token"
  # The code goes in a file, not on curl's command line.
  CODE="$code" "$python" -c 'import json, os, socket, sys
json.dump({"code": os.environ["CODE"], "hostname": socket.gethostname()[:255]}, sys.stdout)' \
    > "$TMP/request.json" </dev/null
  code=""
  local status
  status="$(curl --proto '=https' --tlsv1.2 -sS --max-time 60 -o "$TMP/reply.json" -w '%{http_code}' \
      -H 'Content-Type: application/json' --data-binary "@$TMP/request.json" \
      "$PANEL_URL/api/agent/enroll" </dev/null)" \
    || fail "could not reach the panel at $PANEL_URL. Nothing was installed; the code still" \
            "works, so run the command again."
  rm -f "$TMP/request.json"
  case $status in
    200) ;;
    400) fail "the panel did not accept the code: it is wrong, already used or replaced by a" \
              "newer one. Make a new one on the panel." ;;
    429) fail "too many wrong codes were tried from this address. Wait 15 minutes, then try" \
              "again." ;;
    *) fail "the panel answered HTTP $status. Nothing was installed." ;;
  esac

  # The token goes from the answer into agent.env without passing through the shell. Values are
  # written quoted as the shell quotes them; gpu-agent.py reads them back exactly. Miner settings
  # an older install left in agent.env are kept as they were. On the panel's own machine the agent
  # posts to the local nginx under the panel's host name, with no AGENT_OS (its own branch).
  local device
  device="$("$python" - "$TMP/reply.json" "$TMP/agent.env" "$PANEL_URL" "$os" "$ETC/agent.env" \
      "$panel_host" <<'PY'
import json, os, re, shlex, sys

reply_path, env_path, panel, os_name, old_path, panel_host = sys.argv[1:7]
with open(reply_path, encoding="utf-8") as f:
    reply = json.load(f)
token = reply.get("token")
if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,256}", token):
    sys.exit("the panel's answer has no usable token")
kept = {}
if os.path.exists(old_path):
    with open(old_path, encoding="utf-8") as f:
        for line in f:
            key, _, raw = line.strip().partition("=")
            if key in ("MINER_KIND", "MINER_START", "MINER_PROCESS", "MINER_USER"):
                try:
                    kept[key] = " ".join(shlex.split(raw))
                except ValueError:
                    pass
if panel_host:
    values = [("PANEL_URL", "http://127.0.0.1:8080"), ("PANEL_HOST", panel_host),
              ("AGENT_TOKEN", token)]
else:
    values = [("PANEL_URL", panel), ("AGENT_TOKEN", token), ("AGENT_OS", os_name),
              ("MINER_KIND", kept.pop("MINER_KIND", "none")), *kept.items()]
with open(env_path, "w", encoding="utf-8") as f:
    f.write("# Written by install.sh from the panel's answer. It holds this machine's token.\n")
    for key, value in values:
        f.write(f"{key}={shlex.quote(value)}\n")
print(re.sub(r"[\x00-\x1f\x7f]", " ", str(reply.get("device") or "this machine")))
PY
  )" || fail "the panel's answer could not be read. Nothing was installed; make a new code."
  rm -f "$TMP/reply.json"
  device="${device//$'\r'/}"

  if [[ -n $panel_host ]]; then
    echo "==> turning on the panel's own agent"
    # systemd reads agent.env as root for the unit; the agent never opens it itself.
    install -m 640 -o root -g root "$TMP/agent.env" "$ETC/agent.env"
    rm -f "$TMP/agent.env"
    systemctl enable -q --now "$UNIT.timer" </dev/null
    first_reading
    echo "ready: $device"
    return 0
  fi

  echo "==> installing the agent"
  install -d -m 755 "$APP" "$APP/bin"
  install -d -m 750 "$ETC" "$STATE"
  install -m 755 "$TMP/gpu-agent.py" "$APP/bin/gpu-agent.py"
  install -m 640 -o root -g root "$TMP/agent.env" "$ETC/agent.env"
  # A new token: a miner choice kept from an older install is carried out from scratch.
  rm -f "$TMP/agent.env" "$STATE/miner.state" /run/gpu-platform/miner.state \
        /run/gpu-platform/miner.started

  cat > "/etc/systemd/system/$UNIT.service" <<EOF
[Unit]
Description=GPU panel agent: finds the cards and sends their readings
Wants=network-online.target
After=network-online.target
ConditionPathExists=$ETC/agent.env

[Service]
Type=oneshot
# It reads agent.env itself, so every value keeps its quotes exactly.
Environment=AGENT_ENV_FILE=$ETC/agent.env
Environment=PATH=/hive/bin:/hive/sbin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=$python $APP/bin/gpu-agent.py
Nice=10
TimeoutStartSec=180
# Sandboxing kept mild: on a legacy install the agent also starts a miner (HiveOS's own tools).
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=read-only
ProtectKernelTunables=true
ProtectKernelModules=true
EOF
  cat > "/etc/systemd/system/$UNIT.timer" <<EOF
[Unit]
Description=Send the GPU readings to the panel every minute

[Timer]
OnCalendar=*:*:00
AccuracySec=5s

[Install]
WantedBy=timers.target
EOF
  chmod 644 "/etc/systemd/system/$UNIT.service" "/etc/systemd/system/$UNIT.timer"
  systemctl daemon-reload </dev/null
  systemctl enable -q --now "$UNIT.timer" </dev/null

  first_reading
  echo "ready: $device"
}

first_reading() {
  echo "==> first reading"
  if systemctl start "$UNIT.service" </dev/null; then
    journalctl -u "$UNIT.service" -n 1 -o cat --no-pager </dev/null | sed 's/^/    /' || true
  else
    echo "    the first reading failed; the agent tries again every minute." \
         "See: journalctl -u $UNIT -n 20" >&2
  fi
}

main "$@"
exit 0
