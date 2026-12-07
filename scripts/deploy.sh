#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="$REPO_DIR"
RUN_USER="${SUDO_USER:-$(id -un)}"
RUN_GROUP=""
OUTPUT_DIR=""
DRY_RUN=0
ENABLE_LOCAL_WEB=0
BACKUP_ROOT="${TPMS_LEGACY_TLS_BACKUP:-/var/lib/lc150-tpms/legacy-tls}"

usage() {
    cat <<'EOF'
Usage: deploy.sh [options]

  --dry-run                 Render and validate without system changes
  --output-dir DIR          Where rendered units are written
  --install-dir DIR         Checkout location used in the units
  --user USER               User for the optional loopback web service
  --group GROUP             Group for the optional loopback web service
  --enable-local-web        Enable the loopback-only diagnostic web service
  -h, --help                Show this help

The default installs and starts the daemon only. The phone UI is the
GitHub Pages PWA. The optional local web service listens on 127.0.0.1:8080.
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
        -h|--help) usage; exit 0 ;;
        *) echo "deploy.sh: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ -z "$RUN_GROUP" ]; then
    RUN_GROUP="$(id -gn "$RUN_USER" 2>/dev/null || id -gn)"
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

BOOT_DIR="/boot/firmware"
[ ! -d "$BOOT_DIR" ] && BOOT_DIR="/boot"

echo "=== Deploying LC150 TPMS WIP ==="

# Remove the legacy LAN exposure before installing the replacement units.
sudo systemctl disable --now lc150-web.service >/dev/null 2>&1 || true
sudo install -d -m 0700 /var/lib/lc150-tpms
sudo install -d -m 0700 "$BACKUP_ROOT"
sudo "$PYTHON" "$REPO_DIR/scripts/migrate_legacy_web.py" \
    --install-dir "$INSTALL_DIR" \
    --backup-root "$BACKUP_ROOT"

sudo install -m 0644 "$OUTPUT_DIR/lc150-tpms.service" /etc/systemd/system/lc150-tpms.service
sudo install -m 0644 "$OUTPUT_DIR/lc150-web.service" /etc/systemd/system/lc150-web.service

if [ ! -f "$BOOT_DIR/tpms_config.json" ]; then
    sudo cp "$REPO_DIR/config/tpms_config.example.json" "$BOOT_DIR/tpms_config.json"
fi

sudo systemctl daemon-reload
sudo systemctl enable lc150-tpms.service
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
    rm -f "$OUTPUT_DIR/lc150-tpms.service" "$OUTPUT_DIR/lc150-web.service"
    rmdir "$OUTPUT_DIR" 2>/dev/null || true
fi

echo "=== Deployment complete ==="
