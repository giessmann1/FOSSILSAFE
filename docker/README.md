# Running FossilSafe in Docker (e.g. TrueNAS SCALE)

The image runs systemd as PID 1, with FossilSafe's own installer applied at
build time (LTFS built from source, nginx, sudoers, systemd unit). Per-instance
secrets (API key, TLS certificate, credential key, database) are created on
first start on the `/data` volume and are never baked into the image.

## Build

```bash
sudo docker build -t fossilsafe:fork \
  https://github.com/giessmann1/FOSSILSAFE.git#hp-drive-docker
```

The build needs internet access (Debian packages, npm packages, LTFS source)
and takes roughly 15-30 minutes on a small CPU.

## Run

Use `docker/compose.truenas.yaml` with TrueNAS "Install via YAML", or
`docker compose -f docker/compose.truenas.yaml up -d` elsewhere. Adjust the
paths, `FOSSILSAFE_ALLOWED_ORIGINS` and `FOSSILSAFE_DOMAIN` to your setup.

| Container path | Purpose |
|---|---|
| `/source` | Data to back up. Mount read-only. |
| `/data` | `etc/` (config.json, certs) and `lib/` (catalog DB, keys, state). Persistent. |
| `/staging` | Restore destination. |

Show the API key:

```bash
C=$(sudo docker ps -q --filter name=fossilsafe)
sudo docker exec $C python3 -c 'import json;print(json.load(open("/etc/fossilsafe/config.json"))["api_key"])'
```

## Container-specific behaviour

- The service runs as **root inside the container** so it can read sources that
  are root-only on the host. Keep `/source` read-only.
- `privileged: true` is required for systemd, FUSE (LTFS) and SCSI generic
  access to the tape drive.
- Existing `/data` content (for example from a manual install) is reused as is.

## Tape drive resets

A privileged container receives the host's device nodes when it is created.
If the tape drive is reset or re-enumerated on the host (its SCSI address
changes, e.g. `[6:0:0:0]` -> `[6:0:1:0]`), `/dev/nst0` and `/dev/sgN` disappear
inside the container. Stop and start the app to pick them up again.

## Multi-tape backups in drive-only mode

Select all tapes for a job in write order. When a tape is full, the job unloads
it, switches to status `queued_waiting_media` and waits (no timeout by default;
set `FOSSILSAFE_TAPE_WAIT_TIMEOUT` in seconds to limit it) until the next tape is
inserted and registered:

```bash
curl -s -X POST -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"barcode":"FS0002L5"}' http://127.0.0.1:5000/api/drive-only/insert-tape
```

## Planning a backup (how many tapes?)

```bash
C=$(sudo docker ps -q --filter name=fossilsafe)
sudo docker exec $C fossilsafe-plan /source                     # fast: size + mtime
sudo docker exec $C fossilsafe-plan /source --start-tape FS0001L5   # append to a tape
sudo docker exec $C fossilsafe-plan /source --exact             # SHA-256, fills the cache
```

The path must match the FossilSafe source path exactly (it identifies the
backup set). Output lists the data to write, the number of tapes and the next
free tape names (`FS0002L5`, ...). `--exact` hashes files like a real job and
stores the checksums in the cache, so the following backup scan is fast.
