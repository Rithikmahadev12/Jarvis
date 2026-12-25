"""Jarvis.exe: update the code from GitHub, then run it. Libraries live in the exe, jarvis_cat does not."""

import ctypes
import io
import json
import os
import shutil
import sys
import traceback
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

DEFAULTS = {"repo": "Rithikmahadev12/Jarvis", "branch": "main", "token": "",
            "server_url": "", "autostart": True, "url_fallbacks": []}
# launcher.json stores the address under server_url; the environment and .env use JARVIS_URL.
STORED_ALIASES = {"JARVIS_URL": "server_url"}
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JarvisApp"
CODE, PREV, SHA, BAD = HOME / "code", HOME / "code.prev", HOME / "sha.txt", HOME / "bad.txt"
RELEASE = "https://api.github.com/repos/{repo}/releases/tags/jarvis-latest"
EXE_ASSET = "Jarvis-windows.zip"
EXE_NEXT, EXE_STAMP = HOME / "exe-next", HOME / "exe-stamp.txt"
LAST_GOOD = HOME / "last-good-url.json"
FROZEN = getattr(sys, "frozen", False)


def repo_root() -> Path | None:
    """Folder holding server.js. None on a frozen build: nothing there survives an update."""
    env = os.environ.get("JARVIS_HOME")
    if env and (Path(env) / "server.js").exists():
        return Path(env)
    if not FROZEN:
        here = Path(__file__).resolve().parent
        for candidate in (here.parent, *here.parents):
            if (candidate / "server.js").exists():
                return candidate
    return None


def read_env(path: Path) -> dict:
    """KEY=VALUE lines. Comments, blanks and lines without = are skipped."""
    out: dict = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        if not key:
            continue
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def env_files() -> list:
    """The .env files this machine actually has, in precedence order."""
    files = []
    root = repo_root()
    if root is not None:
        files.append((root / ".env", "repo .env"))
    files.append((HOME / ".env", "data dir .env"))
    return [(p, label) for p, label in files if p.exists()]


