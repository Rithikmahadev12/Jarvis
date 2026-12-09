import subprocess
import sys
import textwrap

from jarvis_cat.snow_sim import COL, Settings, SnowSim


def run(sim, seconds, fps=30):
    for _ in range(int(seconds * fps)):
        sim.step(1 / fps)


def test_flake_count_follows_screen_and_density():
    assert SnowSim(1920, 1080, 1040).want_flakes() > SnowSim(800, 600, 560).want_flakes()
    assert SnowSim(1920, 1080, 1040, Settings(flakes=0)).want_flakes() == 0
    assert len(SnowSim(1920, 1080, 1040, Settings(flakes=3)).flakes) <= 520


def test_snow_piles_up_then_stops_at_the_cap():
    s = SnowSim(1280, 720, 690)
    run(s, 600)
    assert max(s.drift) > 3
    assert max(s.drift) <= s.max_depth() + 1e-6


def test_drifts_off_means_flat_ground():
    s = SnowSim(1280, 720, 690, Settings(drifts=0))
    run(s, 120)
    assert max(s.drift) == 0


def test_steep_columns_slump():
    s = SnowSim(800, 600, 560, Settings(flakes=0))
    s.drift[50] = 20
    run(s, 5)
    assert s.drift[50] < 20 and s.drift[49] > 0 and s.drift[51] > 0


def test_it_melts_without_new_snow():
    s = SnowSim(800, 600, 560, Settings(flakes=0))
    s.drift[40] = 10
    before = sum(s.drift)
    run(s, 600)
    assert sum(s.drift) < before


def test_disturb_clears_snow_under_the_pointer():
    s = SnowSim(800, 600, 560, Settings(flakes=0))
    for i in range(s.cols):
        s.drift[i] = 10
    s.disturb(400, 555)
    assert s.drift[400 // COL] < 10 and s.drift[5] == 10


def test_pointer_far_above_does_nothing():
    s = SnowSim(800, 600, 560, Settings(flakes=0))
    s.drift[100] = 10
    s.disturb(400, 100)
    assert s.drift[100] == 10


def test_scenery_is_deterministic_and_switchable():
    a, b = SnowSim(1920, 1080, 1040), SnowSim(1920, 1080, 1040)
    assert [(p.kind, p.x) for p in a.props] == [(p.kind, p.x) for p in b.props] and a.props
    assert not SnowSim(1920, 1080, 1040, Settings(trees=False, snowmen=False)).props
    assert not SnowSim(1920, 1080, 1040, Settings(lights=False)).bulbs


def test_settings_from_bad_config_fall_back():
    s = Settings.from_cfg({"flakes": "lots", "wind": 99, "fps": 1000, "lights": 0})
    assert s.flakes == 1.0 and s.wind == 3.0 and s.fps == 60 and s.lights is False


def test_real_qt_draws_a_frame_offscreen(tmp_path):
    out = tmp_path / "frame.png"
    code = textwrap.dedent(f'''
        import os; os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        from jarvis_cat.snow_fx import SnowLayer, SnowManager
        from jarvis_cat.snow_sim import Settings
        app = QApplication([])
        layer = SnowLayer(app.primaryScreen(), Settings())
        for _ in range(900): layer.sim.step(1/30)
        layer.grab().save(r"{out}")
        m = SnowManager(None, {{}})
        m.turn_on.emit(); app.processEvents()
        assert m.active and m.layers
        m.turn_off.emit(); app.processEvents(); m.shutdown()
        print("OK")
    ''')
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=90)
    assert "OK" in r.stdout, r.stderr[-800:]
    assert out.stat().st_size > 1000


def test_snow_start_from_a_worker_thread_shows_windows():
    code = textwrap.dedent('''
        import os, threading; os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QTimer
        from jarvis_cat import snow
        app = QApplication([])
        out = {}
        t = threading.Thread(target=lambda: out.update(on=snow.start()))
        t.start(); t.join()
        for _ in range(20): app.processEvents()
        assert out["on"] == (True, "Let it snow") and snow.is_running() and snow._manager.layers
        t = threading.Thread(target=lambda: out.update(off=snow.stop()))
        t.start(); t.join()
        for _ in range(20): app.processEvents()
        assert out["off"] == (True, "Snow off") and not snow.is_running()
        snow.detach(); print("OK")
    ''')
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=90)
    assert "OK" in r.stdout, r.stderr[-800:]
