import hashlib
import urllib.error

import pytest

from jarvis_cat import snow

EXE_BYTES = b"MZ" + b"\0" * 300_000
EXE_HASH = hashlib.sha256(EXE_BYTES).hexdigest()


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(snow, "_downloading", False)
    monkeypatch.setattr(snow, "_cancel", False)
    monkeypatch.setattr(snow, "_last_error", None)
    monkeypatch.setattr(snow, "_proc", None)


def fetcher(files):
    def fetch(url):
        name = url.rsplit("/", 1)[1]
        if name not in files:
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        return files[name]
    return fetch


def test_release_url_points_at_the_snowy_latest_release():
    assert snow.release_url("snowystarr.exe", "me/Jarvis") == \
        "https://github.com/me/Jarvis/releases/download/snowy-latest/snowystarr.exe"


def test_repo_name_reads_config_and_rejects_junk(monkeypatch, tmp_path):
    cfg = tmp_path / "c.json"
    monkeypatch.setattr(snow, "CONFIG_PATH", cfg)
    assert snow.repo_name() == snow.DEFAULT_REPO
    cfg.write_text('{"snow": {"repo": "a/b"}}')
    assert snow.repo_name() == "a/b"
    cfg.write_text('{"snow": {"repo": "https://evil.example/x"}}')
    assert snow.repo_name() == snow.DEFAULT_REPO


def test_download_saves_a_checked_exe(tmp_path):
    target = tmp_path / "snowystarr.exe"
    files = {"snowystarr.exe": EXE_BYTES, "snowystarr.exe.sha256": EXE_HASH.encode()}
    assert snow.download(fetcher(files), target) is None
    assert target.read_bytes() == EXE_BYTES
    assert not target.with_suffix(".part").exists()


def test_download_rejects_a_bad_checksum(tmp_path):
    target = tmp_path / "snowystarr.exe"
    files = {"snowystarr.exe": EXE_BYTES, "snowystarr.exe.sha256": b"0" * 64}
    assert "checksum" in snow.download(fetcher(files), target)
    assert not target.exists()


def test_download_rejects_something_that_is_not_an_exe(tmp_path):
    html = b"<html>" + b"x" * 300_000
    files = {"snowystarr.exe": html, "snowystarr.exe.sha256": hashlib.sha256(html).hexdigest().encode()}
    assert "Windows program" in snow.download(fetcher(files), tmp_path / "snowystarr.exe")


def test_download_says_to_run_the_workflow_when_nothing_is_published(tmp_path):
    msg = snow.download(fetcher({}), tmp_path / "snowystarr.exe")
    assert "workflow" in msg


def test_download_reports_network_failure(tmp_path):
    def offline(url):
        raise urllib.error.URLError("no network")
    assert "couldn't reach GitHub" in snow.download(offline, tmp_path / "snowystarr.exe")


def test_not_windows_start_and_stop_say_so(monkeypatch):
    monkeypatch.setattr(snow, "_windows", lambda: False)
    assert snow.start() == (False, "Snowy Desktop only runs on Windows")
    assert snow.stop() == (False, "Snowy Desktop only runs on Windows")
    assert snow.is_running() is False


def test_start_when_already_running(monkeypatch):
    monkeypatch.setattr(snow, "_windows", lambda: True)
    monkeypatch.setattr(snow, "is_running", lambda: True)
    assert snow.start() == (True, "The snow is already falling")


def test_start_uses_the_saved_exe(monkeypatch, tmp_path):
    exe = tmp_path / "snowystarr.exe"
    exe.write_bytes(b"x")
    launched = []
    monkeypatch.setattr(snow, "_windows", lambda: True)
    monkeypatch.setattr(snow, "is_running", lambda: False)
    monkeypatch.setattr(snow, "exe_path", lambda: exe)
    monkeypatch.setattr(snow, "_launch", lambda path: launched.append(path) or (True, "Let it snow"))
    assert snow.start() == (True, "Let it snow")
    assert launched == [exe]


def test_start_downloads_in_the_background_once(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(snow, "_windows", lambda: True)
    monkeypatch.setattr(snow, "is_running", lambda: False)
    monkeypatch.setattr(snow, "exe_path", lambda: tmp_path / "missing.exe")
    monkeypatch.setattr(snow.threading, "Thread", lambda **kw: type(
        "T", (), {"start": lambda self: started.append(kw["name"])})())
    ok, msg = snow.start()
    assert ok is True and "Getting the snow" in msg and started == ["snow-download"]
    ok, msg = snow.start()
    assert ok is True and "Still getting" in msg and len(started) == 1


def test_stop_during_a_download_cancels_the_launch(monkeypatch):
    monkeypatch.setattr(snow, "_windows", lambda: True)
    monkeypatch.setattr(snow, "_window", lambda: 0)
    monkeypatch.setattr(snow, "_downloading", True)
    ok, _ = snow.stop()
    assert ok is True and snow._cancel is True


def test_stop_when_nothing_is_running(monkeypatch):
    monkeypatch.setattr(snow, "_windows", lambda: True)
    monkeypatch.setattr(snow, "_window", lambda: 0)
    assert snow.stop() == (True, "The snow wasn't on")
