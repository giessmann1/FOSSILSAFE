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

## Per-source change check and "Back up now"

The **Sources** page (main menu) shows a **Backup** column for each local source:

- **Mode**: default backup mode of the source (Incremental for growing data
  like Movies, Full for things like database dumps). Used by the check, by
  "Back up now" and as the default in the backup wizard.
- **Check for changes**: runs a plan in the background (survives closed
  browsers; result stored in `/data/lib/plans/<source>.json`): files and bytes
  to write and the tapes needed, continuing on the source's last tape if it
  still has room, then the next free names (FS0002L5, ...).
- **Back up now**: runs the preflight and starts the job with exactly those
  tapes. Insert and load each tape when the job asks for it.
- **Auto-check** (Off / Daily / Weekly / Every 2 weeks / Monthly): repeats the
  check in the background. The result shows how much of a *new* tape the
  changed data would fill (beyond the free space on the tape it continues on)
  and switches to "Ready: enough for N new tape(s)" at 100 %. When a source
  becomes ready, a `tape_ready` notification is sent to the configured
  notification channels (once per crossing).

New tapes must be LTFS-formatted before their first write, either in the Tapes
page or automatically with `FOSSILSAFE_AUTO_FORMAT_NEW_TAPES=1`.

- **Across all sources** (top of the Sources page): **Check all sources**
  starts a check for every local source; the card adds up data to write and
  new tapes needed (one source per tape, so tapes add up), shows unused
  registered tapes, **blank tapes in stock** (a number you enter: tapes on the
  shelf that are not registered yet; it goes down by one whenever a new tape
  is registered) and how many tapes to order (needed - unused - in stock). Unused registered
  tapes are allocated before new names.

API: `GET/POST /api/sources/<id>/plan`, `PUT /api/sources/<id>/settings`,
`GET /api/sources/plan-summary`, `POST /api/sources/plan-all`
(`backup_mode`, `plan_interval_days`). Disable the scheduler with
`FOSSILSAFE_DISABLE_PLAN_SCHEDULER=1`.

## A tape is lost or damaged

Open the tape (Tapes page) and use **Delete from library**, confirming with the
tape name. Its catalog entries are removed, so every file that was only on that
tape shows up again in the next "Check for changes" of its source and is
written to a new tape by the next backup. Files that also exist on another tape
are not affected. The deleted name stays reserved and is never suggested for a
new tape. API: `DELETE /api/tapes/<barcode>?confirm=<barcode>` (refused while an
unfinished job uses the tape).

**Forget completely** (checkbox in the same place, `&forget=1`): also drops the
name reservation and the cartridge serial, so the cartridge appears as a new,
unassigned tape when inserted again and the name can be suggested for another
tape. Queued or waiting jobs that list the tape lose it; running jobs block
it. Names of tapes deleted earlier can be released under Settings -> Tape
Naming -> Reserved names (`DELETE /api/tape-naming/reserved/<barcode>`).

## Files larger than one tape

Files larger than one tape (LTO-5: more than ~1.27 TB per part by default, set
`FOSSILSAFE_MAX_PART_BYTES` to change it) are written as numbered parts, each a
normal LTFS file: `name.part001of002`, `name.part002of002`. Parts are streamed
straight from the source (local/NFS sources, no software encryption) and get
their own checksum; the whole-file checksum is kept in the catalog.

- Restoring any part restores all parts and joins them back into the original
  file, verified against the whole-file checksum.
- Without FossilSafe: copy all parts into one folder and run
  `cat name.part*of002 > name`.
- The file counts as backed up only when every part was written; deleting a
  tape that holds one of its parts queues the whole file again.

## Tape naming

Settings -> Tape Naming sets the scheme for names suggested for new tapes:
prefix, number of digits, start number, suffix and the tape generation of new
tapes (used for capacity and part sizes). Preview shows the next free names.
Existing tapes keep their names; names of registered tapes, tapes in unfinished
jobs and deleted tapes are never suggested again. API: `GET/PUT /api/tape-naming`.

## New tapes: no manual registration

The Tapes and Sources pages show what is in the drive. A cartridge FossilSafe
has never seen (unknown MAM serial) appears as **Unassigned tape in the drive**
with **Register as <next name>** and **Register & format**. Known cartridges are
recognised by their serial.

"Back up now" needs no preparation either: when the job waits for a new tape
and finds an unassigned cartridge in the drive, it registers it under the
planned name and continues (and formats it first with
`FOSSILSAFE_AUTO_FORMAT_NEW_TAPES=1`). Tapes that already hold data are never
substituted. API: `GET /api/drive-only/inserted`, `POST /api/drive-only/register-new`.
