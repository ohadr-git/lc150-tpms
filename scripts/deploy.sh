#!/usr/bin/env bash
set -e
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOOT_DIR="/boot/firmware"
[ ! -d "$BOOT_DIR" ] && BOOT_DIR="/boot"

echo "=== Deploying LC150 TPMS ==="

if ! command -v rtl_433 >/dev/null 2>&1; then
    echo "Installing rtl-433 and rtl-sdr..."
    sudo apt-get update && sudo apt-get install -y rtl-433 rtl-sdr
fi

if [ ! -f /etc/modprobe.d/blacklist-rtlsdr.conf ]; then
    echo "Blacklisting conflicting DVB-T kernel drivers..."
    cat << 'EOF' | sudo tee /etc/modprobe.d/blacklist-rtlsdr.conf >/dev/null
blacklist dvb_usb_rtl28xxu
blacklist rtl2832
blacklist rtl2830
blacklist dvb_usb_v2
EOF
fi

if [ ! -f "$BOOT_DIR/tpms_config.json" ]; then
    sudo cp "$REPO_DIR/config/tpms_config.example.json" "$BOOT_DIR/tpms_config.json"
fi

if [ ! -f "$REPO_DIR/web/cert.pem" ]; then
    openssl req -x509 -newkey rsa:2048 -keyout "$REPO_DIR/web/key.pem" \
        -out "$REPO_DIR/web/cert.pem" -days 365 -nodes -subj "/CN=lc150-tpms.local" 2>/dev/null
fi

chmod +x "$REPO_DIR/daemon/tpms_ble_daemon.py" "$REPO_DIR/scripts/deploy.sh"

sudo ln -sf "$REPO_DIR/systemd/lc150-tpms.service" /etc/systemd/system/lc150-tpms.service
sudo ln -sf "$REPO_DIR/systemd/lc150-web.service" /etc/systemd/system/lc150-web.service

sudo systemctl daemon-reload
sudo systemctl enable --now lc150-tpms.service lc150-web.service
sudo systemctl restart lc150-tpms.service lc150-web.service
echo "=== Services Running! ==="
