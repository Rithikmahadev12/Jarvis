"""Who am I, and who else is polling -- registered in a bucket, not a database.

The WhatsApp poll API answers a duplicate poll with 409 and a body that names
nobody (code, type, fbtrace_id).  So the peer is found in our own register:
every poller PUTs a small JSON object into the bucket every 30 seconds, and
whoever gets the 409 lists that prefix, reads the objects and says who is
still alive and from where.

Any S3-compatible store works -- Tigris, Backblaze B2, Cloudflare R2, MinIO --
using whatever names the .env already has.  No SDK: SigV4 is signed here with
hashlib and hmac, so there is nothing to pip install.

    python poller_identity.py --show       what it found (masked)
    python poller_identity.py --beat       write one heartbeat now
    python poller_identity.py --peers      list everyone alive in the register
    python poller_identity.py --prune      drop register rows older than a day
    python poller_identity.py --selftest   signing vector + env scan

Wiring into the poller -- three lines:

    from poller_identity import boot_line, beat, report_conflict
    log.info(boot_line())                      # once, at start
    beat()                                     # top of each poll iteration
    for line in report_conflict(str(exc)):     # where the 409 is caught
        log.warning(line)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import re
import socket
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

SESSION = uuid.uuid4().hex[:8]
BOOT = time.monotonic()
BEAT_EVERY = 30.0
PREFIX = "jarvis/pollers/"
CONFLICTS = "conflicts/"
_last_beat = 0.0
_ip = None

ENDPOINT_NAMES = (
    "AWS_ENDPOINT_URL_S3", "AWS_ENDPOINT_URL", "TIGRIS_ENDPOINT_URL", "TIGRIS_ENDPOINT",
    "S3_ENDPOINT_URL", "S3_ENDPOINT", "B2B_ENDPOINT", "B2_ENDPOINT", "ENDPOINT_URL",
)
ACCESS_NAMES = (
    "AWS_ACCESS_KEY_ID", "TIGRIS_ACCESS_KEY_ID", "TIGRIS_STORAGE_ACCESS_KEY_ID",
    "B2B_KEY_ID", "B2B_ID", "B2_KEY_ID", "B2_APPLICATION_KEY_ID",
    "S3_ACCESS_KEY_ID", "S3_ACCESS_KEY", "ACCESS_KEY_ID",
)
SECRET_NAMES = (
    "AWS_SECRET_ACCESS_KEY", "TIGRIS_SECRET_ACCESS_KEY", "TIGRIS_STORAGE_SECRET_ACCESS_KEY",
    "B2B_SECRET_KEY", "B2B_KEY", "B2B_SECRET", "B2_APP_KEY", "B2_APPLICATION_KEY",
    "S3_SECRET_ACCESS_KEY", "S3_SECRET_KEY", "SECRET_ACCESS_KEY",
)
BUCKET_NAMES = (
    "BUCKET_NAME", "TIGRIS_BUCKET_NAME", "TIGRIS_STORAGE_BUCKET", "B2B_BUCKET",
    "B2_BUCKET_NAME", "S3_BUCKET", "S3_BUCKET_NAME", "BUCKET",
)
REGION_NAMES = ("AWS_REGION", "AWS_DEFAULT_REGION", "TIGRIS_REGION", "B2B_REGION", "S3_REGION")


# ---------------------------------------------------------------- env

def _env_file():
    out = {}
    here = os.path.abspath(os.getcwd())
    for d in (here, os.path.dirname(here)):
        p = os.path.join(d, ".env")
        if not os.path.isfile(p):
            continue
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    if line.lower().startswith("export "):
                        line = line[7:]
                    k, v = line.split("=", 1)
                    out.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except OSError:
            pass
    return out


def env():
    e = _env_file()
    e.update(os.environ)
    return e


def _pick(e, names):
    for n in names:
        v = e.get(n)
        if v:
            return str(v).strip()
    return ""


def _scan(e, *needles):
    for k, v in e.items():
        if not v:
            continue
        ku = k.upper()
        if all(n in ku for n in needles):
            return str(v).strip()
    return ""


def _guess(e):
    """Last resort: read odd names by shape, not by a list.

    _ID / KEY_ID -> access, SECRET / *_KEY -> secret.  Whatever it picks is
    printed by --show, so a wrong pick is visible rather than silent.
    """
    access = secret = ""
    for k, v in e.items():
        if not v:
            continue
        ku = k.upper()
        if any(x in ku for x in ("ENDPOINT", "BUCKET", "REGION", "PREFIX")):
            continue
        if "SECRET" in ku:
            secret = secret or str(v).strip()
        elif "ACCESS" in ku:
            access = access or str(v).strip()
        elif ku.endswith("_ID") or "KEY_ID" in ku or "KEYID" in ku:
            access = access or str(v).strip()
        elif ku.endswith("_KEY") or ku.endswith("APIKEY"):
            secret = secret or str(v).strip()
    return access, secret


def cfg(e=None):
    e = env() if e is None else dict(e)
    endpoint = _pick(e, ENDPOINT_NAMES) or _scan(e, "ENDPOINT")
    bucket = _pick(e, BUCKET_NAMES) or _scan(e, "BUCKET")
    ga, gs = _guess(e)
    access = _pick(e, ACCESS_NAMES) or ga or _scan(e, "ACCESS", "KEY")
    secret = _pick(e, SECRET_NAMES) or gs or _scan(e, "SECRET")
    region = _pick(e, REGION_NAMES)
    if endpoint and "://" not in endpoint:
        endpoint = "https://" + endpoint
    endpoint = endpoint.rstrip("/")
    if not region:
        if "tigris" in endpoint or "t3.storage.dev" in endpoint:
            region = "auto"
        elif "backblazeb2" in endpoint:
            m = re.search(r"s3\.([a-z0-9-]+)\.backblazeb2\.com", endpoint)
            region = m.group(1) if m else "us-west-004"
        else:
            region = "auto"
    prefix = e.get("POLLER_PREFIX") or PREFIX
    if not prefix.endswith("/"):
        prefix += "/"
    return {"endpoint": endpoint, "bucket": bucket, "access": access,
            "secret": secret, "region": region, "prefix": prefix}


# ---------------------------------------------------------------- sigv4

def _enc(s):
    return quote(str(s), safe="-_.~")


def _canon_query(pairs):
    enc = [(_enc(k), _enc(v)) for k, v in (pairs or [])]
    enc.sort()
    return "&".join(f"{k}={v}" for k, v in enc)


def _sign_key(secret, datestamp, region, service):
    k = hmac.new(("AWS4" + secret).encode(), datestamp.encode(), hashlib.sha256).digest()
    k = hmac.new(k, region.encode(), hashlib.sha256).digest()
    k = hmac.new(k, service.encode(), hashlib.sha256).digest()
    return hmac.new(k, b"aws4_request", hashlib.sha256).digest()


def _sign(method, uri, query, headers, payload_hash, region, service,
          access, secret, amzdate):
    datestamp = amzdate[:8]
    hs = {k.lower(): " ".join(str(v).strip().split()) for k, v in headers.items()}
    signed = ";".join(sorted(hs))
    canon_headers = "".join(f"{k}:{hs[k]}\n" for k in sorted(hs))
    canon = "\n".join([method, uri, _canon_query(query), canon_headers, signed, payload_hash])
    scope = f"{datestamp}/{region}/{service}/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", amzdate, scope,
                     hashlib.sha256(canon.encode("utf-8")).hexdigest()])
    sig = hmac.new(_sign_key(secret, datestamp, region, service),
                   sts.encode("utf-8"), hashlib.sha256).hexdigest()
    return (f"AWS4-HMAC-SHA256 Credential={access}/{scope}, "
            f"SignedHeaders={signed}, Signature={sig}")


def _call(method, key="", query=None, body=b"", c=None):
    c = c or cfg()
    if not (c["endpoint"] and c["bucket"] and c["access"] and c["secret"]):
        raise RuntimeError("no bucket configured -- run: python poller_identity.py --show")
    host = urlparse(c["endpoint"]).netloc
    path = "/" + _enc(c["bucket"]) + (("/" + "/".join(_enc(p) for p in key.split("/"))) if key else "")
    payload = body if isinstance(body, (bytes, bytearray)) else str(body).encode("utf-8")
    ph = hashlib.sha256(payload).hexdigest()
    amzdate = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = {"host": host, "x-amz-content-sha256": ph, "x-amz-date": amzdate}
    if method in ("PUT", "POST"):
        headers["content-type"] = "application/json"
    auth = _sign(method, path, query, headers, ph, c["region"], "s3",
                 c["access"], c["secret"], amzdate)
    url = c["endpoint"] + path
    qs = _canon_query(query)
    if qs:
        url += "?" + qs
    req = Request(url, data=payload if method in ("PUT", "POST") else None, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    req.add_header("Authorization", auth)
    with urlopen(req, timeout=8) as r:
        return r.read()


def _keys(prefix):
    raw = _call("GET", query=[("list-type", "2"), ("prefix", prefix)])
    return re.findall(r"<Key>([^<]+)</Key>", raw.decode("utf-8", "replace"))


# ---------------------------------------------------------------- identity

def _lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return "unknown"


def egress_ip():
    global _ip
    if _ip:
        return _ip
    ip = ""
    for url in ("https://api.ipify.org", "https://ifconfig.co/ip"):
        try:
            with urlopen(url, timeout=3) as r:
                ip = r.read().decode().strip()
            if ip:
                break
        except Exception:
            continue
    _ip = ip or "unknown"
    return _ip


def role():
    if os.environ.get("RENDER"):
        return "render"
    return "local-pc" if platform.system() == "Windows" else "other"


def identity():
    return {
        "session": SESSION,
        "role": role(),
        "machine": socket.gethostname(),
        "instance": os.environ.get("RENDER_INSTANCE_ID", ""),
        "service": os.environ.get("RENDER_SERVICE_NAME", ""),
        "pid": os.getpid(),
        "ip": egress_ip(),
        "lan_ip": _lan_ip(),
        "commit": os.environ.get("RENDER_GIT_COMMIT", ""),
        "region": os.environ.get("RENDER_REGION", ""),
        "up_s": int(time.monotonic() - BOOT),
        "last_seen": time.time(),
        "last_seen_iso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def boot_line():
    i = identity()
    return ("[WA-POLLER] ident session=%s role=%s machine=%s ip=%s lan=%s pid=%s "
            "service=%s region=%s" % (i["session"], i["role"], i["machine"], i["ip"],
                                      i["lan_ip"], i["pid"], i["service"] or "-",
                                      i["region"] or "-"))


def beat(force=False):
    global _last_beat
    now = time.monotonic()
    if not force and now - _last_beat < BEAT_EVERY:
        return
    _last_beat = now
    try:
        c = cfg()
        _call("PUT", c["prefix"] + SESSION + ".json",
              body=json.dumps(identity()).encode("utf-8"), c=c)
    except Exception:
        pass


def locate(max_age=600):
    c = cfg()
    now = time.time()
    out = []
    try:
        keys = _keys(c["prefix"])
    except Exception:
        return []
    for k in keys:
        if k.endswith("/") or k.endswith(SESSION + ".json") or "/conflicts/" in k:
            continue
        try:
            row = json.loads(_call("GET", k, c=c).decode("utf-8", "replace"))
        except Exception:
            continue
        age = now - float(row.get("last_seen") or 0)
        if age <= max_age:
            out.append((row, age))
    out.sort(key=lambda p: p[1])
    return out


def _geo(ip):
    if not ip or str(ip).startswith(("10.", "192.168.", "172.", "127.")) or ip == "unknown":
        return ""
    try:
        with urlopen("http://ip-api.com/json/%s?fields=city,countryCode,isp" % ip, timeout=4) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        return ", ".join(x for x in (d.get("city"), d.get("countryCode"), d.get("isp")) if x)
    except Exception:
        return ""


def peer_line(row, age):
    where = _geo(row.get("ip"))
    tail = " (%s)" % where if where else ""
    return ("[WA-POLLER] peer session=%s role=%s machine=%s ip=%s%s pid=%s service=%s "
            "commit=%s up=%ss last=%ss ago" % (row.get("session"), row.get("role"),
                                               row.get("machine"), row.get("ip"), tail,
                                               row.get("pid"), row.get("service") or "-",
                                               row.get("commit") or "-", row.get("up_s"),
                                               int(age)))


def verdict(peers, me):
    roles = {r.get("role") for r, _ in peers}
    if not peers:
        return ("[WA-POLLER] no living peer in the register -- a poller that cannot write "
                "heartbeats (local run without the bucket env vars, or a pre-deploy instance "
                "draining). Check your PC first.")
    if me == "render" and "local-pc" in roles:
        return "[WA-POLLER] verdict: the duplicate is YOUR PC -- quit the tray / exe poller."
    if me == "local-pc" and "render" in roles:
        return "[WA-POLLER] verdict: the duplicate is the Render service -- the local poller must not poll."
    if me == "render":
        svc = ", ".join(sorted({r.get("service") or "?" for r, _ in peers if r.get("role") == "render"}))
        return "[WA-POLLER] verdict: a SECOND Render instance is polling: %s -- strip WA_* from it." % svc
    if me == "local-pc":
        pids = ", ".join(str(r.get("pid")) for r, _ in peers if r.get("role") == "local-pc")
        return "[WA-POLLER] verdict: another local process is polling (pid %s) -- kill it." % pids
    return "[WA-POLLER] verdict: another instance of this same service -- two replicas on one key."


def report_conflict(detail=""):
    """Call on 409.  Returns the lines to log."""
    me = role()
    try:
        peers = locate()
    except Exception:
        peers = []
    lines = [peer_line(r, a) for r, a in peers] + [verdict(peers, me)]
    try:
        c = cfg()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        _call("PUT", c["prefix"] + CONFLICTS + stamp + "-" + SESSION + ".json",
              body=json.dumps({"reporter": SESSION, "role": me, "detail": str(detail)[:400],
                               "peers": [r for r, _ in peers]}).encode("utf-8"), c=c)
    except Exception:
        pass
    return lines


def prune(max_age=86400):
    c = cfg()
    now = time.time()
    n = 0
    try:
        keys = _keys(c["prefix"])
    except Exception:
        return 0
    for k in keys:
        if k.endswith("/"):
            continue
        try:
            row = json.loads(_call("GET", k, c=c).decode("utf-8", "replace"))
            age = now - float(row.get("last_seen") or 0)
        except Exception:
            continue
        if age > max_age:
            try:
                _call("DELETE", k, c=c)
                n += 1
            except Exception:
                pass
    return n


# ---------------------------------------------------------------- cli

def show():
    c = cfg()

    def mask(v, keep=4):
        if not v:
            return "(missing)"
        return v if len(v) <= keep * 2 else "%s...%s (len %d)" % (v[:keep], v[-keep:], len(v))

    print("endpoint :", c["endpoint"] or "(missing)")
    print("bucket   :", c["bucket"] or "(missing)")
    print("region   :", c["region"])
    print("access   :", mask(c["access"]))
    print("secret   :", mask(c["secret"]))
    print("prefix   :", c["prefix"])
    print("role     :", role())
    print("session  :", SESSION)


def selftest():
    ok = True
    empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    sig = _sign("GET", "/test.txt", [],
                {"host": "examplebucket.s3.amazonaws.com", "range": "bytes=0-9",
                 "x-amz-content-sha256": empty, "x-amz-date": "20130524T000000Z"},
                empty, "us-east-1", "s3", "AKIAIOSFODNN7EXAMPLE",
                "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "20130524T000000Z")
    want = "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    hit = want in sig
    print(("PASS" if hit else "FAIL"), "sigv4 matches the AWS S3 get-object vector")
    ok = ok and hit

    q = _canon_query([("list-type", "2"), ("prefix", "jarvis/pollers/")])
    hit = q == "list-type=2&prefix=jarvis%2Fpollers%2F"
    print(("PASS" if hit else "FAIL"), "canonical query:", q)
    ok = ok and hit

    fake = {"SOMETHING_B2B_ID": "004deadbeef", "SOMETHING_B2B_KEY": "K004secret",
            "SOME_BUCKET_NAME": "jarvis-mem",
            "SOME_ENDPOINT": "https://s3.us-west-004.backblazeb2.com"}
    c = cfg(fake)
    hit = (c["bucket"] == "jarvis-mem" and c["access"] == "004deadbeef"
           and c["secret"] == "K004secret" and c["region"] == "us-west-004"
           and c["endpoint"].startswith("https://"))
    print(("PASS" if hit else "FAIL"), "env scan picks odd names:", c["bucket"], c["region"])
    ok = ok and hit

    fake2 = {"AWS_ACCESS_KEY_ID": "tid_x", "AWS_SECRET_ACCESS_KEY": "tsec_y",
             "BUCKET_NAME": "b", "AWS_ENDPOINT_URL_S3": "https://fly.storage.tigris.dev"}
    c2 = cfg(fake2)
    hit = c2["region"] == "auto"
    print(("PASS" if hit else "FAIL"), "tigris endpoint implies region auto")
    ok = ok and hit
    return ok


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "--show"
    if cmd == "--selftest":
        return 0 if selftest() else 1
    if cmd == "--show":
        show()
        return 0
    if cmd == "--beat":
        beat(force=True)
        print("heartbeat written for session", SESSION)
        return 0
    if cmd == "--peers":
        rows = locate()
        if not rows:
            print("register empty (or no credentials)")
            return 0
        for r, a in rows:
            print(peer_line(r, a))
        return 0
    if cmd == "--prune":
        print("pruned", prune(), "stale rows")
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv if "sys" in dir() else __import__("sys").argv))
