# FossilSafe container image (systemd-based appliance in a container)
#
# Build directly from a Git branch, for example on TrueNAS:
#   sudo docker build -t fossilsafe:fork \
#     https://github.com/giessmann1/FOSSILSAFE.git#hp-drive-docker
#
# Run it with docker/compose.truenas.yaml (see docker/README.md).

# ---------------------------------------------------------------------------
# Stage 1: build the web UI (React/Vite) so the runtime image needs no Node.js
# ---------------------------------------------------------------------------
FROM node:20-bookworm-slim AS ui
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------------------
# Stage 2: Debian 12 + systemd + FossilSafe installed by its own installer
# ---------------------------------------------------------------------------
FROM debian:12
ENV container=docker \
    DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
      systemd systemd-sysv dbus sudo curl ca-certificates procps less \
      python3 python3-venv python3-pip git rsync openssl \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY . /usr/src/fossilsafe
COPY --from=ui /src/frontend/dist /usr/src/fossilsafe/frontend/dist

# Run the project installer without starting services (no systemd PID 1 at build
# time). It installs packages, builds LTFS from source, creates the venv, the
# service user, sudoers rules, the systemd unit and the nginx site.
RUN cd /usr/src/fossilsafe \
 && FOSSILSAFE_SKIP_SYSTEM_SERVICES=1 ./install.sh --fresh --yes \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

# Remove per-instance secrets and state created at build time. They are created
# on first start on the persistent /data volume instead (see docker/firstboot.sh).
RUN set -eux; \
    mkdir -p /usr/share/fossilsafe/etc-defaults; \
    if [ -d /etc/fossilsafe ]; then \
      cp -a /etc/fossilsafe/. /usr/share/fossilsafe/etc-defaults/; \
      rm -rf /usr/share/fossilsafe/etc-defaults/config.json* \
             /usr/share/fossilsafe/etc-defaults/certs; \
      rm -rf /etc/fossilsafe; \
    fi; \
    rm -rf /var/lib/fossilsafe; \
    ln -s /data/etc /etc/fossilsafe; \
    ln -s /data/lib /var/lib/fossilsafe; \
    cp /usr/src/fossilsafe/scripts/setup/generate-cert.sh /usr/share/fossilsafe/generate-cert.sh

COPY docker/firstboot.sh /usr/local/sbin/fossilsafe-firstboot
COPY docker/fossilsafe-firstboot.service /etc/systemd/system/fossilsafe-firstboot.service
COPY docker/fossilsafe-container.conf /etc/systemd/system/fossilsafe.service.d/10-container.conf
COPY docker/nginx-container.conf /etc/systemd/system/nginx.service.d/10-container.conf

# Command-line planning tool: fossilsafe-plan /source/<path>
RUN printf '#!/bin/sh\ncd /opt/fossilsafe && exec /opt/fossilsafe/venv/bin/python -m backend.tools.plan "$@"\n' \
      > /usr/local/bin/fossilsafe-plan && chmod 0755 /usr/local/bin/fossilsafe-plan

RUN chmod 0755 /usr/local/sbin/fossilsafe-firstboot \
 && systemctl enable fossilsafe-firstboot.service fossilsafe.service nginx.service \
 && systemctl mask getty.target systemd-udevd.service systemd-udevd-kernel.socket \
      systemd-udevd-control.socket systemd-remount-fs.service sys-kernel-config.mount

VOLUME ["/data", "/staging"]
EXPOSE 443
STOPSIGNAL SIGRTMIN+3
CMD ["/lib/systemd/systemd"]