def resolve_env(names) -> dict:
    """Find each name in the environment, then each .env, then launcher.json.

    Returns name -> (value, source). Nothing already in os.environ is overwritten anywhere.
    """
    found: dict = {}
    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            found[name] = (value, "the environment")
    remaining = [n for n in names if n not in found]
    for path, label in env_files():                  # repo .env first, data dir second
        if not remaining:
            break
        values = read_env(path)
        for name in list(remaining):
            value = (values.get(name) or "").strip()
            if value:
                found[name] = (value, label)
                remaining.remove(name)
    if remaining:
        try:
            stored = json.loads((HOME / "launcher.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            stored = {}
        for name in remaining:
            value = str(stored.get(STORED_ALIASES.get(name, name), "") or "").strip()
            if value:
                found[name] = (value, "launcher.json")
    return found


def load_env() -> None:
    """Put .env values into this process so the app and any server it spawns can see them."""
    for path, _label in env_files():
        for key, value in read_env(path).items():
            if value and not os.environ.get(key):
                os.environ[key] = value
    os.environ.setdefault("JARVIS_DATA", str(HOME))


def ask_url() -> str:
    try:
        import tkinter
        from tkinter import simpledialog
    except Exception:
        return ""
    try:
        root = tkinter.Tk()
        root.withdraw()
        answer = simpledialog.askstring("Jarvis", "Your Jarvis server address (the Render URL):")
        root.destroy()
    except Exception:
        return ""
    return (answer or "").strip().rstrip("/")


WRONG_HOSTS: set = set()      # answered 404 on /api/chat during this launch


def probe(url: str, timeout: float = 4.0) -> bool:
    """Does this address have /api/chat? A bad request is the cheap test: the route
    answers 400 Missing fields on a real Jarvis and 404 on anything else. /health
    alone is not enough — an old service on the same account answers it too."""
    url = (url or "").strip().rstrip("/")
    if not url:
        return False
    req = urllib.request.Request(url + "/api/chat", data=b"{}",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "jarvis-launcher"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return getattr(r, "status", 200) in (200, 400, 422)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            WRONG_HOSTS.add(url)
        return exc.code in (400, 422)
    except Exception:
        return False


def unproven(order: list) -> str:
    """Nothing answered: hold the first address that did not say 404 (it may be asleep)."""
    return next((u for u in order if u not in WRONG_HOSTS), "")


def last_good() -> str:
    """The address that answered last time. Empty when one never has."""
    try:
        return str(json.loads(LAST_GOOD.read_text(encoding="utf-8")).get("url", "") or "").strip().rstrip("/")
    except (OSError, ValueError):
        return ""


def remember(url: str) -> None:
    """Keep an address that just worked, so a blocked one is not tried first next launch."""
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        LAST_GOOD.write_text(json.dumps({"url": url.strip().rstrip("/")}), encoding="utf-8")
    except OSError:
        pass


def remote_url() -> str:
    """The deployment jarvis.config.json names, if the repo is anywhere near."""
    for folder in [repo_root(), HOME, Path.home() / "Jarvis", Path.cwd()]:
        if folder is None:
            continue
        try:
            data = json.loads((Path(folder) / "jarvis.config.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        url = str(data.get("remoteUrl") or "").strip().rstrip("/")
        if url:
            return url
    return ""


def candidates(cfg: dict) -> list:
    """Addresses worth trying, in order: last good, the configured one, then the fallbacks."""
    out: list = []
    for url in [str(cfg.get("server_url") or ""), last_good()] + list(cfg.get("url_fallbacks") or []):
        url = str(url or "").strip().rstrip("/")
        if url and url not in out:
            out.append(url)
    for url in [remote_url(), "https://jarvis-6tig.onrender.com"]:
        url = str(url or "").strip().rstrip("/")
        if url and url not in out:
            out.append(url)
    return out


def pick(cfg: dict, tries: list | None = None) -> str:
    """First address that has /api/chat. `tries` lets a later call skip what already failed."""
    for url in (tries if tries is not None else candidates(cfg)):
        if probe(url):
            remember(url)
            print(f"server address is live: {url}")
            return url
        print(f"server address did not answer: {url}")
    return ""


def settings() -> dict:
    """Environment first, then the .env files, then launcher.json. Then any fallback that answers.

    A blocked host used to be trusted forever: the exe booted, updated, and then
    sat at "brain OFFLINE" with no way forward. Every candidate is health-checked
    now, the first that answers wins, and it is remembered as last-good.
    """
    path = HOME / "launcher.json"
    cfg = dict(DEFAULTS)
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text(encoding="utf-8-sig")))
        except ValueError:
            pass
    if not isinstance(cfg.get("url_fallbacks"), list):
        cfg["url_fallbacks"] = []
    resolved = resolve_env(("JARVIS_URL",))
    if "JARVIS_URL" in resolved:
        cfg["server_url"], source = resolved["JARVIS_URL"]
        print(f"server address from {source}")
    cfg["server_url"] = str(cfg.get("server_url") or "").strip().rstrip("/")
    # Order: what was set, then launcher.json's own value, then the last one that
    # answered, then the fallbacks. Every one is health-checked, so a blocked host
    # is skipped instead of being trusted until the brain reports OFFLINE.
    order = candidates(cfg)
    if order:
        live = pick(cfg, order)
        if live:
            cfg["server_url"] = live
        else:
            cfg["server_url"] = unproven(order)
            print(f"no address answered; holding {cfg['server_url'] or 'none'} for the app to retry")
    else:
        cfg["server_url"] = ask_url()               # every source was empty
        print("server address from the dialog" if cfg["server_url"] else
              "no server address anywhere; starting with --no-server")
        cfg["server_url"] = cfg["server_url"].strip().rstrip("/")
    os.environ["JARVIS_URL"] = cfg["server_url"]    # empty is a real answer, not a missing one
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def get(url: str, token: str, accept: str = "*/*") -> bytes:
    headers = {"User-Agent": "jarvis-launcher", "Accept": accept}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
        return r.read()


def update(cfg: dict) -> None:
    """Fetch new code if the branch moved. Any failure leaves the working copy alone."""
    api = f"https://api.github.com/repos/{cfg['repo']}"
    sha = get(f"{api}/commits/{cfg['branch']}", cfg["token"], "application/vnd.github.sha").decode().strip()
    seen = [p.read_text().strip() for p in (SHA, BAD) if p.exists()]
    if sha in seen:
        return
    new = HOME / "code.new"
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(get(f"{api}/zipball/{sha}", cfg["token"]))) as z:
        for name in z.namelist():
            rel = name.split("/", 1)[-1]
            wanted = rel == "config.json" or rel.startswith("jarvis_cat/")
            if not wanted or rel.endswith("/") or ".." in rel.split("/"):
                continue
            target = new / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            data = z.read(name)
            if rel.endswith(".py"):
                compile(data, rel, "exec")          # a syntax error rejects the whole update
            target.write_bytes(data)
    if not (new / "jarvis_cat" / "wake.py").exists():
        return                                      # older code than this launcher expects
    shutil.rmtree(PREV, ignore_errors=True)
    if CODE.exists():
        CODE.rename(PREV)
    new.rename(CODE)
    SHA.write_text(sha)


def release_stamp(release: dict) -> str:
    """When the exe asset last changed. Empty when the release has no exe asset."""
    for asset in release.get("assets") or []:
        if asset.get("name") == EXE_ASSET:
            return str(asset.get("updated_at") or release.get("published_at") or "")
    return ""


def exe_is_newer(remote: str, stored: str) -> bool:
    """ISO-8601 timestamps compare as strings: 2026-12-25T... > 2026-12-24T..."""
    return bool(remote) and remote > (stored or "")


def exe_dir_in_zip(names) -> str:
    """The folder inside Jarvis-windows.zip that holds Jarvis.exe, or "" at the root."""
    for name in names:
        if name.lower().endswith("jarvis.exe"):
            return name.rsplit("/", 1)[0] if "/" in name else ""
    return ""


def extract_exe(zip_bytes: bytes, dest: Path) -> bool:
    """Unpack just the exe folder out of the release zip. False when it has no exe."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        names = z.namelist()
        root = exe_dir_in_zip(names)
        if not root and not any(n.lower().endswith("jarvis.exe") for n in names):
            return False
        prefix = (root + "/") if root else ""
        shutil.rmtree(dest, ignore_errors=True)
        for name in names:
            if not name.startswith(prefix):
                continue
            rel = name[len(prefix):]
            if not rel or rel.endswith("/") or ".." in rel.split("/"):
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
    return (dest / "Jarvis.exe").exists()


def exe_update(cfg: dict) -> bool:
    """Fetch a newer exe into exe-next. True when one is waiting to be swapped in."""
    try:
        release = json.loads(get(RELEASE.format(repo=cfg["repo"]), cfg["token"]).decode("utf-8"))
    except Exception as exc:
        print(f"exe update: no release ({exc})")
        return False
    stamp = release_stamp(release)
    if not stamp:
        return False
    stored = EXE_STAMP.read_text().strip() if EXE_STAMP.exists() else ""
    if not exe_is_newer(stamp, stored):
        return (EXE_NEXT / "Jarvis.exe").exists()
    asset = next((a for a in release.get("assets") or [] if a.get("name") == EXE_ASSET), None)
    if asset is None:
        return False
    try:
        blob = get(asset["browser_download_url"], cfg["token"], "application/octet-stream")
        if not extract_exe(blob, EXE_NEXT):
            print("exe update: the release zip had no Jarvis.exe")
            return False
    except Exception as exc:
        print(f"exe update skipped: {exc}")
        return False
    EXE_STAMP.write_text(stamp)
    print(f"exe update: {stamp} unpacked into {EXE_NEXT}")
    return True


def swap_script(current: str, nxt: str, pid: int, exe: str = "Jarvis.exe") -> str:
    """PowerShell: wait for this process to exit, replace the folder, start the new exe.

    The running exe cannot be overwritten, so it waits on the PID; the old folder
    is kept as .old until the new one is in place.
    """
    return "\r\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue",
        "while ($p -and -not $p.HasExited) { Start-Sleep -Milliseconds 200; $p.Refresh() }",
        "Start-Sleep -Milliseconds 400",
        # JarvisPixel.exe and the Jarvis.exe children run from inside this folder,
        # and a folder with a running program in it cannot be renamed.
        "Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith("
        f"'{current}\\', [StringComparison]::OrdinalIgnoreCase) }} | "
        "Stop-Process -Force -ErrorAction SilentlyContinue",
        "Start-Sleep -Milliseconds 800",
        "try {",
        f"  if (Test-Path '{current}.old') {{ Remove-Item -Recurse -Force '{current}.old' }}",
        f"  Move-Item -LiteralPath '{current}' -Destination '{current}.old'",
        f"  Move-Item -LiteralPath '{nxt}' -Destination '{current}'",
        "} catch {",
        f"  if (-not (Test-Path '{current}') -and (Test-Path '{current}.old')) "
        f"{{ Move-Item -LiteralPath '{current}.old' -Destination '{current}' }}",
        "  Add-Content -Path (Join-Path $PSScriptRoot 'swap.log') -Value \"$(Get-Date -Format s) swap failed: $_\"",
        # drop the waiting copy, or the restarted old exe would try again forever
        f"  Remove-Item -Recurse -Force '{nxt}' -ErrorAction SilentlyContinue",
        "}",
        f"Start-Process -FilePath (Join-Path '{current}' '{exe}')",
        f"Remove-Item -Recurse -Force '{current}.old' -ErrorAction SilentlyContinue",
    ])


def spawn_swap() -> bool:
    """Run that helper detached, so this process can exit straight after."""
    if not FROZEN or sys.platform != "win32":
        return False
    current = Path(sys.executable).resolve().parent
    if not (EXE_NEXT / "Jarvis.exe").exists():
        return False
    if current in EXE_NEXT.resolve().parents:
        # moving the app folder would take the download (and the data) with it
        print(f"exe swap refused: {EXE_NEXT} is inside the app folder {current}. "
              "Move Jarvis.exe and _internal into their own folder.")
        return False
    try:
        script = HOME / "swap.ps1"
        script.write_text(swap_script(str(current), str(EXE_NEXT), os.getpid()), encoding="utf-8")
        flags = 0x08000000 | 0x00000008          # CREATE_NO_WINDOW | DETACHED_PROCESS
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-WindowStyle", "Hidden", "-File", str(script)],
                         creationflags=flags, close_fds=True)
        return True
    except Exception as exc:
        print(f"exe swap not started: {exc}")
        return False


def seed() -> None:
    """First run: use the copy packed into the exe. Never overwrite anything already here."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    src = base / "seed" if FROZEN else base
    if not (CODE / "jarvis_cat").exists():
        shutil.copytree(src / "jarvis_cat", CODE / "jarvis_cat", dirs_exist_ok=True)
        if (src / "config.json").exists():
            shutil.copy(src / "config.json", CODE / "config.json")
    for name in ("launcher.json", ".env.example"):
        if (src / name).exists() and not (HOME / name).exists():
            shutil.copy(src / name, HOME / name)


def autostart(on: bool) -> None:
    if sys.platform != "win32" or not FROZEN:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                        0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, "Jarvis", 0, winreg.REG_SZ, f'"{sys.executable}"')
        else:
            try:
                winreg.DeleteValue(key, "Jarvis")
            except FileNotFoundError:
                pass


def only_one(wait: bool) -> bool:
    if sys.platform != "win32":
        return True
    import time
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for _ in range(40 if wait else 1):
        handle = k.CreateMutexW(None, False, "JarvisAppSingleton")
        if ctypes.get_last_error() != 183:          # 183 = already exists
            return True
        k.CloseHandle(ctypes.c_void_p(handle))
        time.sleep(0.5)
    return False


def notch_child() -> int:
    """Jarvis.exe --notch-child: run only the island, as a second process.

    NotchHost spawns this, so it must skip the singleton mutex (the parent holds
    it) and must not reopen jarvis.log, which the parent already has open.
    """
    HOME.mkdir(parents=True, exist_ok=True)
    load_env()
    if not (CODE / "jarvis_cat").exists():
        seed()
    sys.path.insert(0, str(CODE))
    if sys.stdout is None:                          # no console and no pipe: stay quiet
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    try:
        from jarvis_cat.notch import main as run_island
        return run_island()
    except Exception:
        traceback.print_exc()
        return 1


def textbar_child() -> int:
    """Jarvis.exe --textbar-child: run only the text bar, as a second process."""
    HOME.mkdir(parents=True, exist_ok=True)
    load_env()
    if not (CODE / "jarvis_cat").exists():
        seed()
    sys.path.insert(0, str(CODE))
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    try:
        from jarvis_cat.textbar import main as run_bar
        return run_bar()
    except Exception:
        traceback.print_exc()
        return 1


def main() -> int:
    if "--notch-child" in sys.argv:
        return notch_child()
    if "--textbar-child" in sys.argv:
        return textbar_child()
    if not only_one("--restarted" in sys.argv):
        return 0
    HOME.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or FROZEN:                # no console window, so log to a file
        sys.stdout = sys.stderr = open(HOME / "jarvis.log", "w", encoding="utf-8", buffering=1)
    load_env()
    cfg = settings()
    autostart(bool(cfg["autostart"]))
    seed()
    try:
        update(cfg)
    except Exception as exc:
        print(f"update skipped: {exc}")
    if "--restarted" in sys.argv and FROZEN:
        try:
            if exe_update(cfg) and spawn_swap():
                print("restarting into the new exe")
                return 0
        except Exception as exc:
            print(f"exe update skipped: {exc}")
    pending = False
    if FROZEN:
        try:
            pending = exe_update(cfg)
        except Exception as exc:
            print(f"exe update skipped: {exc}")
    if FROZEN:
        os.environ["JARVIS_LAUNCHER"] = sys.executable
    sys.path.insert(0, str(CODE))
    if cfg["server_url"] and not probe(cfg["server_url"]):
        rest = [u for u in candidates(cfg) if u != cfg["server_url"]]
        held = cfg["server_url"]                 # it died between settings() and here
        cfg["server_url"] = pick(cfg, rest) or unproven([held] + rest)
    if cfg["server_url"]:
        args = ["--no-server", "--url", cfg["server_url"]]
    elif (repo_root() or CODE) and ((repo_root() or CODE) / "server.js").exists():
        args = []                                   # no address, but there is a local server to spawn
    else:
        args = ["--no-server"]                      # no address and no server.js: don't pretend
    try:
        from jarvis_cat.app import main as run
        code = run(args)
    except Exception:
        traceback.print_exc()
        if PREV.exists():                           # bad update: roll back, and do not fetch it again
            if SHA.exists():
                SHA.replace(BAD)
            shutil.rmtree(CODE, ignore_errors=True)
            PREV.rename(CODE)
        code = 1
    if pending:
        spawn_swap()                                # a fresh exe waits to be swapped in
    return code


if __name__ == "__main__":
    sys.exit(main())
