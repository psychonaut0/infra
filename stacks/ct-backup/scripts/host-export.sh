#!/bin/bash
# Runs on each Proxmox host (proxmoxmain, proxmoxnode) via a local systemd
# timer. Populates /var/backup-export/ with small host-level state for
# ct-backup to rsync into its own staging dir.
set -euo pipefail

EXPORT=/var/backup-export
rm -rf "$EXPORT"
install -d -m 755 "$EXPORT"

# Host-level config files
cp -a /etc/fstab               "$EXPORT/fstab"
cp -a /etc/hosts               "$EXPORT/hosts"
cp -a /etc/network/interfaces  "$EXPORT/interfaces"  2>/dev/null || true
install -d -m 700 "$EXPORT/root-ssh"
cp -a /root/.ssh/.             "$EXPORT/root-ssh/"   2>/dev/null || true

# Custom systemd units (non-package-managed top-level files only)
install -d "$EXPORT/systemd-system"
find /etc/systemd/system -maxdepth 1 -type f \( -name "*.service" -o -name "*.timer" \) \
  -exec cp -a {} "$EXPORT/systemd-system/" \;

# NUT (UPS) config — holds the upsd passwords, which exist nowhere else.
# Present on both nodes; the repo copy under hosts/ is sanitised.
if [ -d /etc/nut ]; then
  install -d -m 750 "$EXPORT/nut"
  cp -a /etc/nut/. "$EXPORT/nut/"
fi

# Root crontab
crontab -l > "$EXPORT/root-crontab" 2>/dev/null || : > "$EXPORT/root-crontab"

# Node-scoped PVE config (each node's local overrides under /etc/pve/local/)
install -d "$EXPORT/pve-local"
cp -a /etc/pve/local/. "$EXPORT/pve-local/" 2>/dev/null || true

# --- Animus (ct-animus, VMID 117 on proxmoxmain only) ---
# Plain logical dumps for the nightly fleet snapshot. ct-animus runs no SSH
# server for the backup key, so the host takes them itself with `pct exec`.
# This is NOT the coherent capture in stacks/ct-animus/backup/: writers keep
# running and the two databases are dumped one after the other.
# Kept last, so a failure here fails the unit without losing the host export.
ANIMUS_CT=117
if command -v pct >/dev/null 2>&1 \
   && pct status "$ANIMUS_CT" 2>/dev/null | grep -q 'status: running'; then
  ANIMUS="$EXPORT/ct-animus"
  install -d -m 700 "$ANIMUS"
  animus_ok=1
  animus_export() {  # animus_export <file> <command...>
    local out="$ANIMUS/$1"
    shift
    if ! "$@" > "$out"; then
      rm -f "$out"
      animus_ok=0
    fi
  }
  animus_export animus.dump \
    pct exec "$ANIMUS_CT" -- docker exec ct-animus-app-postgres-1 \
    pg_dump -U animus_admin -Fc animus
  animus_export authentik.dump \
    pct exec "$ANIMUS_CT" -- docker exec ct-animus-auth-postgres-1 \
    pg_dump -U postgres -Fc authentik
  # Private settings that exist nowhere else: the stack .env and secrets, and
  # the recovery control directory the database's recovery generation matches.
  animus_export private-config.tar.gz \
    pct exec "$ANIMUS_CT" -- tar -C / -czf - \
    opt/stacks/ct-animus/.env opt/stacks/ct-animus/secrets etc/animus-control
  # The guest's own files that no repository holds. An archive of their own: if
  # one is missing the run fails, but the settings above are safe.
  animus_export machine-config.tar.gz \
    pct exec "$ANIMUS_CT" -- tar -C / -czf - \
    usr/local/libexec/animus-recovery-check etc/animus-ingress-guard/config.json \
    etc/systemd/system/alkion-lan-drift.service etc/systemd/system/alkion-lan-drift.timer
  if [ "$animus_ok" != 1 ]; then
    echo "Animus export FAILED at $(date -Iseconds)" >&2
    exit 1
  fi
elif command -v pct >/dev/null 2>&1 && pct config "$ANIMUS_CT" >/dev/null 2>&1; then
  echo "Animus export skipped: CT $ANIMUS_CT is not running"
fi

echo "Export complete at $(date -Iseconds)"
