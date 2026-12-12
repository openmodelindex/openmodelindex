#!/bin/sh
# Health check and diagnostics for one OMI node. Read-only; safe to run any time, as root
# or as the omi user. Prints one line per check and exits 0 (all OK), 1 (warnings) or
# 2 (failures), so it can drive cron mail, a monitoring agent or a shell prompt.
#
#   healthcheck.sh [--home DIR] [--url https://DOMAIN] [--backup-dir DIR]
#                  [--cacert FILE] [--max-sync-age SECONDS] [--max-backup-age HOURS]
#                  [--no-systemd] [--no-public] [--json]
#
# Defaults come from /etc/default/omi when present (OMI_HOME, OMI_DOMAIN, OMI_BACKUP_DIR).
#
# Checks:
#   services      systemd units omi-relay, omi-sync, omi-web, caddy, omi-backup.timer
#   relay         `omi status --json`: relay running, local NIP-11, event count
#   public-nip11  HTTPS NIP-11 through the proxy, with full certificate verification
#   public-tls    certificate time left (warn below 1/4 of its lifetime, fail below 1/8;
#                 renewal normally happens at 1/3)
#   public-ws     WebSocket upgrade through the proxy answers 101
#   public-web    search page answers 200
#   peer <url>    last sync result and time of last success for every configured peer
#   disk          free space where the node's database lives
#   backups       age and integrity of the newest snapshot manifest
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
[ -r /etc/default/omi ] && . /etc/default/omi
export OMI_HC_PREFIX="${OMI_PREFIX:-$(dirname "$HERE")}"
export OMI_HOME="${OMI_HOME:-/var/lib/omi/node}"
export OMI_DOMAIN="${OMI_DOMAIN:-}"
export OMI_BACKUP_DIR="${OMI_BACKUP_DIR:-/var/lib/omi/backups}"
exec python3 -I -c '
import argparse, json, os, shutil, socket, ssl, subprocess, sys, time, base64, urllib.request

ap = argparse.ArgumentParser(prog="healthcheck.sh")
ap.add_argument("--home", default=os.environ["OMI_HOME"])
ap.add_argument("--url", default=("https://" + os.environ["OMI_DOMAIN"]) if os.environ["OMI_DOMAIN"] else "")
ap.add_argument("--backup-dir", default=os.environ["OMI_BACKUP_DIR"])
ap.add_argument("--cacert", help="trust this CA file for the public checks (test networks)")
ap.add_argument("--max-sync-age", type=int, default=6 * 3600)
ap.add_argument("--max-backup-age", type=float, default=30)
ap.add_argument("--no-systemd", action="store_true")
ap.add_argument("--no-public", action="store_true")
ap.add_argument("--json", action="store_true")
ap.add_argument("--omi", default=os.path.join(os.environ["OMI_HC_PREFIX"], "bin", "omi"))
a = ap.parse_args(sys.argv[1:])

results = []
def rec(level, name, detail):
    results.append({"level": level, "check": name, "detail": detail})

def omi_cmd():
    if os.access(a.omi, os.X_OK):
        return a.omi
    return shutil.which("omi") or a.omi

# services
if not a.no_systemd and shutil.which("systemctl"):
    for unit, required in (("omi-relay", True), ("omi-sync", True), ("caddy", False), ("omi-web", False), ("omi-backup.timer", True)):
        r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True)
        state = r.stdout.strip() or r.stderr.strip()
        if state == "active":
            rec("OK", "service " + unit, "active")
        else:
            rec("FAIL" if required else "WARN", "service " + unit, state)

# relay and peers
status = None
try:
    cmd = [omi_cmd(), "--home", a.home, "status", "--json"]
    if os.geteuid() == 0:
        # Never run node tools as root on the node home (root-owned LMDB lock files would
        # break the services, and the home is controlled by the omi user).
        cmd = ["runuser", "-u", os.environ.get("OMI_USER") or "omi", "--"] + cmd
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd="/")
    status = json.loads(r.stdout) if r.returncode == 0 else None
    if status is None:
        rec("FAIL", "relay", "omi status failed: " + (r.stderr.strip() or "exit %d" % r.returncode))
except Exception as e:
    rec("FAIL", "relay", "omi status failed: %s" % e)
if status:
    if not status.get("running"):
        rec("FAIL", "relay", "relay not running (%s)" % status.get("relay"))
    elif "nip11" not in status:
        rec("FAIL", "relay", "relay running but NIP-11 failed: %s" % status.get("nip11_error"))
    else:
        rec("OK", "relay", "%s running, %s events, name %r" % (status["relay"], status.get("events"), status["nip11"].get("name")))
    now = time.time()
    if not status.get("peers"):
        rec("WARN", "peers", "no peers configured")
    for url, st in sorted(status.get("peers", {}).items()):
        last, ok_at = st.get("last_status"), st.get("last_success")
        age = now - ok_at if ok_at else None
        detail = "last %s%s; last success %s" % (last, (" (" + st["last_error"] + ")") if st.get("last_error") else "",
                                                 ("%d s ago" % age) if age is not None else "never")
        if age is None or age > a.max_sync_age:
            rec("FAIL", "peer " + url, detail)
        elif last in ("complete", "complete-with-policy-differences"):
            rec("OK", "peer " + url, detail)
        else:
            rec("WARN", "peer " + url, detail)

