#!/bin/bash
# FossilSafe container preparation, run by fossilsafe-firstboot.service on every start.
# Idempotent: creates missing config, keys and certificates on the persistent /data
# volume and never overwrites existing ones.
set -euo pipefail

DATA=/data
ETC="${DATA}/etc"
LIB="${DATA}/lib"
CFG="${ETC}/config.json"

# Container environment (systemd services do not inherit it, so read PID 1's).
container_env() {
  tr '\0' '\n' </proc/1/environ 2>/dev/null | sed -n "s/^$1=//p" | head -1
}
ORIGINS="$(container_env FOSSILSAFE_ALLOWED_ORIGINS || true)"
DOMAIN="$(container_env FOSSILSAFE_DOMAIN || true)"
DOMAIN="${DOMAIN:-fossilsafe.local}"

mkdir -p "${ETC}" "${LIB}" "${LIB}/catalog-backups" /staging
# Let non-root helper processes traverse /data without listing it.
chmod o+x "${DATA}" || true

# Seed non-secret defaults captured at image build time (never overwrite).
if [[ -d /usr/share/fossilsafe/etc-defaults ]]; then
  cp -an /usr/share/fossilsafe/etc-defaults/. "${ETC}/"
fi

if [[ ! -s "${CFG}" ]]; then
  echo "fossilsafe-firstboot: creating ${CFG}"
  CFG="${CFG}" python3 - <<'PY'
import json, os, secrets
data = {
    "db_path": "/var/lib/fossilsafe/lto_backup.db",
    "credential_key_path": "/var/lib/fossilsafe/credential_key.bin",
    "catalog_backup_dir": "/var/lib/fossilsafe/catalog-backups",
    "api_key": secrets.token_urlsafe(32),
    "backend_port": 5000,
    "backend_bind": "127.0.0.1",
    "ui_port": 443,
    "headless": False,
    "allowed_origins": [],
    "setup_mode": "relaxed",
}
with open(os.environ["CFG"], "w") as fh:
    json.dump(data, fh, indent=2, sort_keys=True)
PY
  chmod 0640 "${CFG}"
  echo "fossilsafe-firstboot: API key created. Show it with:"
  echo "  python3 -c 'import json;print(json.load(open(\"/etc/fossilsafe/config.json\"))[\"api_key\"])'"
fi

# Add origins from FOSSILSAFE_ALLOWED_ORIGINS (comma-separated) without removing others.
if [[ -n "${ORIGINS}" ]]; then
  CFG="${CFG}" ORIGINS="${ORIGINS}" python3 - <<'PY'
import json, os
path = os.environ["CFG"]
with open(path) as fh:
    data = json.load(fh)
current = data.get("allowed_origins") or []
for origin in (o.strip() for o in os.environ["ORIGINS"].split(",")):
    if origin and origin not in current:
        current.append(origin)
data["allowed_origins"] = current
with open(path, "w") as fh:
    json.dump(data, fh, indent=2, sort_keys=True)
PY
fi

if [[ ! -s "${ETC}/certs/server.crt" || ! -s "${ETC}/certs/server.key" ]]; then
  echo "fossilsafe-firstboot: generating self-signed certificate for ${DOMAIN}"
  FOSSILSAFE_CERT_DIR="${ETC}/certs" bash /usr/share/fossilsafe/generate-cert.sh "${DOMAIN}"
fi

echo "fossilsafe-firstboot: ready"
