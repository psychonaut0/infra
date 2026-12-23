# Infrastructure

## Upstream / External Access

- **ISP:** <ISP> FWA (wireless). Static public IPv4 **`<PUBLIC_IP>`** ("IP Pubblico Statico" — explicitly requested, confirmed **not CGNAT** via external reachability test 2026-04-21).
- **Topology:** <ISP_ROUTER> (`192.168.0.1`, WAN = public IP) → UniFi Gateway (WAN `192.168.0.2`, LAN gateway `192.168.1.1`) → LAN `192.168.1.0/24`.
- **Inbound architecture:** ISP router is in **DMZ Host → `192.168.0.2`** (UniFi WAN). All inbound port-forward rules live on **UniFi only** — never touch the ISP router. ISP-router firewall is off (no extra filtering beyond default NAT). If inbound breaks: check (a) UniFi PF rule enabled, (b) ISP-router DMZ still pointed at 192.168.0.2 (ISP-router has been known to drop DMZ across firmware updates), (c) UniFi firewall not overriding the PF.
- **Personal domain:** `<PERSONAL_DOMAIN>` (Cloudflare Registrar + Cloudflare DNS). Records pointing at home public IP must be **DNS-only (grey cloud)** — CF free-tier proxy only supports HTTP(S), not arbitrary TCP/UDP.
- **Public endpoints currently exposed via UniFi port-forward:**
  - `mc.<PERSONAL_DOMAIN>:25565/tcp` → `192.168.3.14:25565` (mc-vanilla on ct-games)