# public endpoint through the proxy
if a.url and not a.no_public:
    from urllib.parse import urlsplit
    u = urlsplit(a.url)
    host, port = u.hostname, u.port or 443
    ctx = ssl.create_default_context(cafile=a.cacert) if a.cacert else ssl.create_default_context()
    try:
        req = urllib.request.Request(a.url.rstrip("/") + "/", headers={"Accept": "application/nostr+json"})
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            info = json.loads(resp.read(65536).decode("utf-8"))
        nips = info.get("supported_nips") or []
        if 77 in nips:
            rec("OK", "public-nip11", "%s name %r, nips %s" % (a.url, info.get("name"), nips))
        else:
            rec("FAIL", "public-nip11", "NIP-11 answered but does not list NIP-77 (nips %s)" % nips)
    except Exception as e:
        rec("FAIL", "public-nip11", "%s: %s" % (a.url, e))
    try:
        with socket.create_connection((host, port), timeout=10) as raw:
            with ctx.wrap_socket(raw, server_hostname=host) as s:
                cert = s.getpeercert()
                end, start = ssl.cert_time_to_seconds(cert["notAfter"]), ssl.cert_time_to_seconds(cert["notBefore"])
                left, life = end - time.time(), max(1, end - start)
                # Caddy and certbot renew when a third of the lifetime remains (30 of 90 days for
                # a 90-day public certificate, 4 of 12 hours for an internal CA), so judge relative to lifetime.
                lvl = "OK" if left >= life / 4 else ("WARN" if left >= life / 8 else "FAIL")
                rec(lvl, "public-tls", "certificate valid for %.1f more days of %.1f (until %s)" % (left / 86400, life / 86400, cert["notAfter"]))
                key = base64.b64encode(os.urandom(16)).decode()
                s.sendall(("GET / HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (u.netloc, key)).encode())
                line = s.recv(4096).split(b"\r\n", 1)[0].decode("latin-1")
                rec("OK" if " 101 " in line + " " else "FAIL", "public-ws", line or "no answer")
    except Exception as e:
        rec("FAIL", "public-tls", "%s: %s" % (a.url, e))
    try:
        with urllib.request.urlopen(urllib.request.Request(a.url.rstrip("/") + "/", headers={"Accept": "text/html"}), timeout=10, context=ctx) as resp:
            rec("OK", "public-web", "search page HTTP %d" % resp.status)
    except urllib.error.HTTPError as e:
        rec("WARN", "public-web", "search page HTTP %d" % e.code)
    except Exception as e:
        rec("WARN", "public-web", str(e))

# disk
try:
    du = shutil.disk_usage(a.home)
    free_gb, pct = du.free / 1e9, 100.0 * du.free / du.total
    db = 0
    for root, _, files in os.walk(os.path.join(a.home, "db")):
        db += sum(os.path.getsize(os.path.join(root, f)) for f in files)
    detail = "%.1f GB free (%.0f%%), database %.0f MB" % (free_gb, pct, db / 1e6)
    rec("FAIL" if free_gb < 1 or pct < 5 else ("WARN" if free_gb < 5 or pct < 15 else "OK"), "disk", detail)
except Exception as e:
    rec("WARN", "disk", str(e))

# backups
try:
    mans = sorted(f for f in os.listdir(a.backup_dir) if f.startswith("omi-snapshot-") and f.endswith(".manifest.json"))
except OSError as e:
    mans = None
    rec("FAIL", "backups", "cannot read %s: %s" % (a.backup_dir, e))
if mans == []:
    rec("FAIL", "backups", "no snapshots in %s" % a.backup_dir)
elif mans:
    newest = os.path.join(a.backup_dir, mans[-1])
    age_h = (time.time() - os.path.getmtime(newest)) / 3600
    try:
        m = json.load(open(newest))
        snap = os.path.join(a.backup_dir, (m.get("compressed") or {}).get("file") or m["file"])
        ok = os.path.getsize(snap) > 0
        detail = "newest %s, %.1f h old, %d events, %d snapshots kept" % (mans[-1], age_h, m["events"], len(mans))
    except Exception as e:
        ok, detail = False, "newest manifest %s unreadable or snapshot missing: %s" % (mans[-1], e)
    rec("FAIL" if not ok or age_h > 72 else ("WARN" if age_h > a.max_backup_age else "OK"), "backups", detail)

worst = 2 if any(r["level"] == "FAIL" for r in results) else (1 if any(r["level"] == "WARN" for r in results) else 0)
if a.json:
    print(json.dumps({"status": ["ok", "warn", "fail"][worst], "checked_at": int(time.time()), "results": results}, indent=1))
else:
    for r in results:
        print("%-4s %-14s %s" % (r["level"], r["check"], r["detail"]))
sys.exit(worst)
' "$@"
