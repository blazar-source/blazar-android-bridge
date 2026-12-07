#!/usr/bin/env bash
# Clean-host, single-owner installation. Does not configure the public proxy.
set -Eeuo pipefail
umask 077
[[ $EUID -eq 0 ]] || { echo "Run using sudo on a clean Linux host."; exit 1; }
[[ $# -eq 1 ]] || { echo "Usage: sudo bash deploy/install.sh https://android.example.com"; exit 1; }
src=$(cd -- "$(dirname -- "$0")/.." && pwd)
export BLAZAR_ANDROID_ORIGIN="$1"
python3 "$src/public_config.py" >/dev/null
host=$(printf '%s' "$BLAZAR_ANDROID_ORIGIN" | cut -c9-)
app=/opt/blazar-android-native
cfg=/etc/blazar-android-native
agent=blazar-android-native-agent
gateway=blazar-android-native-mcp
group=blazar-android-native-ipc
agent_state=/var/lib/blazar-android-native-agent
gateway_state=/var/lib/blazar-android-native-mcp
status_state=/var/lib/blazar-android-native-status
units="blazar-native-pairing.service blazar-native-commands.service blazar-native-mcp.service blazar-native-status.service blazar-native-status.timer"
for cmd in python3 systemctl systemd-analyze runuser groupadd useradd getent ss install curl sed cut; do
    command -v "$cmd" >/dev/null || { echo "Missing command: $cmd"; exit 1; }
done
for p in "$app" "$cfg" "$agent_state" "$gateway_state" "$status_state" /run/blazar-android-native-ipc; do
    [[ ! -e "$p" && ! -L "$p" ]] || { echo "Existing installation/state: $p; refusing overwrite."; exit 1; }
done
for name in "$agent" "$gateway"; do
    ! getent passwd "$name" >/dev/null || { echo "Account exists: $name"; exit 1; }
done
! getent group "$group" >/dev/null || { echo "Group already exists."; exit 1; }
for unit in $units; do
    [[ ! -e /etc/systemd/system/"$unit" && ! -L /etc/systemd/system/"$unit" ]] || { echo "Unit exists: $unit"; exit 1; }
done
for port in 18768 18769 18770; do
    [[ -z "$(ss -H -ltn "sport = :$port")" ]] || { echo "Port $port already occupied."; exit 1; }
done
echo "Install standalone BLAZAR Android Native for $BLAZAR_ANDROID_ORIGIN?"
echo "Creates dedicated accounts, private state, Python venv and loopback systemd services."
echo "Does not change existing firewall, proxy, certificates or SSH."
read -r -p "Type INSTALL to continue: " answer
[[ "$answer" == INSTALL ]] || exit 0
trap 'echo "Installation incomplete; preserve state, inspect the reported error. No automatic deletion or retry." >&2' ERR

groupadd --system "$group"
useradd --system --gid "$group" --no-create-home --shell /usr/sbin/nologin "$agent"
useradd --system --gid "$group" --no-create-home --shell /usr/sbin/nologin "$gateway"
install -d -m 0755 "$app"
install -d -m 0750 -o root -g "$group" "$cfg"
install -d -m 0700 -o "$agent" -g "$group" "$agent_state"
install -d -m 0700 -o "$gateway" -g "$group" "$gateway_state"
install -d -m 0750 -o "$agent" -g "$group" "$status_state"

modules="public_config.py agent_pairing.py agent_transport.py android_oauth_authority.py android_owner_gateway.py command_ipc.py command_service.py command_transport.py control_contract.py control_tools.py native_commands.py native_registry.py oauth_gateway.py oauth_security.py owner_device_access.py owner_enrollment.py publish_native_status.py requirements-native-mcp.txt"
for f in $modules; do install -m 0644 "$src/$f" "$app/$f"; done
(umask 022
    python3 -m venv "$app/venv"
    "$app/venv/bin/python" -m pip install --disable-pip-version-check --no-input --only-binary=:all: -r "$app/requirements-native-mcp.txt"
    "$app/venv/bin/python" -m pip check
)
printf 'BLAZAR_ANDROID_ORIGIN=%s\n' "$BLAZAR_ANDROID_ORIGIN" > "$cfg/origin.env"
chmod 0640 "$cfg/origin.env"
chgrp "$group" "$cfg/origin.env"
printf '{"devices":[]}\n' > "$cfg/devices.json"
chmod 0640 "$cfg/devices.json"
chgrp "$group" "$cfg/devices.json"
# The verifier is created interactively by the gateway account, never printed.
runuser -u "$gateway" -- env BLAZAR_ANDROID_ORIGIN="$BLAZAR_ANDROID_ORIGIN" \
    "$app/venv/bin/python" "$app/android_oauth_authority.py" hash-password \
    --password-file "$gateway_state/owner.hash"
runuser -u "$agent" -- env BLAZAR_ANDROID_ORIGIN="$BLAZAR_ANDROID_ORIGIN" \
    "$app/venv/bin/python" -c 'import sys; sys.path.insert(0,"/opt/blazar-android-native"); from agent_pairing import Store; Store("/var/lib/blazar-android-native-agent/devices.sqlite3")'
runuser -u "$agent" -- "$app/venv/bin/python" "$app/publish_native_status.py" \
    "$agent_state/devices.sqlite3" "$status_state/status.json"

uid=$(id -u "$gateway")
for unit in $units; do
    sed "s/@MCP_UID@/$uid/g" "$src/deploy/systemd/$unit" > "/etc/systemd/system/$unit"
    chmod 0644 "/etc/systemd/system/$unit"
done
for unit in $units; do systemd-analyze verify "/etc/systemd/system/$unit"; done
sed "s/android.example.com/$host/g" "$src/deploy/Caddyfile.example" > "$cfg/Caddyfile.example"
chmod 0644 "$cfg/Caddyfile.example"
systemctl daemon-reload
systemctl enable --now blazar-native-pairing.service blazar-native-commands.service
for i in {1..20}; do [[ -S /run/blazar-android-native-ipc/commands.sock ]] && break; sleep 1; done
[[ -S /run/blazar-android-native-ipc/commands.sock ]]
systemctl enable --now blazar-native-status.timer
systemctl enable --now blazar-native-mcp.service
for i in {1..20}; do
    if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:18769/.well-known/oauth-authorization-server >/dev/null; then break; fi
    sleep 1
done
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:18769/.well-known/oauth-authorization-server | \
    python3 -c 'import json,os,sys; assert json.load(sys.stdin)["issuer"].rstrip("/")==os.environ["BLAZAR_ANDROID_ORIGIN"]'
[[ $(curl --noproxy '*' -sS --max-time 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:18769/mcp) == 401 ]]
systemctl is-active blazar-native-pairing.service blazar-native-commands.service blazar-native-mcp.service blazar-native-status.timer
echo "Native loopback services ready. Configure HTTPS using $cfg/Caddyfile.example and the bilingual guide."
