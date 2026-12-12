#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="$REPO_DIR"
RUN_USER="lc150-tpms"
RUN_GROUP=""
OUTPUT_DIR=""
DRY_RUN=0
ENABLE_LOCAL_WEB=0
INITIALIZE_DEFAULTS=0
STATE_DIR="/var/lib/lc150-tpms"
RUNTIME_DIR="/run/lc150-tpms"
CONFIG_TARGET="$STATE_DIR/tpms_config.json"
BACKUP_ROOT="${TPMS_LEGACY_TLS_BACKUP:-$STATE_DIR/legacy-tls}"

usage() {
    cat <<'EOF'
Usage: deploy.sh [options]

  --dry-run                 Render and validate without system changes
  --output-dir DIR          Where rendered units are written
  --install-dir DIR         Checkout location used in the units
  --user USER               Service user (default: lc150-tpms)
  --group GROUP             Service group (default: lc150-tpms)
  --enable-local-web        Enable the loopback-only diagnostic web service
  --initialize-defaults     Create the sample config when no legacy config exists
  -h, --help                Show this help

The default installs and starts the daemon as a dedicated service user.
The phone UI is the GitHub Pages PWA. The optional local web service
listens on 127.0.0.1:8080.
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1; shift ;;
        --output-dir) OUTPUT_DIR="${2:-}"; shift 2 ;;
        --install-dir) INSTALL_DIR="${2:-}"; shift 2 ;;
        --user) RUN_USER="${2:-}"; shift 2 ;;
        --group) RUN_GROUP="${2:-}"; shift 2 ;;
        --enable-local-web) ENABLE_LOCAL_WEB=1; shift ;;
        --initialize-defaults) INITIALIZE_DEFAULTS=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "deploy.sh: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ -z "$RUN_GROUP" ]; then
    if [ "$RUN_USER" = "lc150-tpms" ]; then
        RUN_GROUP="lc150-tpms"
    else
        RUN_GROUP="$(id -gn "$RUN_USER" 2>/dev/null || id -gn)"
    fi
fi
if [ -z "$OUTPUT_DIR" ]; then
    OUTPUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/lc150-units.XXXXXX")"
    TEMP_RENDER=1
else
    mkdir -p "$OUTPUT_DIR"
    TEMP_RENDER=0
fi

PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ]; then
    echo "deploy.sh: python3 is required" >&2
    exit 2
fi

MIGRATE_CONFIG_ARGS=(--target "$CONFIG_TARGET")
if [ "$INITIALIZE_DEFAULTS" -eq 1 ]; then
    MIGRATE_CONFIG_ARGS+=(--initialize-defaults)
fi

# Preflight: every check is read-only and must pass before any system change.
"$PYTHON" "$REPO_DIR/scripts/render_units.py" \
    --install-dir "$INSTALL_DIR" \
    --output-dir "$OUTPUT_DIR" \
    --user "$RUN_USER" \
    --group "$RUN_GROUP" \
    --python "$PYTHON"
"$PYTHON" "$REPO_DIR/scripts/migrate_legacy_web.py" \
    --install-dir "$INSTALL_DIR" \
    --backup-root "$BACKUP_ROOT" \
    --dry-run
"$PYTHON" "$REPO_DIR/scripts/migrate_config.py" \
    "${MIGRATE_CONFIG_ARGS[@]}" \
    --dry-run

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run complete. No system changes were made."
    exit 0
fi

if ! command -v sudo >/dev/null 2>&1; then
    echo "deploy.sh: sudo is required for installation" >&2
    exit 2
fi
if ! command -v systemctl >/dev/null 2>&1; then
    echo "deploy.sh: systemctl is required for installation" >&2
    exit 2
fi

echo "=== Deploying LC150 TPMS WIP ==="

# Prepare: all fallible system changes happen before the running daemon stops.
sudo systemctl disable --now lc150-web.service >/dev/null 2>&1 || true

if ! getent group "$RUN_GROUP" >/dev/null 2>&1; then
    sudo groupadd --system "$RUN_GROUP"
fi
if ! id -u "$RUN_USER" >/dev/null 2>&1; then
    sudo useradd --system --no-create-home --home-dir "$STATE_DIR" \
        --shell /usr/sbin/nologin --gid "$RUN_GROUP" "$RUN_USER"
fi
if ! getent group bluetooth >/dev/null 2>&1; then
    echo "deploy.sh: the bluetooth group is required" >&2
    exit 2
fi
if ! getent group plugdev >/dev/null 2>&1; then
    sudo groupadd --system plugdev
fi
sudo usermod -a -G bluetooth,plugdev "$RUN_USER"
if ! sudo -u "$RUN_USER" test -r "$INSTALL_DIR/daemon/tpms_ble_daemon.py"; then
    echo "deploy.sh: $RUN_USER cannot read $INSTALL_DIR." >&2
    echo "Install the checkout in a world-readable path such as /opt/lc150-tpms and rerun with --install-dir." >&2
    exit 2
fi
sudo install -d -o "$RUN_USER" -g "$RUN_GROUP" -m 0750 "$STATE_DIR" "$RUNTIME_DIR"
sudo install -d -m 0700 "$BACKUP_ROOT"
sudo "$PYTHON" "$REPO_DIR/scripts/migrate_legacy_web.py" \
    --install-dir "$INSTALL_DIR" \
    --backup-root "$BACKUP_ROOT"
sudo "$PYTHON" "$REPO_DIR/scripts/migrate_config.py" \
    "${MIGRATE_CONFIG_ARGS[@]}"
sudo chown "$RUN_USER:$RUN_GROUP" "$CONFIG_TARGET"
sudo chmod 0600 "$CONFIG_TARGET"

sudo install -m 0644 "$OUTPUT_DIR/lc150-tpms.service" /etc/systemd/system/lc150-tpms.service
sudo install -m 0644 "$OUTPUT_DIR/lc150-web.service" /etc/systemd/system/lc150-web.service
sudo install -m 0644 "$OUTPUT_DIR/lc150-tpms-dbus.conf" /etc/dbus-1/system.d/lc150-tpms.conf
sudo systemctl reload dbus 2>/dev/null || echo "D-Bus reload failed; reboot before starting the daemon if it cannot access BlueZ."
sudo systemctl daemon-reload
sudo systemctl enable lc150-tpms.service

# Cutover: the old daemon is stopped only after every step above succeeded.
if sudo systemctl is-active --quiet lc150-tpms.service; then
    sudo systemctl stop lc150-tpms.service
fi
sudo systemctl restart lc150-tpms.service

if [ "$ENABLE_LOCAL_WEB" -eq 1 ]; then
    sudo systemctl enable lc150-web.service
    sudo systemctl restart lc150-web.service
    echo "Local diagnostic web: http://127.0.0.1:8080 (loopback only)"
else
    sudo systemctl disable --now lc150-web.service >/dev/null 2>&1 || true
    echo "Pi web service is disabled. Use the GitHub Pages PWA for the phone UI."
fi

if [ "$TEMP_RENDER" -eq 1 ]; then
    rm -f "$OUTPUT_DIR/lc150-tpms.service" "$OUTPUT_DIR/lc150-web.service" "$OUTPUT_DIR/lc150-tpms-dbus.conf"
    rmdir "$OUTPUT_DIR" 2>/dev/null || true
fi

echo "=== Deployment complete ==="
