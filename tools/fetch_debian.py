import os, lzma, urllib.request, re, json
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_DIR = os.environ.get("XIAOMO_BUILD_DIR", os.path.join(REPO_ROOT, "build"))
DEB_CACHE = os.path.join(BUILD_DIR, "deb_cache")
os.makedirs(DEB_CACHE, exist_ok=True)

MIRROR = "http://deb.debian.org/debian"
PKG_INDEX_URL = f"{MIRROR}/dists/bullseye/main/binary-armhf/Packages.xz"
PKG_INDEX_PATH = os.path.join(DEB_CACHE, "Packages.xz")

if not os.path.exists(PKG_INDEX_PATH):
    print("Downloading Packages.xz ...")
    urllib.request.urlretrieve(PKG_INDEX_URL, PKG_INDEX_PATH)
print(f"Packages.xz size: {os.path.getsize(PKG_INDEX_PATH)} bytes")

raw = lzma.decompress(open(PKG_INDEX_PATH, "rb").read()).decode("utf-8", "ignore")
pkgs = {}
provides = {}
for stanza in raw.split("\n\n"):
    if not stanza.strip():
        continue
    rec = {}
    cur_k = None
    for line in stanza.splitlines():
        if line.startswith((" ", "\t")) and cur_k:
            rec[cur_k] += "\n" + line
        elif ":" in line:
            k, v = line.split(":", 1)
            rec[k.strip()] = v.strip()
            cur_k = k.strip()
    name = rec.get("Package")
    if not name:
        continue
    pkgs[name] = rec
    if "Provides" in rec:
        for p_item in rec["Provides"].split(","):
            pname = p_item.strip().split()[0]
            provides.setdefault(pname, []).append(name)

print(f"Parsed {len(pkgs)} packages from bullseye/main/armhf")

# Seed packages: all Essential + Priority: required + rich full-feature Debian userspace
seeds = [name for name, r in pkgs.items() if r.get("Essential") == "yes" or r.get("Priority") == "required"]
extra_seeds = [
    # Core & APT
    "apt", "debian-archive-keyring", "gpgv", "ca-certificates", "openssl",
    "bash", "dash", "coreutils", "dpkg", "tar", "gzip", "xz-utils", "bzip2",
    "util-linux", "findutils", "grep", "sed", "diffutils", "procps", "psmisc",
    "less", "sudo", "passwd", "login", "adduser", "sysvinit-utils",
    # Networking & SSH & Native Wi-Fi/DHCP/BT + Concurrent STA/AP + NAT (no Android framework needed!)
    "openssh-server", "openssh-client", "iproute2", "iputils-ping", "net-tools",
    "curl", "wget", "netcat-openbsd", "dnsutils", "wireless-tools",
    "wpasupplicant", "isc-dhcp-client", "bluez",
    "iw", "iptables", "dnsmasq-base", "hostapd",
    # Python & Hardware / CLI tools + Ultra-Low-RAM Floating DE (JWM) + TigerVNC + Settings GUI
    "python3", "python3-minimal", "python3-tk", "nano", "vim-tiny", "htop", "tmux",
    "alsa-utils", "usbutils", "i2c-tools", "evtest", "cron", "tzdata",
    "jwm", "tigervnc-standalone-server", "tigervnc-common",
    "x11-xserver-utils", "x11-utils", "xdotool", "dbus-x11", "libxtst6", "ffmpeg", "exfat-fuse", "exfat-utils",
    "lxterminal", "pcmanfm", "fonts-wqy-microhei", "fonts-dejavu-core",
]
for s in extra_seeds:
    if s in pkgs and s not in seeds:
        seeds.append(s)
    elif s not in pkgs:
        print("WARNING seed not found:", s)

# Avoid pulling heavy/broken-on-3.18-no-systemd-pid1 packages when an alternative exists
AVOID = {"systemd-sysv", "udev", "initramfs-tools", "linux-image-armmp", "exim4-daemon-light", "exim4"}
# Preferred alternatives for common virtual/OR deps
PREFER = {
    "debconf": "debconf",
    "awk": "mawk",
    "default-mta": None,
    "mail-transport-agent": None,
    "cron-daemon": "cron",
    "default-logind": None,
    "logind": None,
    "systemd-sysv": None,
}

selected = set()
queue = list(seeds)

def parse_dep_groups(dep_str):
    groups = []
    if not dep_str:
        return groups
    for part in dep_str.split(","):
        alts = []
        for a in part.split("|"):
            a = a.strip()
            if not a: continue
            name = re.split(r"[\s(:]", a)[0]
            alts.append(name)
        if alts:
            groups.append(alts)
    return groups

while queue:
    name = queue.pop(0)
    if name in selected or name not in pkgs:
        continue
    selected.add(name)
    rec = pkgs[name]
    for field in ("Pre-Depends", "Depends"):
        for alts in parse_dep_groups(rec.get(field, "")):
            # Already satisfied?
            if any(a in selected for a in alts):
                continue
            if any(any(prov in selected for prov in provides.get(a, [])) for a in alts):
                continue
            # Pick best non-avoid real package
            chosen = None
            for a in alts:
                if a in pkgs and a not in AVOID:
                    chosen = a
                    break
            if chosen is None:
                # Try providers
                for a in alts:
                    for prov in provides.get(a, []):
                        if prov in pkgs and prov not in AVOID:
                            chosen = prov
                            break
                    if chosen: break
            if chosen is None:
                # Fallback even if avoided (only if truly required with no alternative)
                for a in alts:
                    if a in pkgs:
                        chosen = a
                        break
            if chosen and chosen not in selected:
                queue.append(chosen)

# Also drop systemd/udev if accidentally pulled as optional? Check if systemd is in selected
print(f"Resolved {len(selected)} packages total")
tot_dl = sum(int(pkgs[p].get("Size", 0)) for p in selected)
tot_inst = sum(int(pkgs[p].get("Installed-Size", 0)) for p in selected)
print(f"Total download size: {tot_dl/1024/1024:.1f} MiB, Installed size: {tot_inst/1024:.1f} MiB")
print("Includes systemd?", [p for p in sorted(selected) if "systemd" in p or "udev" in p])

# Save resolved list for builder
resolved_meta = {p: pkgs[p] for p in sorted(selected)}
open(os.path.join(DEB_CACHE, "resolved.json"), "w", encoding="utf-8").write(json.dumps(resolved_meta, indent=1))

# Download all .deb files in parallel (8 threads)
def dl_one(p):
    fn = pkgs[p]["Filename"]
    local = os.path.join(DEB_CACHE, os.path.basename(fn))
    if os.path.exists(local) and os.path.getsize(local) == int(pkgs[p]["Size"]):
        return p, "cached"
    url = f"{MIRROR}/{fn}"
    urllib.request.urlretrieve(url, local + ".tmp")
    os.replace(local + ".tmp", local)
    return p, "ok"

ok_cnt = 0
errs = []
with ThreadPoolExecutor(max_workers=8) as ex:
    futs = {ex.submit(dl_one, p): p for p in sorted(selected)}
    for fut in as_completed(futs):
        try:
            p, st = fut.result()
            ok_cnt += 1
        except Exception as e:
            errs.append((futs[fut], str(e)))
print(f"Downloaded/verified {ok_cnt}/{len(selected)} .deb packages, errors={len(errs)}")
if errs:
    print("Errors:", errs[:10])
    raise SystemExit(1)
