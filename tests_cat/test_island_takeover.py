from jarvis_cat import notch_host


def test_late_island_retires_builtin_notch(monkeypatch):
    host = notch_host.NotchHost(".")
    sent = []
    monkeypatch.setattr(host, "send", sent.append)
    monkeypatch.setattr(host, "_pref", lambda: "openpixel")
    host._backend = "tk"
    host._bridge = type("B", (), {"reachable": lambda self: True})()
    assert host._resolve() == "openpixel"
    assert sent == ["quit"]