- **Public endpoints currently exposed via Cloudflare Tunnel (ct-tunnel):**
  - `portfolio.<PERSONAL_DOMAIN>` (HTTPS) → `192.168.3.16:3000` (portfolio on ct-portfolio)
  - `drive.<PERSONAL_DOMAIN>` (HTTPS) → `192.168.3.11:3923` (copyparty psy on ct-files)
  - `family.<PERSONAL_DOMAIN>` (HTTPS) → `192.168.3.11:3924` (copyparty family on ct-files)
  - `chat.<PERSONAL_DOMAIN>` (HTTPS) → `192.168.3.18:8080` (Open WebUI on ct-chat) — **the only tunnel hostname gated by Cloudflare Access**; unauthenticated requests get a 302 to the Access login page, which Gatus asserts on
  - `home.<PERSONAL_DOMAIN>` (HTTPS) → `192.168.3.10:8123` (Home Assistant on ct-ha, added 2026-11-17 so the family needs no Tailscale) — deliberately **no Cloudflare Access**, which would break the companion app's background calls. HA's own login is the gate: lockout after 5 failed logins (`login_attempts_threshold`), no MFA on any account for now (owner decision 2026-11-17 — passwords only, both admins included), and a zone WAF custom rule `home: Italy only` blocking non-IT clients (by Cloudflare's geo-IP)
- **Public endpoints of ct-animus (a domain and a Cloudflare Tunnel of its own, `<ANIMUS_DOMAIN>`):**
  - `hub.<ANIMUS_DOMAIN>` (HTTPS) → the gate on ct-animus → the Animus API: phone sync, the addresses for scripts and apps, the account pages
  - `auth.<ANIMUS_DOMAIN>` (HTTPS) → the gate on ct-animus → Authentik, only what a browser and the phone need to sign in; admin pages and admin API are closed

  `stacks/ct-animus/gate/Caddyfile` names every open address; there is no port-forward and no Cloudflare Access. The zone's rules let in only HTTPS from Italy. The tunnel is locally managed on ct-animus, so `infra tunnel` doesn't show it. The home monitor watches both names, five places that must stay closed and new security notices ([what to do](stacks/ct-animus/ops/README.md#alarms)).
  **Rule for notices** of Authentik, Caddy and cloudflared: one that can be used without a login is fixed within 2 days, or the door is closed until it is; others within 2 weeks.
- **Cloudflare API access:** besides the read-only `infra tunnel` token, an edit token (`infra-claude`: read-all plus Edit on Cloudflare Tunnel, Access apps/policies, DNS and Zone WAF) lives outside the repo — see `CLAUDE.local.md`. Tunnel routes, DNS records and WAF rules can therefore be changed by API; still run `infra tunnel export` afterwards.
- **Tunnel ingress is remotely managed but mirrored.** ct-tunnel runs `cloudflared tunnel run` with a `TUNNEL_TOKEN`, so hostname→origin rules live in the Cloudflare Zero Trust dashboard and a change there produces **no repo diff**. `stacks/ct-tunnel/ingress.yml` mirrors that state via `infra tunnel export`; `infra tunnel diff` audits drift (exit 2 = drifted, 1 = check failed). **Run export after any dashboard change** or the mirror goes stale silently. Converting to a locally-managed tunnel is not possible in place — `config_src` is fixed at creation — and was rejected; see `stacks/ct-tunnel/README.md`.

## Power (UPS)

- **UPS:** Atlantis A03-HP2003 (1500VA/900W, line-interactive, **pure sine** on battery, 2× 12V 9Ah, 3 IEC + 2 Schuko), installed 2026-10-14. Before it there was no UPS at all: the 2026-09-23 building outage hard-killed both nodes mid-write. Pure sine is not optional here — proxmoxmain's active-PFC PSU can drop out on a stepped/"simulated" sine, which ruled out CyberPower VP-series and similar. Transfers to battery below 140V / above 300V. Measured load 2026-10-14: **~14% (~126W) with both nodes up, ~6% (~54W) with proxmoxmain off**; reported runtime ~31 min and ~58 min respectively.
- **Everything at the site is on it:** both nodes, the switch, UniFi gateway, <ISP_ROUTER>, the FWA antenna's PoE and the access point (via a plain power strip). The network gear is load-bearing, not a nicety — proxmoxmain receives its shutdown order over the LAN. All outlets are on one inverter circuit; **the UPS has no switchable outlet groups**, so per-device power control needs an external smart plug.
- **It is a CyberPower inside:** USB ID `0764:0601` (lsusb names it `PR1500LCDRT2U`), driven by NUT `usbhid-ups` with the CyberPower HID subdriver. Two CPS quirks are handled in `ups.conf`: `pollonly` (CPS firmware drops off USB under interrupt polling, the "data stale" problem), and **`offdelay = 60` / `ondelay = 120`** — CPS firmware divides both by 60 and rounds down (`usbhid-ups(8)`), so the 20s/30s defaults would cut the outlets the instant killpower is sent, before proxmoxnode had finished halting. `output.voltage` reads a bogus ~11V; ignore it.
- **NUT topology:** proxmoxnode is the `netserver` (USB cable, `upsd` on `127.0.0.1` + `192.168.3.3:3493`, upsmon `primary`); proxmoxmain is a `netclient` (upsmon `secondary`). Config is mirrored in `hosts/<node>/etc/nut/` with passwords and MAC as placeholders — runbook in `hosts/README.md`.
- **Outage sequence:** on battery for 3 min → proxmoxmain's own `upssched` timer runs `upsmon -c fsd` (on a secondary this shuts down only that host; it cannot set FSD on the server). proxmoxnode and the network ride on until LOWBATT (`battery.runtime.low` 300s), then proxmoxnode sets FSD, halts, and its systemd-shutdown hook sends killpower; the UPS cuts all outlets 60s later and restores them when mains returns, and BIOS *Restore on AC Power Loss* brings both nodes back. If mains returns while proxmoxmain is down but before LOWBATT, proxmoxnode's `upssched` sends Wake-on-LAN to proxmoxmain (`eno1`, e1000e, `Wake-on: g` persists) after 2 min of stable mains, once a minute for 10 min. `POWEROFF_WAIT=15m` in proxmoxnode's `nut.conf` reboots it if mains returned mid-halt and the UPS ignored killpower.
- **Tested 2026-10-14.** Short unplugs (3× ~45s): timer starts and cancels, both PSUs ride through the transfer. Full 8.5-min outage: the 3-min shutdown fired on time, **but proxmoxmain then hung at the very end of poweroff** (see *proxmoxmain → Known issue*) and **WoL did not wake it** — magic packets verified correct on the wire, the NIC simply did not answer. So **today a >3-min outage leaves proxmoxmain off until someone power-cycles it by hand.** Keeping proxmoxmain up until LOWBATT instead (so the UPS killpower cycle would recover it) was considered and declined on 2026-10-14 — it roughly halves the network's battery runtime; the 3-min shutdown stays until the plug exists. Planned fix: a Shelly Gen2/Gen3 plug (local RPC API, auth on, cloud off) between the UPS and proxmoxmain, driven by proxmoxnode's NUT scripts — cut power if it still draws after shutdown, power-cycle it on mains return. **It must never be added to Home Assistant**: family members use HA, and a switch that kills the hypervisor does not belong there. BIOS settings (ErP off, WoL on, Restore on AC Power Loss = Power On) on both nodes are **not yet confirmed**.
- **upssched is silent:** it logs nothing when a timer starts or is cancelled, and deletes its pipe when the daemon exits. No log line and no `/run/nut/upssched.pipe` does not mean it failed — check `ps -C upssched` during an event. upsmon's own events log under the `nut-monitor` identifier, not `upsmon`.
- **Backed up:** `host-export.sh` copies `/etc/nut` into `/var/backup-export/nut/` on both nodes, so the real passwords are in the nightly restic snapshot.

## Network & Devices

### blvckmain (Main PC)
- **Hostname:** blvckmain (resolves to 192.168.1.110)
- **User:** psy
- **SSH:** Port 22, key-based auth (no password)
- **Role:** Primary workstation; operator host for fleet operations.

### blvckflow (ROG Flow Z13)
- **Hostname:** BLVCKFlow (MagicDNS `blvckflow` on the tailnet; no Pi-hole record — workstations are not in DNS)
- **User:** psy
- **SSH:** Port 22, key-based auth (no password)
- **Hardware:** ASUS ROG Flow Z13 (2025, GZ302), Ryzen AI Max "Strix Halo", 64GB LPDDR5X (soldered), 1TB NVMe
- **Role:** Portable primary workstation. Merges the BLVCKMain and BLVCKSmall roles.
- **OS:** Dual boot — Windows 11 (199GB NTFS, retained for Vanguard-gated games) + **plain Arch** (689GB root, ext4; 64GB swap for hibernation). Not the CachyOS distro: the whole fleet is stock Arch with the `[cachyos]` repo layered *below* `[core]`, which supplies `linux-cachyos` (and `asusctl`, which this host does **not** install — see *Desktop*). Stock `linux` stays installed as the fallback entry.
- **Boot:** systemd-boot on a **single shared 1GB ESP** (`nvme0n1p1`, label `ESP`) mounted at `/boot`, which also holds the Windows bootloader at `/boot/EFI/Microsoft`. There is **no XBOOTLDR and no separate `/efi`** — an earlier design called for one and it was dropped. `bootctl install` must be run under `arch-chroot -S` or it writes no NVRAM entry (plain `arch-chroot` uses a PID namespace). **Secure Boot is ENABLED** with custom keys via `sbctl` (Microsoft keys retained; omit `--firmware-builtin` on this board) — Vanguard requires it, and Secure Boot is firmware-global so it cannot be off for Linux only. `systemd-boot-manager` is deliberately **removed**; `systemd-boot-update.service` is enabled in its place, and loader entries are hand-written.
- **Desktop:** Hyprland under SDDM (astronaut `blvck` theme). Power-profiles-daemon is masked *and uninstalled* (it drives `platform_profile` and would race). **All hardware control is `z13ctl`** (`z13ctl-bin`, currently 1.3.1) running as a user unit — lighting, performance profiles, fan curves, TDP, undervolt and battery limit. **`asusctl`/`asusd` are NOT installed here** (asusctl 6.4.0 exists in `[cachyos]` but is unused): it was dropped because asusd 6.3.11 exposes no `xyz.ljones.Slash` interface for the GZ302EA and so cannot reach the rear lightbar, while z13ctl covers everything asusd did plus TDP and undervolt. **Do not reach for `asusctl` commands on this host — they do not exist.** TDP: `z13ctl tdp --get` reads, `z13ctl tdp --set <W>` writes uniformly, `--pl2`/`--pl3` shape individual limits as overrides *of* `--set` (not standalone flags), `--dry-run` previews, `--reset` restores stock, `z13ctl status` shows temp/fans/profile/TDP. PL1 is capped at 75W without `--force`. There is **no iGPU memory allocation knob** — that stays a UEFI/Armoury Crate setting, and per the local-LLM work it does not need raising (see below).
- **Networking:** Tailscale with `--accept-routes` (matching BLVCKSmall: MagicDNS on, no exit node, advertises nothing). The tailnet advertises `192.168.1.0/24`, the subnet this host sits on, so accepting it black-holes the local LAN. The `system` dotfiles package ships `NetworkManager/dispatcher.d/99-tailscale-subnet-fix`, which adds `ip rule ... priority 100` while on that subnet and removes it when roaming. **Stow `system` before enabling Tailscale**, or the LAN dies on the spot.
- **Local LLM inference:** `llama-server` serves `Qwen3.8-27B` (abliterated, Q6_K, 20.89 GiB) on **`127.0.0.1:8088`** — loopback only, no API key, no LAN or public exposure by design. Started **on demand** (`systemctl --user start llama-server`), never enabled at boot, because it pins ~21 GiB. Backend is **Vulkan/RADV**, not ROCm; measured **189.7 tok/s prefill, 9.4 tok/s decode** at a uniform 60W TDP (conservative — stock `performance` is 70W) (~82% of the 256 GB/s memory-bandwidth ceiling — decode is bandwidth-bound, so bigger quants are directly slower). Arch splits ggml backends: **`ggml-cpu` is required even at `-ngl 99`** or load fails with the misleading `make_cpu_buft_list: no CPU backend found`. **The iGPU carve-out (4 GiB) needs no change** — RADV sizes its device-local heap from GTT (29 GiB), so the model spans VRAM+GTT fine. **This model reasons heavily and will emit nothing at all on template defaults** — pass `chat_template_kwargs: {"enable_thinking": false}` per request for routine work; `reasoning_effort` accepts only `low`/`medium` (`high`/`minimal` return HTTP 500). Its MTP speculative-decode head is present in the file but **ignored** by llama.cpp. Model at `~/.local/share/models/qwen3.8-27b-uncensored/`; unit in `~/dotfiles/system/hosts/BLVCKFlow/etc/systemd/user/`. Use `HF_HUB_DISABLE_XET=1` for large Hugging Face pulls — the Xet backend stalls silently. Client is **`opencode`** (config `~/.config/opencode/opencode.jsonc`, model `llama.cpp/qwen3.8-27b`) — the model key must equal the server `--alias`, and per-model `options` is spread into the request body, which is how `enable_thinking` gets through. Note the **first message of a session costs ~48s** of prefill (opencode ships a ~7.5K-token system prompt); llama-server's slot cache makes later turns cheap, so it is a session-start tax, not per-message. See `docs/superpowers/specs/2026-08-23-blvckflow-local-llm-design.md`.
- **Known hardware gaps:** no fingerprint reader on this model; no tablet-mode events on cover detach. Sustained inference load can trigger an EC power cut — the candidate mitigation is `z13ctl tdp --set 60` (**not** `asusctl armoury`, which does not exist here) and it remains **untested**: a ~2-minute `llama-bench` run at a uniform 60W held fine (APU 51°C, fans 4300 RPM — note `tdp --set` silently creates/activates a `custom` profile, so pass `--profile <name>` or restore with `z13ctl profile --set performance`), but the deliberate 10-minute sustained hold was deferred, so the EC cut is neither reproduced nor retired. **Camera: not the ISP4 problem the spec describes.** It enumerates as a plain USB UVC device (`ASUS 5M webcam`, `636e:0bda`, `/dev/video0-3`) advertising MJPG up to 2592x1944, so the driver is fine — but capture returns no frames, which points at a privacy shutter or firmware gate rather than a missing driver. Touch gestures do not work: hyprgrass was removed and Hyprland 0.56's native `gesture` keyword is accepted but does not respond to touchscreen input — **deferred, unresolved**. See `docs/superpowers/specs/2026-08-09-blvckflow-z13-setup-design.md`.

### proxmoxmain
- **IP:** 192.168.3.2
- **User:** root
- **OS:** Proxmox VE
- **SSH:** Port 22, key-based auth (no password)
- **CPU:** Intel i5-10400 @ 2.90GHz (6C/12T)
- **RAM:** 64GB (upgraded from 32GB on 2026-09-01)
- **GPU:** NVIDIA GTX 1650 SUPER, passed into ct-nvr, ct-media and ct-photos. The Intel UHD 630 iGPU is **disabled in BIOS** (since 2026-09-26) — nothing on this host has `/dev/dri/renderD128` any more. **Driver is NVIDIA's `.run` 595.91.07, not Debian's `nvidia-driver`:** Debian trixie ships 550, and the PVE repo's default kernel is moving to 7.0, which 550 is unlikely to build against. The host has the kernel module via DKMS (`--dkms`, so a new PVE kernel rebuilds it — install that kernel's `proxmox-headers-*` alongside it, or DKMS silently has nothing to build against). **Do not install `proxmox-default-headers` casually** — it drags in the whole next kernel series. Each of the three CTs has the *same* `.run` installed with `--no-kernel-module`; **host and CT driver versions must match exactly** or `nvidia-smi` fails inside the CT with a version-mismatch error, so upgrade all four together. Device nodes are created before guests start by `nvidia-devices.service` (also enables persistence mode); nouveau is blacklisted in `/etc/modprobe.d/blacklist-nouveau.conf`. CTs get the devices via PVE `dev0..dev3:` entries (`/dev/nvidia0`, `nvidiactl`, `nvidia-uvm`, `nvidia-uvm-tools`), not `lxc.cgroup2.devices.allow` — `nvidia-uvm`'s major number is allocated dynamically (506 today), and `devN` resolves it at CT start. Inside each CT, `nvidia-container-toolkit` runs with `no-cgroups = true` (LXC cannot manage device cgroups; PVE already does). Containers request the GPU with a compose `deploy.resources.reservations.devices` block (which makes the hook mount the driver libraries) **plus an explicit `devices:` list of the four nodes** — with `no-cgroups` the hook no longer whitelists them, so a non-privileged container otherwise fails with `CUDA_ERROR_NO_DEVICE` / `Failed to initialize NVML: Unknown Error`. Set `NVIDIA_DRIVER_CAPABILITIES: compute,video,utility` — `video` is what exposes NVDEC/NVENC, and **`all` breaks container start** because it includes `display`, which demands a `/dev/nvidia-modeset` this headless host does not have.
- **Role:** Primary Proxmox hypervisor node. Clustered with proxmoxnode. Authorized keys are shared across the cluster. Hosts all bulk storage — mergerfs pool `/mnt/cloud` (exposed as the `cloud` PVE dir pool) and `nvr-data` LVM thin — bind-mounted into local CTs.
- **CTs:** ct-tunnel (VMID 103), ct-nvr (VMID 104), ct-media (VMID 105), ct-photos (VMID 106), ct-files (VMID 107), ct-backup (VMID 109), ct-tools (VMID 110), ct-games (VMID 112), ct-portfolio (VMID 113), ct-workout (VMID 114), ct-chat (VMID 115), ct-animus (VMID 117)
- **Storage:** See `docs/hardware.md` for full disk and storage layout.
- **Board:** MSI H410I PRO WIFI (MS-7C86), BIOS 2.20 (2021-11-08). NIC `eno1` (e1000e) is the only `vmbr0` port.
- **Power:** NUT `secondary` of the UPS on proxmoxnode — shuts itself down after 3 min on battery. See *Power (UPS)*.
- **Known issue — hangs at the very end of poweroff.** Often (not always) the box never actually powers off: the blue power LED stays on indefinitely and only a 5-second press of the power button ends it. The journal always stops at the same point — `systemd-shutdown: Sending SIGTERM to remaining processes...` / `Journal stopped` — after every unit has stopped cleanly and the disks are unmounted, so the hang is in the final kernel stage (driver shutdown callbacks or the ACPI S5 transition), which never reaches disk. Forcing it off at that point is safe. Seen 2026-10-12 (hung ~1.5h) and reproduced 2026-10-14 by a NUT-triggered shutdown. **Root cause unknown**; prime suspect is the NVIDIA `.run` driver (persistence mode on) — whether it predates the 2026-09-26 GPU install is unconfirmed. Next diagnostic step: netconsole to a receiver on proxmoxnode, to capture the last kernel lines.

### proxmoxnode
- **IP:** 192.168.3.3
- **User:** root
- **OS:** Proxmox VE
- **SSH:** Port 22, key-based auth (no password)
- **CPU:** Intel N100 (4C/4T)
- **RAM:** 16GB
- **Role:** Secondary Proxmox cluster node. Shares authorized_keys with proxmoxmain via pmxcfs.
- **CTs:** ct-dns (VMID 102), ct-mgmt (VMID 108), ct-ha (VMID 111)
- **Storage:** See `docs/hardware.md` for full disk and storage layout.
- **Power:** NUT `netserver` — the UPS USB cable is on this host (chosen over proxmoxmain because proxmoxmain is the one that freezes, and this node is meant to outlive it). Packages `nut-server`, `nut-client`, `wakeonlan`. See *Power (UPS)*. The udev rule for the UPS only applies to devices plugged in *after* `nut-server` is installed — on a fresh install with the cable already in, run `udevadm trigger --subsystem-match=usb --action=add` or the driver fails with `insufficient permissions on everything`.


### ct-dns (LXC — VMID 102 on proxmoxnode)
- **IP:** 192.168.3.5
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 1 vCPU, 512MB RAM, 256MB swap, 4GB disk
- **Role:** DNS server. Runs Pi-hole via Docker Compose.
- **Stack:** `/opt/stacks/ct-dns/docker-compose.yml` (local copy: `stacks/ct-dns/`)
- **Config notes:** AppArmor set to unconfined + proc/sys rw mounts for Docker compatibility. DNS listening mode set to ALL to accept queries from all subnets. Pi-hole 2026.10.0 (FTL v6.8) since 2026-10-29; gravity schema went 20→21, so rolling back needs the volume tarball in `/root/pre-upgrade-2026-10-29/`, not just the old image. `infra dns` talks to Pi-hole only via `docker exec` and `/etc/dnsmasq.d/02-infra-dns.conf`, never the HTTP API, so Pi-hole API changes do not affect it.

### ct-tunnel (LXC — VMID 103 on proxmoxmain)
- **IP:** 192.168.3.6
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 1 vCPU, 256MB RAM, 128MB swap, 4GB disk (grown from 2GB on 2026-10-29: the Debian 13.1→13.7 upgrade ran out of space mid-dpkg and left openssh half-configured)
- **Role:** Cloudflare Tunnel endpoint. Runs cloudflared for selective public access to internal services, replacing the old nginx-proxy-manager + cloudflare-ddns + port forwarding setup.
- **Stack:** `/opt/stacks/ct-tunnel/docker-compose.yml` (local copy: `stacks/ct-tunnel/`)
- **Config notes:** AppArmor set to unconfined for Docker compatibility. Uses `network_mode: host` for cloudflared. Tunnel token stored in `/opt/stacks/ct-tunnel/.env`. **Remotely managed (2026-07-29):** ingress rules live in the Cloudflare dashboard, not on disk — there is no `config.yml` or `credentials.json` here. `stacks/ct-tunnel/ingress.yml` is a version-controlled *mirror* written by `infra tunnel export` (read-only against Cloudflare; needs a `Cloudflare Tunnel:Read` token per `CLAUDE.local.md`). Export sanitises the real domain to `<PERSONAL_DOMAIN>` and refuses to write if it survives. Runbook: `stacks/ct-tunnel/README.md`.

### ct-nvr (LXC — VMID 104 on proxmoxmain)
- **IP:** 192.168.3.7
- **User:** root
- **OS:** Debian 13 (Trixie), privileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 2 vCPU, 6144MB RAM, 2048MB swap, 24GB disk
- **Role:** NVR (Network Video Recorder). Runs Frigate with the GTX 1650 SUPER for hardware video decoding and recording transcodes (NVDEC/NVENC); object detection is OpenVINO on the **CPU** for now.
- **Stack:** `/opt/stacks/ct-nvr/docker-compose.yml` (local copy: `stacks/ct-nvr/`)
- **Ports:** 8971 (Frigate HTTPS UI), 8554 (RTSP), 8555 (WebRTC)
- **Config notes:** Privileged CT for device access. NVIDIA passthrough via PVE `dev0..dev3` (see proxmoxmain); image is pinned to `0.18.2` (was floating `stable` until 2026-10-29) — the plain image is enough for `preset-nvidia` decoding and the NVENC transcodes; only GPU object detection needs the tensorrt variant. Decode runs on the default ffmpeg 8.0; the go2rtc `exec:` transcodes deliberately call `/usr/lib/ffmpeg/7.0/bin/ffmpeg` with explicit `-hwaccel cuda`. **Frigate's config migrator rewrites the live config on major upgrades** (0.18 dropped `snapshots.clean_copy` and set `version: 0.18-0`) — mirror that into the repo copy. 0.18 adds DB migrations 033–035; downgrading needs the `frigate.db` backup in `/mnt/nvr-data/pre-0.18-upgrade/`. **Frigate reads `/mnt/nvr-data/config/config.yaml`, not `/opt/stacks/ct-nvr/config.yaml`** — `infra deploy` syncs the latter, which Frigate never loads, so config edits must be made to the live file (and mirrored to the repo). Retention is tiered — 3 days continuous, 30 days of person events (alerts/detections) — set 2026-09-26 in both copies. Remaining drift: live has a UI-added `camera_groups` and inline credentials where the repo uses `{FRIGATE_*}` substitution. GPU object detection would need the `onnx` detector plus an exported YOLO model — not done yet. NVR data on LVM thin volume (`nvr-data:vm-100-disk-0`) mounted on host via kpartx at `/mnt/nvr-data` and bind-mounted into CT. AppArmor unconfined + proc/sys rw mount for Docker compatibility. Systemd service `mnt-nvr-data.service` on proxmoxmain handles persistent mount across reboots. **RAM was raised 4096→6144MB (2026-07-06)**: the continuous 24/7 recording + 3 QSV transcode ffmpeg processes pushed Frigate past the old 4GB cgroup limit, causing recurring OOM kills (~every 2-3 days) that crashed Frigate and made recordings unloadable. Do not drop below 6GB while continuous recording is enabled. **Camera time (2026-11-15):** the three Hikvision DS-2CD2E43G2-U (`192.168.2.10`–`.12`, IoT VLAN) lose their clock on every PoE cycle (HA's privacy routine cuts their power), and came up at 1971 because sync was manual. They now take NTP from ct-nvr every 60 min, Italian TZ with DST. ct-nvr runs **native chrony in serve-only mode** (`-x`, plus a `ConditionCapability=` drop-in — the CT has no `CAP_SYS_TIME`, the host keeps the clock), answering only the three camera IPs; installed by `stacks/ct-nvr/camera-ntp.sh`. The cameras are **LAN-only**: UniFi policy "Block cameras to internet" (IoT → External, added by `scripts/unifi-block-camera-internet.sh`; verified with the camera NTP test — public server "connect server fail", ct-nvr ok), so do not point them back at a public NTP server. Frigate's RTSP account is view-only; camera settings need `admin` via ISAPI (credentials outside the repo).

### ct-media (LXC — VMID 105 on proxmoxmain)
- **IP:** 192.168.3.8
- **User:** root
- **OS:** Debian 13 (Trixie), privileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 4 vCPU, 8192MB RAM, 2048MB swap, 16GB disk
- **Role:** Media server. Runs Jellyfin (NVENC hardware transcoding on the GTX 1650 SUPER), Sonarr, Radarr, Deluge, Prowlarr, and FlareSolverr.
- **Stack:** `/opt/stacks/ct-media/docker-compose.yml` (local copy: `stacks/ct-media/`)
- **Ports:** 8096 (Jellyfin HTTP), 8920 (Jellyfin HTTPS), 8989 (Sonarr), 7878 (Radarr), 8112 (Deluge), 9696 (Prowlarr), 8191 (FlareSolverr)
- **Config notes:** Privileged CT for device access. NVIDIA passthrough via PVE `dev0..dev3` (see proxmoxmain). Jellyfin's hardware-acceleration choice (`nvenc`) and decode codec list live in `/mnt/mediaserver/jellyfin/config/encoding.xml`, not compose. **Jellyfin is pinned to 12.x (`12.4ubu2604-ls57`) since 2026-10-29**; the 10.11→12 DB migration is one-way, so rollback = old image + the config tarball in `/mnt/mediaserver/jellyfin-pre-12-upgrade/`. 12.0 disabled legacy authorization (`api_key=` / `X-Emby-Token` style) — clients must use the current auth header. Media data on mergerfs pool (`/mnt/cloud/volumes/mediaserver`) bind-mounted into CT at `/mnt/mediaserver`. AppArmor unconfined + proc/sys rw mount for Docker compatibility.

### ct-files (LXC — VMID 107 on proxmoxmain)
- **IP:** 192.168.3.11
- **User:** root
- **OS:** Debian 13 (Trixie), privileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 2 vCPU, 2048MB RAM, 512MB swap, 16GB disk
- **Role:** File server. Runs Samba for SMB shares plus two copyparty instances providing a Drive-like web UI over the same trees.
- **Stack:** `/opt/stacks/ct-files/docker-compose.yml` (local copy: `stacks/ct-files/`)
- **Ports:** 139/445 (Samba SMB), 3923 (copyparty psy), 3924 (copyparty family)
- **Config notes:** Privileged CT for clean UID mapping on shared storage. Full mergerfs pool (`/mnt/cloud`) bind-mounted into CT. AppArmor unconfined for Docker compatibility. Samba config/data/users from `/mnt/cloud/volumes/samba/`. **copyparty (2026-07-28):** replaced FileBrowser, which exposed the *entire* pool. Two containers, one per uid — `copyparty-psy` (uid 1000, :3923, `drive.lan` / `drive.<PERSONAL_DOMAIN>`) and `copyparty-family` (uid 1001, :3924, `family.lan` / `family.<PERSONAL_DOMAIN>`). Each serves one Samba tree at its webroot with one account and no root volume, so neither can reach the other or the wider pool. Never run as root — the `uid` volflag would require it and this is a privileged CT. **The argon2 salt at `/opt/stacks/ct-files/copyparty/<name>/copyparty/ah-salt.txt` is load-bearing: changing a container's `user:` or losing that file silently invalidates every password hash.** Public path is cloudflared → copyparty *directly* (not via Caddy) so `CF-Connecting-IP` survives (verified: real public client IP reaches copyparty); Caddy serves only the `.lan` names and overwrites that header so a LAN client cannot forge it. Note that clients reaching ct-files **through the Tailscale subnet router** (`Main-Gateway`, which advertises both `192.168.1.0/24` and `192.168.3.0/24`) all arrive as `192.168.3.1` and therefore share one IP-ban bucket; same-subnet hosts log their real address. **WebDAV/PUT through the tunnel is capped at 100MB/file by Cloudflare's free plan** — the web UI's chunked up2k uploader is not. Regenerable index/thumbnail cache at `/var/lib/copyparty/` — deliberately outside `/opt/stacks` so ct-backup does not ship it. Web deletes are permanent and bypass Samba's recycle. Runbook: `stacks/ct-files/README.md`.

### ct-games (LXC — VMID 112 on proxmoxmain)
- **IP:** 192.168.3.14
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 6 vCPU, 24576MB RAM (with a 21GB `memory.high` throttle), 4096MB swap, 40GB disk
- **Role:** Game server host. Runs two Minecraft servers (vanilla/Paper + heavy modded) plus two itzg/mc-backup sidecars (daily `.tgz` to mergerfs). Public reach for mc-vanilla is via UniFi port-forward → `mc.<PERSONAL_DOMAIN>:25565` (direct from static public IP — see top-level *Upstream / External Access*). A Playit.gg agent remains in the stack as transitional fallback since 2026-04-21 and will be removed once the direct endpoint is proven stable.
- **Stack:** `/opt/stacks/ct-games/docker-compose.yml` (local copy: `stacks/ct-games/`)
- **Ports:** 25565 (mc-vanilla game, also publicly reachable via UniFi PF), 25566 (mc-modded game), 25575 (mc-vanilla RCON, LAN-only), 25576 (mc-modded RCON, LAN-only)
- **Config notes:** AppArmor unconfined + proc/sys rw for Docker-in-LXC. Shared `gamesnet` Docker bridge for agent→MC routing. Live world data on CT's NVMe at `/opt/stacks/ct-games/data/`. Archive bind mount: `/mnt/cloud/volumes/games/archives` → `/mnt/archives` (daily `.tgz` per server, 14-day retention via `PRUNE_BACKUPS_DAYS`). Playit agent (transitional): reads `SECRET_KEY` from `PLAYIT_SECRET` in `.env`; two tunnels attached server-side. **Heap sizing is the real control, not the CT limit:** the JVM never exceeds its `-Xmx` however much the container allows, so `MEMORY:` in compose is what matters. mc-vanilla is 4G, mc-modded 12G (raised from 8G on 2026-09-01 as it becomes the heavy modded server; ~12-16G is the practical ceiling before G1 pause times grow faster than the extra heap helps). **Both run `USE_AIKAR_FLAGS`** — a large heap on stock G1 settings collects lazily then stalls, so an unflagged 12G stutters worse than a flagged 8G. Aikar's flags include `AlwaysPreTouch`, so each server's full heap shows as resident immediately; that is expected, not a leak. Note mc-modded silently ran at `Xmx4G` from 2026-04-20 to 2026-09-01 because its container was never recreated after a compose edit — **check `docker inspect` env against compose after changing memory**, the file alone proves nothing.

### ct-mgmt (LXC — VMID 108 on proxmoxnode)
- **IP:** 192.168.3.12
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 1 vCPU, 512MB RAM, 256MB swap, 4GB disk
- **Role:** Management and monitoring. Runs Portainer CE, the custom Home Lab dashboard, Gatus uptime monitoring, and Caddy reverse proxy for all `.lan` services.
- **Stack:** `/opt/stacks/ct-mgmt/docker-compose.yml` (local copy: `stacks/ct-mgmt/`). Also runs the native systemd `infra-mirror.timer` from `stacks/ct-mgmt/infra-mirror/` for CLI release distribution at `infra-bin.lan`.
- **Ports:** 80/443 (Caddy), 3000 (dashboard), 8080 (Gatus status page), 9443 (Portainer HTTPS UI), 8000 (Edge Agent communication)
- **Dashboard:** Custom Preact + Bun SSR app with live health checks and Proxmox resource monitoring (source: `stacks/ct-mgmt/dashboard-src/`). Requires PVE API token in `dashboard-src/.env` (gitignored).
- **Gatus:** Uptime monitoring with 3-tier checks (critical/important/background) and Telegram alerting. Config: `stacks/ct-mgmt/gatus/config.yaml`. Telegram credentials and the Animus settings (`ANIMUS_*`: public domain, key of the hourly report, handled security notices) are in `gatus/.env` (gitignored, see `gatus/.env.example`); Gatus does not start without the key, so the settings come before the config.
- **Config notes:** AppArmor set to unconfined for Docker compatibility. Portainer manages remote environments via their portainer-agent (port 9001). **Moved to proxmoxnode 2026-09-29** (`pct migrate 108 proxmoxnode --restart`, from proxmoxmain) after proxmoxmain began hard-freezing: Gatus had lived on the host it was meant to watch, so both freezes that day produced no Telegram alert. With Pi-hole already on proxmoxnode, DNS, `.lan` routing for proxmoxnode's services, and monitoring now all survive a proxmoxmain outage. IP and MAC are unchanged, so nothing downstream moved. The dashboard's `PVE_API_URL` now points at proxmoxnode (`192.168.3.3`) — either node serves the cluster-wide API, and this one is the one that stays up. **Caveat:** in the two-node cluster proxmoxnode alone is not quorate, and `pve-guests` autostart waits for quorum — if proxmoxnode reboots while proxmoxmain is down, ct-dns, ct-mgmt and ct-ha stay stopped until `pvecm expected 1` is run on it (a QDevice would fix this properly).

### ct-ha (LXC — VMID 111 on proxmoxnode)
- **IP:** 192.168.3.10 (inherited from retired HAOS VM — see note below)
- **MAC:** `<HAOS_INHERITED_MAC>` (inherited from retired HAOS VM)
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 2 vCPU, 4096MB RAM, 1024MB swap, 16GB disk
- **Role:** Home automation. Runs Home Assistant Container + Mosquitto MQTT broker.
- **Stack:** `/opt/stacks/ct-ha/docker-compose.yml` (local copy: `stacks/ct-ha/`)
- **Configuration as code:** `stacks/ct-ha/config/` tracks the four core YAML files, `dashboards/casa.yaml`, `dashboards/impostazioni.yaml`, and `tools/camera_power.py` (baseline 2026-11-04). Use `python scripts/ha-config.py diff|check|apply` for YAML; apply validates a private staged copy, backs up previous YAML, and saves files without reloading. Activate through the matching API reload or a controlled restart. Generic `infra deploy` excludes HA's config tree. UI-created dashboards/helpers and registries/integrations remain API-managed, not Git-declarative; never edit or commit raw `.storage`. HA image pinned to `2026.10.4`. The 2026-11-04 cleanup removed experimental themes/plugins, all old helpers (including the camera switch), and both legacy camera automations; only HACS + Frigate custom integrations remain. The family dashboard is `/casa-famiglia/casa` (system default for all users; since 2026-11-17 one overview view with Bubble Card pop-ups, built on HACS frontend cards Mushroom, Bubble Card, Advanced Camera Card, apexcharts-card, auto-entities, card-mod, kiosk-mode and button-card; a fullscreen no-scroll panel view, header hidden on phones — see the README); admin routine settings are `/casa-impostazioni/routine`. The shared routine runner verifies camera and shutter results before completion; `python scripts/check_ha_routines.py` exercises the proposed scripts in an isolated HA runtime with simulated devices. Night targets are owner-confirmed 15%; morning opens office/kitchen/master only. Shutter options are enabled for button presses, never replayed on startup. Camera PoE uses the approved private `/config/.camera-power.json` and a certificate-pinned, camera-only helper; never commit that file or bypass its mapping checks. Phone presence and automatic heating remain pending commissioning. Runbook: `stacks/ct-ha/README.md`.
- **Ports:** 8123 (HA HTTP UI), 1883 (Mosquitto MQTT)
- **Public access (2026-11-17):** `home.<PERSONAL_DOMAIN>` through ct-tunnel, external URL set to it. HA trusts `X-Forwarded-For` only from Caddy (`192.168.3.12`) and ct-tunnel (`192.168.3.6`) — drop ct-tunnel from `trusted_proxies` and the public hostname returns 400. IP ban after 5 failed logins; Tailscale-routed clients all arrive as `192.168.3.1` and share one ban bucket — unban by removing the address from `config/ip_bans.yaml` and restarting. Changing these settings goes through the `http/config/configure` WebSocket command (restarts HA into a trial config that auto-reverts unless promoted).
- **Config notes:** AppArmor unconfined + proc/sys rw mount for Docker compatibility. HA uses `network_mode: host` for mDNS/zeroconf. Mosquitto passwd file at `stacks/ct-ha/mosquitto/config/passwd` (gitignored). MQTT broker reachable from HA at `127.0.0.1:1883` and from LAN at `192.168.3.10:1883`. **Since 2026.10 HA's `http:` settings (trusted proxy for Caddy, forwarded-for) live in `config/.storage/http`** and are edited under Settings → System → Network; the legacy YAML `http:` block was removed during the 2026-11-04 cleanup. The Frigate custom integration reinstalls `hass-web-proxy-lib` from PyPI at startup after an image change, so the container needs internet then.
- **Network note:** The router has a per-client rule granting HAOS access to the IoT subnet (192.168.2.0/24). To inherit that access without router-side changes, ct-ha was given HAOS's original MAC + IP. Any replacement for ct-ha in the future should also inherit those identifiers (or update the router rule).

### ct-tools (LXC — VMID 110 on proxmoxmain)
- **IP:** 192.168.3.15
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 2 vCPU, 2048MB RAM, 512MB swap, 8GB disk
- **Role:** Utility services. Runs ESPHome dashboard for IoT device firmware management.
- **Stack:** `/opt/stacks/ct-tools/docker-compose.yml` (local copy: `stacks/ct-tools/`)
- **Ports:** 6052 (ESPHome HTTP UI)
- **Config notes:** AppArmor unconfined + proc/sys rw mount for Docker compatibility. ESPHome uses `network_mode: host` for mDNS device discovery. **IoT VLAN access (2026-07-07):** ct-tools (`192.168.3.15`) was added to the UniFi gateway allow-exception that grants access into the IoT VLAN (`192.168.2.0/24`), mirroring ct-ha's grant — so the ESPHome dashboard can reach/OTA the ESPHome devices there (8 thermostats, of which thermo-2 is dead since 2026-10-14, + presence sensors 1–4 at `192.168.2.113`, `.170`, `.163`, `.156`). Verified: ct-tools reaches all live devices on API port 6053. Note: mDNS auto-discovery still won't cross the VLAN (UniFi mDNS reflector is off) — manage devices by IP, and if OTA can't resolve a device by name add `use_address:`/`manual_ip` to its config. **Presence fleet (2026-10-26):** four ESP32-WROOM-32 + LD2420 sensors are integrated in Home Assistant; all report radar firmware `v1.6.1`, presence and distance. Sensor 1 retained its working firmware; sensors 2–4 were USB-flashed from BLVCKFlow using ESPHome 2026.9.0. Build on the workstation, never on this 2GB CT. **Since ESPHome 2026.10 the image runs Device Builder** (replaces the old dashboard): it caches toolchains under `/config/.esphome/`, i.e. inside `/opt/stacks`, so a build here would also push gigabytes into the B2 backup; it listens on `:6055` for remote-build pairing (pairing BLVCKFlow with `remote_compute_only` would enforce workstation-only builds); `ESPHOME_DASHBOARD_USE_PING` is ignored. All device YAMLs still use `ota: password:`, deprecated since 2026.9 and removed in 2027.3 — move them to `encryption:` at the next build. Unique credentials live in the backed-up ESPHome `secrets.yaml`; tracked YAMLs use `!secret`. **Every IoT VLAN client has a UniFi fixed-IP reservation (2026-10-29)** — HA reaches Shelly and ESPHome devices by IP, so a moved lease breaks the integration; reserve any new device before adding it to HA. `use_address` is only the logs/OTA target. Reed-contact window/door sensors: `kitchen-window` (`192.168.2.114`), `window-sensor-1`–`4` (`.115`, `.117`, `.118`, `.119`) and `front-door` (`.120`) — generic names because rooms were undecided, so areas are assigned in HA and devices are renamed there, not in ESPHome. Device YAMLs, verified wiring and recovery artifact locations are documented in `stacks/ct-tools/esphome/README.md`.

### ct-portfolio (LXC — VMID 113 on proxmoxmain)
- **IP:** 192.168.3.16
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 1 vCPU, 1024MB RAM, 256MB swap, 8GB disk
- **Role:** Public-facing portfolio site at `portfolio.<PERSONAL_DOMAIN>`. Runs a Next.js standalone container built from the separate `psychonaut0/portfolio` GitHub repo, distributed via `ghcr.io/psychonaut0/portfolio`.
- **Stack:** `/opt/stacks/ct-portfolio/docker-compose.yml` (local copy: `stacks/ct-portfolio/`). The application source lives in a **separate** repo (`psychonaut0/portfolio`); this repo only owns the deploy descriptor. Roll forward = bump the image tag in the compose file (or `docker compose pull && up -d` for `:latest`); roll back = pin a `:sha-<short>` tag.
- **Ports:** 3000 (Next.js HTTP, also LAN entry via Caddy at http://portfolio.lan and public entry via Cloudflare Tunnel)
- **Config notes:** AppArmor unconfined + proc/sys rw mount for Docker compatibility. Stateless container — no persistent volumes. Public exposure handled entirely by the existing cloudflared tunnel on ct-tunnel (no port-forward, no UniFi changes). Healthcheck targets `127.0.0.1` (not `localhost`) because busybox `wget` in the alpine runtime image doesn't fall back to IPv4 after a refused IPv6 connection.

### ct-workout (LXC — VMID 114 on proxmoxmain)
- **IP:** 192.168.3.17
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 2 vCPU, 2048MB RAM, 512MB swap, 16GB disk
- **Role:** Workout-tracker backend (phone app). Runs a Go API server + its app Postgres, plus the PowerSync sync service + a dedicated PowerSync bucket-storage Postgres. LAN-only — no public exposure.
- **Stack:** `/opt/stacks/ct-workout/docker-compose.yml` (local copy: `stacks/ct-workout/`). The server image is built from the **separate** `psychonaut0/workout-tracker` repo and pulled as `ghcr.io/psychonaut0/workout-tracker-server:sha-<short>`. Roll forward = bump the pinned tag; roll back = pin a previous one.
- **Ports:** 8080 (Go API, LAN entry via Caddy at http://workout.lan), 8090 (PowerSync, http://workout-sync.lan)
- **Config notes:** AppArmor unconfined + proc/sys rw mount for Docker compatibility. Server container runs as dedicated non-root user `workout` (UID 900), which owns `secrets/jwt_private_key.pem` (0600, delivered via compose `secrets:`). One-time `powersync_role` LOGIN+password grant required after fresh deploy *and* after DB restore (plain `pg_dump` doesn't capture roles) — runbook in `stacks/ct-workout/README.md`. Backed up nightly by ct-backup: full `/opt/stacks/ct-workout` tree (includes `.env` + JWT key) plus both Postgres dumps (`pg-dump-workout`, `pg-dump-powersync`).

### ct-chat (LXC — VMID 115 on proxmoxmain)
- **IP:** 192.168.3.18
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 2 vCPU, 2048MB RAM, 512MB swap, 32GB disk
- **Role:** AI chat frontend — a self-hosted ChatGPT equivalent. Runs Open WebUI against a single OpenRouter account, publicly reachable at `chat.<PERSONAL_DOMAIN>` via the existing Cloudflare Tunnel and gated by Cloudflare Access. Native Android/iOS client is Conduit.
- **Stack:** `/opt/stacks/ct-chat/docker-compose.yml` (local copy: `stacks/ct-chat/`)
- **Ports:** 8080 (Open WebUI HTTP)
- **Config notes:** AppArmor unconfined + proc/sys rw mount for Docker compatibility. Image pinned to `v0.12.4`; upstream ships breaking changes between minors and **Conduit v4.2.2 is the tested pair** (first Conduit to support 0.12.4) — roll back to v0.11.0 only together with Conduit v4.0.0. **Disk is 32GB, not 16GB, deliberately:** the image unpacks to 7.16GB and `docker compose pull` fetches the new image before releasing the old, so an upgrade needs ~14GB of images at once; check `df -h /` before pulling. **`RAG_EMBEDDING_ENGINE=openai` and `AUDIO_STT_ENGINE=openai` are load-bearing RAM controls, not preferences** — their empty defaults load SentenceTransformers (~500MB *per worker*) and a local Whisper instance, and the 2GB allocation assumes neither ever loads. **Every OpenRouter slot is configured explicitly (8 vars):** the env docs claim per-slot base URLs inherit `${OPENAI_API_BASE_URL}`, which is **false at first-boot seeding** (verified on v0.11.0) — they seed to literal `https://api.openai.com/v1` with an empty key, so embeddings/STT/TTS/images would all fail while chat worked. **Most Open WebUI settings are persistent `ConfigVar`s:** env is read on *first boot only*, then `data/webui.db` wins, so change settings in the Admin Panel and mirror them back to compose — the compose file is a seed, not live state. TTS returns raw PCM from OpenRouter, which Open WebUI transcodes to mp3 via pydub+ffmpeg (works as-is, no config needed). Image generation costs ~$0.039 each — consider `USER_PERMISSIONS_FEATURES_IMAGE_GENERATION` to scope it. **`WEBUI_AUTH_TRUSTED_EMAIL_HEADER` is deliberately unset:** port 8080 is LAN-reachable, so trusting Cloudflare Access's email header would let any LAN host forge authentication (verified blocked). State is a `./data` bind mount, not a Docker volume, so ct-backup captures the full `/opt/stacks` tree plus an online SQLite `.backup`. Memory uses the Adaptive Memory community function because native Personalization memory only honours ~3 entries (upstream #19196) — re-test memory after every upgrade. No `.lan` hostname by design, so LAN traffic round-trips through the WAN and there is no access at all if the tunnel is down. Runbook: `stacks/ct-chat/README.md`.

### ct-dev (LXC — VMID 116 on proxmoxmain)
- **IP:** 192.168.3.19 (MagicDNS `ct-dev` on the tailnet)
- **User:** psy (UID 1000) — **not root**, unlike the rest of the fleet
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 6 vCPU, 24576MB RAM (with a 20GB `memory.high` throttle), 4096MB swap, 120GB disk
- **Role:** Always-on remote development workspace. Holds the work monorepo and
  keeps long-lived Claude Code sessions alive across disconnects, so work
  continues when the workstation sleeps or is away.
- **Stack:** No Docker stack managed by this repo — provisioning is native
  scripts at `stacks/ct-dev/` (`provision-host.sh` on the hypervisor,
  `provision-ct.sh` inside). The work repo brings its own compose stack.
- **Config notes:** AppArmor unconfined + `lxc.mount.auto: proc:rw sys:rw` (the
  unprivileged-CT form; a `/proc/sys` bind-mount is the privileged-CT pattern
  and fails `pct start` here) + `nesting=1,keyctl=1` for
  Docker-in-LXC. **`/dev/net/tun` is passed through** (`lxc.cgroup2.devices.allow:
  c 10:200 rwm`) — unique in this fleet, and required or Tailscale cannot start.
  **`vm.max_map_count` is only asserted on proxmoxmain, not set:** provisioning
  checks the floor the work stack's OpenSearch needs (262144) is met but writes
  nothing — the host's systemd default is already 1048576, and a `99-` drop-in
  forcing 262144 would have *lowered* a live hypervisor limit, so there is no
  sysctl override to find. Tailscale runs **without** `--accept-routes`: ct-dev
  sits on `192.168.3.0/24`, a subnet the tailnet advertises, and accepting it
  black-holes the LAN.
  The home path `~/Documents/work/<WORK_ORG>/<WORK_REPO>` is **load-bearing** —
  it is byte-identical to the workstation so the git `includeIf` work identity
  applies and Claude Code session directories migrate without rewriting.
  Work happens inside `tmux`, which is the only session-persistence mechanism
  on this box — `tmux` detach/reattach is how work survives a disconnect.
  **`PATH` has three independent
  contexts** on this box — login shells (`/etc/profile.d/`), non-interactive
  `ssh host cmd` (`/etc/environment`, via pam_env), and systemd `--user` units
  (`~/.config/environment.d/`) — any binary added must be verified in all
  three; full detail in `stacks/ct-dev/README.md`.
  **Not backed up, by design:** ct-dev is absent from `CT_IPS` in
  `stacks/ct-backup/scripts/pre-backup.sh` so work source never reaches personal
  B2 storage; the base setup is reproducible instead. Uncommitted work dies with
  the container. **Memory limits on proxmoxmain are caps, not reservations, and the host
  is oversubscribed on paper:** proxmoxmain has 64GB physical (upgraded from
  32GB on 2026-09-01) against roughly 72GB of configured CT limits. The signal
  to watch is *actual* usage (`free -g`), never the sum of limits.
  **ct-dev carries a 20GB `memory.high` below its 24GB hard limit
  (`lxc.cgroup2.memory.high` in the CT config, verified to survive a restart).**
  That is not tuning, it is the fix for a real outage: on 2026-09-01 ct-dev
  filled all 12GB of its old limit *and* all 4GB of its swap, then thrashed
  reclaim — 21.6M `memory.events high` — until nothing inside could fork.
  Both `ssh` and `pct exec` hung, and host load hit 142, degrading every other
  container. Nothing was OOM-killed; it simply ground to a halt with no warning.
  `memory.high` makes the kernel throttle the cgroup before that point, so it
  slows down and stays reachable instead of freezing solid.
  Restarting ct-nvr adds real usage (Frigate plus its transcodes) and
  tightens actual headroom, so check `free -g` before running heavy builds
  alongside it.
  Runbook: `stacks/ct-dev/README.md`.

### ct-animus (LXC — VMID 117 on proxmoxmain)
- **IP:** 192.168.3.20
- **User:** root
- **OS:** Debian 13 (Trixie), unprivileged LXC
- **SSH:** Port 22, key-only. The guest's own nftables guard accepts TCP 22 only from the admin CIDR and the backup source.
- **Resources:** 2 vCPU, 6144MB RAM (with a 5GB `memory.high` throttle), 1024MB swap, 32GB disk — the envelope `provision-host.sh` creates
- **Role:** Private LAN commissioning foundation for Animus: API and Authentik identity only. Since 2026-12-22 it holds the owner's own app data (owner-commissioning profile, by the owner's decision); it is still not qualified or production-ready, and the plan is to move it to a VPS.
- **Stack:** `/opt/stacks/ct-animus/docker-compose.yml` (local copy: `stacks/ct-animus/`). Services `app-postgres`, `auth-postgres`, `auth-server`, `auth-worker`, `migrate` (`operator` profile, one-shot) and `api` (`commissioning` profile). The API image is loaded privately on the CT (`pull_policy: never`); there is no registry pull or source checkout on the guest.
- **Ports:** 8095 (API, http://hub.lan via Caddy, only `GET`/`HEAD /healthz`), 9000 (Authentik, http://auth.lan via Caddy, only from proxmoxmain `192.168.3.2`: the owner's commands and the admin pages), both bound to the CT address; no database port is published. The public names don't use these ports: they arrive through the door.
- **Door to the internet:** `stacks/ct-animus/gate/`, a Compose project of its own (`ct-animus-gate`: a small gate and the tunnel program, no data, no port on the machine) outside the guarded stack, started only by its unit. As root on the CT: `/usr/local/lib/animus-door/door.py close` (needs nothing from Cloudflare, holds across restarts), `... open`, `... status`. See [the stack README](stacks/ct-animus/README.md#the-door-to-the-internet).
- **Watching:** `animus-report.timer` sends the home monitor an hourly report (fewer than ten failed sign-ins, and the daily setup check passed); the two are alarms of their own, and so is a missing report. [Alarms and what to do](stacks/ct-animus/ops/README.md#alarms).
- **Lifecycle:** deploy and restart must go **only** through the guarded lifecycle — `animus-stack.service` and the guarded launcher `/usr/local/lib/animus-backup/compose.py`. That lifecycle is source tooling, installed only per `stacks/ct-animus/ops/README.md` after separately reviewed operator evidence. `infra deploy` and `infra restart` refuse ct-animus in every form (CT, service, `ct:svc`, `migrate`); `infra status`, `ls` and `logs` still work. Never use raw Compose or Portainer to start the API or Auth processes past the hold.
- **Config notes:** `provision-host.sh` creates the CT stopped, with `onboot=0` and its network link down; The owner enabled onboot on 2026-12-22, after one guest reboot brought the guard, Docker, SSH and the stack up with no manual step (health after 33 s); a host reboot has not been tried. The ingress guard (`stacks/ct-animus/network/`) must verify before SSH or Docker can start, with no fallback to a weaker firewall. No Docker socket or Redis, and no tunnel but the door's; the Portainer agent is deferred. Authentik container logging is disabled because failed challenges can contain credentials. **Backup:** plain only. `host-export.sh` on proxmoxmain dumps both databases and the private settings into `/var/backup-export/ct-animus/`, which the nightly restic snapshot carries as `host-cfg-main/ct-animus/` (writers not stopped), with the files that exist only on the machine in a second archive. The [restore](stacks/ct-animus/backup/README.md#restore-from-the-nightly-copy) was gone through on 2026-12-23 in a practice copy of the machine, not yet on a really new one. The coherent-backup tooling in `stacks/ct-animus/backup/` is source only until its live installation is separately reviewed. VMID 117 is the next free ID in this inventory; `provision-host.sh` re-checks it against the cluster and refuses an existing guest. Its `docs/hardware.md` boot-disk row shows the provisioned size; Data% is filled in once measured live. Runbooks: `stacks/ct-animus/README.md`, `stacks/ct-animus/ops/README.md`, `stacks/ct-animus/network/README.md`.

### ct-photos (LXC — VMID 106 on proxmoxmain)
- **IP:** 192.168.3.9
- **User:** root
- **OS:** Debian 13 (Trixie), privileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 4 vCPU, 8192MB RAM, 2048MB swap, 32GB disk
- **Role:** Photo management. Runs Immich, with ML inference on the GTX 1650 SUPER (CUDA).
- **Stack:** `/opt/stacks/ct-photos/docker-compose.yml` (local copy: `stacks/ct-photos/`)
- **Ports:** 2283 (Immich HTTP UI)
- **Config notes:** Privileged CT for device access. NVIDIA passthrough via PVE `dev0..dev3` (see proxmoxmain); the ML container is the `-cuda` image variant. Before 2026-09-26 the ML container was the plain (CPU-only) image, so the iGPU it was handed was never actually used. Immich data on mergerfs pool (`/mnt/cloud/volumes/mediaserver/immich`) bind-mounted into CT at `/mnt/immich`. DB password in `/opt/stacks/ct-photos/.env`. **Images are pinned (`v3.3.5` since 2026-10-29; pre-upgrade dump in `/mnt/immich/pre-v3.3-upgrade/`), not `:release`** — the floating tag silently spans major versions, and v3 is exactly the kind of jump that must not happen unattended. **The DB runs VectorChord, migrated off pgvecto.rs on 2026-09-06** (`vchord 0.4.3` + `vector 0.8.1`; the old `vectors` extension is gone): v3.0.0 removed pgvecto.rs support outright, so the migration was done in two phases — DB image swapped to `ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0` *while still on v2.7.5* so the v2 server could reindex `clip_index`/`face_index` (~11s at 10k assets), then the server bumped to v3.1.0. Doing both at once would have left a v3 server refusing a pgvecto.rs DB. **This is one-way — do not downgrade Immich below 1.133.0.** The image keeps `pgvectors0.2.0` so it can still restore pre-migration dumps; the leaner `…-vectorchord0.4.3` variant drops that and should only be adopted once old dumps are retired. **`DB_STORAGE_TYPE: "HDD"` is load-bearing, not cosmetic** — `/mnt/immich/db` sits on the mergerfs pool of two WD Reds (see `docs/hardware.md`), and the image tunes itself for SSD by default. **`IMMICH_MEDIA_LOCATION` is set explicitly** because the library is at the legacy `/usr/src/app/upload`, not upstream's `/data`: Immich auto-detects by checking both paths and falls back to the legacy one only when the choice is *ambiguous*, which here depended on an empty anonymous `/data` volume happening to exist. Pinning the env var removes that coincidence. **Disk is 32GB, not 16GB, deliberately:** `docker compose pull` fetches the new images before releasing the old, and the v3 server + ML are ~5GB — the upgrade peaked at 15GB used and could not have completed on the old 16GB disk. Redis is still `6.2-alpine` while upstream has moved to `valkey:9`; it works (BullMQ needs only Redis 5+) but is a pending follow-up. Expect a burst of `Unable to run job handler (Ocr): Machine learning repository not been setup` errors in the first ~30s after any restart — OCR jobs dequeue before the ML config loads, and it stops on its own. Pre-upgrade `pg_dump` + cold DB tar kept at `/mnt/immich/pre-v3-upgrade/`.

### ct-backup (LXC — VMID 109 on proxmoxmain)
- **IP:** 192.168.3.13
- **User:** root
- **OS:** Debian 13 (Trixie), privileged LXC
- **SSH:** Port 22, key-based auth (no password)
- **Resources:** 1 vCPU, 512MB RAM, 256MB swap, 4GB disk
- **Role:** Off-site backup runner. Runs restic nightly against Backblaze B2, pulling .env files + Docker named volumes + Immich and workout Postgres dumps + /etc/pve + host config from all other CTs and both Proxmox nodes, plus bind-mounted bulk data (Immich, samba/psy, *arr configs, Jellyfin config, Frigate config) and the full /opt/stacks tree for ct-ha, ct-tools, ct-games, and ct-workout.
- **Stack:** `/opt/stacks/ct-backup/` (local copy: `stacks/ct-backup/`) — no Docker; scripts + systemd units installed natively.
- **Ports:** 80 (Caddy status endpoint at `backup.lan`)
- **Schedule:** nightly 03:00, weekly prune Sun 04:00, monthly partial check 1st of month 05:00. Triggered by systemd timers; status.json served for Gatus freshness check.
- **Config notes:** Privileged LXC (to read host files with arbitrary ownership without idmap gymnastics). Read-only bind mounts for bulk data sources. SSH key in `/root/.ssh/id_ed25519` with forced-command restrictions on every target via `backup-dispatch.sh`. Secrets in `/etc/restic/` (repo password, B2 creds, Telegram creds). Caddy systemd override at `/etc/systemd/system/caddy.service.d/lxc-override.conf` disables `PrivateTmp`/`ProtectSystem` for LXC compatibility.

### Termux (Nothing Phone A024)
- **User:** u0_a416
- **OS:** Android 16 (API 36), Termux
- **SSH key:** `ssh-ed25519 ...termux@nothing-a024`
- **Role:** Mobile dev environment. Has passwordless SSH to all machines above.

## Network Layout

```
Termux (phone)
  ├── ssh blvckmain      → 192.168.1.110:22  (psy, key auth)
  ├── ssh proxmoxmain    → 192.168.3.2:22    (root, key auth)
  ├── ssh proxmoxnode    → 192.168.3.3:22    (root, key auth)
blvckflow (ROG Flow Z13)
  ├── ssh blvckmain      → 192.168.1.110:22  (psy, key auth)
  └── (all ct-* below plus proxmoxmain/proxmoxnode, same aliases as blvckmain)
blvckmain (main PC)
  ├── ssh ct-dns         → 192.168.3.5:22    (root, key auth)
  ├── ssh ct-tunnel      → 192.168.3.6:22    (root, key auth)
  ├── ssh ct-nvr         → 192.168.3.7:22    (root, key auth)
  ├── ssh ct-media       → 192.168.3.8:22    (root, key auth)
  ├── ssh ct-photos      → 192.168.3.9:22    (root, key auth)
  ├── ssh ct-files       → 192.168.3.11:22   (root, key auth)
  ├── ssh ct-mgmt        → 192.168.3.12:22   (root, key auth)
  ├── ssh ct-games       → 192.168.3.14:22   (root, key auth)
  ├── ssh ct-ha          → 192.168.3.10:22   (root, key auth)
  ├── ssh ct-tools       → 192.168.3.15:22   (root, key auth)
  ├── ssh ct-portfolio   → 192.168.3.16:22   (root, key auth)
  ├── ssh ct-workout     → 192.168.3.17:22   (root, key auth)
  ├── ssh ct-chat        → 192.168.3.18:22   (root, key auth)
  ├── ssh ct-dev         → 192.168.3.19:22   (psy, key auth)
  ├── ssh ct-animus      → 192.168.3.20:22   (root, key auth)
  └── ssh ct-backup      → 192.168.3.13:22   (root, key auth)
```

## Services

Home Lab dashboard runs on ct-mgmt (http://home.lan) — custom Preact + Bun SSR app with service health checks and live Proxmox resource stats (node CPU/RAM, SSD + mergerfs storage).
Portainer CE runs on ct-mgmt (https://portainer.lan or https://192.168.3.12:9443) and manages container environments across CTs via portainer-agent (port 9001).
Gatus uptime monitoring runs on ct-mgmt (http://status.lan or http://192.168.3.12:8080) with 3-tier service checks and Telegram alerts via @blvckhomelab_bot.
Frigate NVR runs on ct-nvr (https://nvr.lan or https://192.168.3.7:8971) with NVIDIA-accelerated video decoding.
Jellyfin media server runs on ct-media (https://jellyfin.lan or http://192.168.3.8:8096) with NVENC hardware transcoding, alongside Sonarr, Radarr, Deluge, Prowlarr, and FlareSolverr.
Samba runs on ct-files for SMB shares (`psy`, `family`). copyparty provides the web drive over the *same* trees — http://drive.lan / https://drive.<PERSONAL_DOMAIN> (psy) and http://family.lan / https://family.<PERSONAL_DOMAIN> (family), each jailed to one tree. Access-only, no sync client; no native mobile app (responsive web UI + WebDAV). Web deletes are permanent and bypass Samba's recycle.
Home Assistant Container runs on ct-ha (https://homeassistant.lan or http://192.168.3.10:8123 on LAN, https://home.<PERSONAL_DOMAIN> publicly) for home automation, alongside Mosquitto MQTT broker on the same host.
ESPHome dashboard runs on ct-tools (http://esphome.lan or http://192.168.3.15:6052) for IoT configuration, logs and OTA updates. Compile firmware on BLVCKFlow, never on ct-tools.
Proxmox VE runs on proxmoxmain (https://proxmox.lan or https://192.168.3.2:8006) and proxmoxnode (https://proxmox-node.lan or https://192.168.3.3:8006).
Immich photo management runs on ct-photos (https://immich.lan or http://192.168.3.9:2283) with CUDA ML inference.
Minecraft servers run on ct-games (192.168.3.14:25565 for vanilla/Paper, :25566 for modded). Vanilla is publicly reachable at `mc.<PERSONAL_DOMAIN>:25565` via UniFi port-forward from the static public IP. Playit.gg agent remains as transitional fallback and will be retired. LAN RCON on :25575 (vanilla) / :25576 (modded). Daily `.tgz` archives on mergerfs at `/mnt/cloud/volumes/games/archives/<server>/`.
Portfolio site runs on ct-portfolio (https://portfolio.<PERSONAL_DOMAIN> publicly, http://portfolio.lan on LAN). Stateless Next.js standalone container pulled from `ghcr.io/psychonaut0/portfolio:latest`. Source repo: `github.com/psychonaut0/portfolio` (separate from infra).
Workout-tracker backend runs on ct-workout (http://workout.lan API, http://workout-sync.lan PowerSync). Go API + app Postgres + PowerSync service + dedicated bucket-storage Postgres, serving the phone app. LAN-only. Server image: `ghcr.io/psychonaut0/workout-tracker-server` (source repo `github.com/psychonaut0/workout-tracker`, separate from infra).
Open WebUI runs on ct-chat (https://chat.<PERSONAL_DOMAIN> publicly, http://192.168.3.18:8080 on LAN) as a self-hosted ChatGPT equivalent over a single OpenRouter account — persistent memory, Brave-backed web search, embeddings/STT/TTS/image generation all through the same key. Public access is gated by Cloudflare Access; Conduit is the native Android/iOS client. There is deliberately no `.lan` hostname.
Remote development container runs on ct-dev (ssh ct-dev). Holds the work
monorepo; tmux keeps agent sessions alive across disconnects. Not backed up
by design.
Animus private commissioning foundation runs on ct-animus (public at https://hub.<ANIMUS_DOMAIN> and https://auth.<ANIMUS_DOMAIN> through its own door; at home only http://hub.lan/healthz, and http://auth.lan from proxmoxmain) — API plus Authentik identity, holding the owner's own app data since 2026-12-22; nothing there is production-ready. Deploy and restart must go only through its guarded lifecycle (source tooling, installed per `stacks/ct-animus/ops/README.md` after reviewed evidence); `infra deploy` and `infra restart` refuse it.
infra CLI release mirror runs natively on ct-mgmt as a systemd timer (every 5 min) and is served via Caddy at http://infra-bin.lan. Pulls GitHub Release artifacts and re-publishes to the LAN. Source + deploy notes: `stacks/ct-mgmt/infra-mirror/`.
Hardware and storage details in `docs/hardware.md`.

## CLI

`infra` is a Go CLI installed at `~/.local/bin/infra` (workstations) and `/usr/local/bin/infra` (every CT + Proxmox node). Source at `cli/`. Self-updates via the LAN release mirror (`http://infra-bin.lan`) — no repo checkout required on consumers. Bootstrap a fresh host with `curl -fsSL http://infra-bin.lan/install.sh | sh`. Build/install locally with `cd cli && make install`.

**Prefer `infra` over raw SSH for fleet operations.** Common tasks:

| Task | Command |
|---|---|
| List service → CT mapping | `infra ls` |
| See container state across the fleet | `infra status` (add `--ct ct-X` to scope) |
| Tail a service's logs | `infra logs <service>` |
| Restart a service | `infra restart <service>` |
| Pull + redeploy a service / whole CT | `infra deploy <service\|ct>` |
| Proxmox CT overview (VMID, IP, CPU/RAM/disk) | `infra ct status` |
| Add/remove a `<name>.lan` service (Caddy + Pi-hole at once) | `infra dns add <name>.lan <upstream-url>` / `infra dns rm <name>.lan` |
| Audit DNS/Caddy drift                                       | `infra dns ls`, `infra dns sync` — both also flag unmanaged records in pihole.toml's `[dns] hosts` array (exit 1) |
| Mirror + audit Cloudflare Tunnel ingress                    | `infra tunnel ls`, `infra tunnel export`, `infra tunnel diff` |
| Self-update from the LAN mirror | `infra update [-y]` |
| Build from a repo checkout instead | `infra update --from-source` |

Fall back to raw SSH only for things `infra` doesn't yet wrap: Proxmox host operations (creating CTs, editing PCT configs), bind-mount tweaks, restic ops on ct-backup, and the like.

Design specs: `docs/superpowers/specs/2026-04-18-infra-cli-design.md` (v1), `2026-04-29-infra-cli-cicd-design.md` (CI/CD pipeline + LAN mirror), and `2026-04-30-infra-dns-design.md` (Caddy + Pi-hole sync).
