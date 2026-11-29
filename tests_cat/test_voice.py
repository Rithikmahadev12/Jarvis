import sys
import time
import wave
import io

import numpy as np

from jarvis_cat import voice
from jarvis_cat.clap import BLOCK, SAMPLE_RATE

RNG = np.random.default_rng(7)
DT = BLOCK / SAMPLE_RATE


def noise(seconds, level):
    return RNG.normal(0, level, int(seconds * SAMPLE_RATE)).astype("float32")


def speech(seconds, level=0.2):
    """Voiced-ish audio: harmonics with a syllable rhythm."""
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    carrier = sum(np.sin(2 * np.pi * f * t) / (i + 1) for i, f in enumerate((140, 280, 420, 700, 1400)))
    env = 0.55 + 0.45 * np.sin(2 * np.pi * 3.5 * t) ** 2
    return (level * carrier * env / 2.2).astype("float32")


def run(detector, audio, start=0.0):
    """Feed audio block by block; return (results, end time)."""
    out, now = [], start
    for i in range(0, len(audio) - BLOCK + 1, BLOCK):
        now += DT
        got = detector.feed(audio[i:i + BLOCK], now)
        if got:
            out.append(got)
    return out, now


def wav_seconds(raw):
    with wave.open(io.BytesIO(raw)) as w:
        return w.getnframes() / w.getframerate()


def test_one_sentence_gives_one_clip_after_the_pause():
    det = voice.UtteranceDetector()
    audio = np.concatenate([noise(1.0, 0.004), speech(1.4) + noise(1.4, 0.004), noise(1.6, 0.004)])
    clips, _ = run(det, audio)
    assert len(clips) == 1
    assert 1.4 <= wav_seconds(clips[0]) <= 3.2          # the sentence, a little lead-in, a little tail


def test_silence_noise_and_a_cough_produce_nothing():
    det = voice.UtteranceDetector()
    cough = np.concatenate([noise(1.0, 0.004), speech(0.12, 0.3), noise(2.0, 0.004)])
    assert run(det, noise(4.0, 0.004))[0] == []
    assert run(det, cough)[0] == []


def test_constant_loud_hum_from_auto_gain_is_not_speech():
    det = voice.UtteranceDetector()
    assert run(det, noise(6.0, 0.03))[0] == []                   # floor adapts to a hum 7x louder than a quiet room
    clips, _ = run(det, np.concatenate([noise(0.5, 0.03), speech(1.5, 0.9) + noise(1.5, 0.03), noise(1.8, 0.03)]))
    assert len(clips) == 1                                        # and real speech on top still stands out


def test_two_sentences_with_a_short_breath_between_stay_one_clip():
    det = voice.UtteranceDetector(silence_s=0.9)
    audio = np.concatenate([noise(0.6, 0.004), speech(1.0), noise(0.5, 0.004), speech(1.0), noise(1.6, 0.004)])
    assert len(run(det, audio)[0]) == 1


def test_nothing_is_cut_off_at_the_hard_limit():
    det = voice.UtteranceDetector()
    clips, _ = run(det, np.concatenate([noise(0.5, 0.004), speech(25.0), noise(1.5, 0.004)]))
    assert clips and wav_seconds(clips[0]) <= voice.MAX_UTTERANCE_S + 1.0


# ---------------------------------------------------------------- session

class FakeSpeaker:
    available = True

    def __init__(self):
        self.speaking, self.said, self.stops = False, [], 0

    def speak(self, text, on_done=None):
        self.said.append(text)
        if on_done:
            on_done()
        return True

    def stop(self):
        self.stops += 1
        self.speaking = False


def make_session(**kw):
    heard, ended = [], []
    sp = FakeSpeaker()
    s = voice.VoiceSession(sp, heard.append, ended.append, **kw)
    return s, sp, heard, ended


def test_session_listens_hands_clip_over_and_goes_busy():
    s, sp, heard, ended = make_session()
    s.start(now=0.0)
    audio = np.concatenate([noise(0.8, 0.004), speech(1.2), noise(1.5, 0.004)])
    now = 0.0
    for i in range(0, len(audio) - BLOCK, BLOCK):
        now += DT
        s.feed(audio[i:i + BLOCK], now)
    assert len(heard) == 1 and s.state == "busy"
    s.resume(now)
    assert s.state == "listening"


def test_session_is_deaf_while_the_cat_talks():
    s, sp, heard, ended = make_session()
    s.start(now=0.0)
    sp.speaking = True
    now = 0.0
    audio = np.concatenate([noise(0.8, 0.004), speech(1.2), noise(1.5, 0.004)])
    for i in range(0, len(audio) - BLOCK, BLOCK):
        now += DT
        s.feed(audio[i:i + BLOCK], now)
    assert heard == []


def test_idle_timeout_ends_the_conversation_once():
    s, sp, heard, ended = make_session(idle_timeout_s=5.0)
    s.start(now=0.0)
    for k in range(1, 800):
        s.feed(noise(0.01, 0.004)[:BLOCK], k * DT)
    assert ended == ["idle"] and s.state == "off"


def test_watchdog_releases_a_stuck_turn():
    s, sp, heard, ended = make_session(busy_limit_s=100.0)
    s.start(now=0.0)
    s.mark_busy(now=10.0)
    assert s.watchdog(now=60.0) is False and s.state == "busy"
    assert s.watchdog(now=200.0) is True and s.state == "listening" and sp.stops == 1


def test_end_stops_the_voice_and_reports_once():
    s, sp, heard, ended = make_session()
    s.start(now=0.0)
    s.end("stopped"); s.end("stopped")
    assert ended == ["stopped"] and sp.stops >= 1 and not s.active


# ---------------------------------------------------------------- phrases and text

def test_stop_phrases():
    for t in ("that's all", "That's all.", "thanks", "Thank you Jarvis", "goodbye", "never mind", "stop listening"):
        assert voice.stop_kind(t) == "end", t
    for t in ("stop", "be quiet", "hey jarvis shut up"):
        assert voice.stop_kind(t) == "hush", t
    for t in ("stop the music and tell me the weather", "thanks for the weather, what about tomorrow", "open youtube"):
        assert voice.stop_kind(t) is None, t


def test_start_phrases():
    for t in ("let's talk", "Talk to me", "start listening", "can we talk"):
        assert voice.is_start_phrase(t), t
    assert not voice.is_start_phrase("let's talk about the quarterly numbers in detail")


def test_spoken_version_drops_code_links_markdown_and_trims():
    text = "Here's the fix.\n```python\nprint(1)\n```\nSee https://github.com/x/y for more. **Bold** and `code`."
    out = voice.spoken_version(text)
    assert "print" not in out and "https" not in out and "*" not in out and "`" not in out
    assert "code is on screen" in out and "a link" in out
    long = " ".join(f"Sentence number {i} is here." for i in range(60))
    trimmed = voice.spoken_version(long, 120)
    assert len(trimmed) < 160 and trimmed.endswith("The rest is on screen.")


# ---------------------------------------------------------------- the real speaker, with a stand-in command

def test_speaker_reads_text_from_stdin_and_reports_done(tmp_path):
    out = tmp_path / "heard.txt"
    code = f"import sys; open(r'{out}','w',encoding='utf-8').write(sys.stdin.read())"
    done = []
    sp = voice.Speaker(command=[sys.executable, "-c", code])
    assert sp.speak("Hello there; $(rm -rf /) `x`", on_done=lambda: done.append(1))
    end = time.time() + 5
    while not done and time.time() < end:
        time.sleep(0.02)
    assert done == [1] and out.read_text(encoding="utf-8") == "Hello there; $(rm -rf /) `x`"
    assert not sp.speaking


def test_speaker_stop_kills_it_and_skips_on_done():
    done = []
    sp = voice.Speaker(command=[sys.executable, "-c", "import time; time.sleep(30)"])
    sp.speak("long", on_done=lambda: done.append(1))
    end = time.time() + 5
    while not sp.speaking and time.time() < end:
        time.sleep(0.02)
    assert sp.speaking
    t0 = time.time(); sp.stop()
    time.sleep(0.4)
    assert not sp.speaking and done == [] and time.time() - t0 < 3


def test_speaker_without_an_engine_still_finishes_the_turn(monkeypatch):
    monkeypatch.setattr(voice, "tts_command", lambda: None)
    done = []
    sp = voice.Speaker()
    assert sp.speak("hi", on_done=lambda: done.append(1)) is False and done == [1] and not sp.available


# ------------------------------------------------- the Jarvis (Camb.ai) voice

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def wait_for(cond, secs=5):
    end = time.time() + secs
    while time.time() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_server_voice_posts_text_and_user_and_returns_the_audio():
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_POST(self):
            import json
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200); self.send_header("Content-Type", "audio/flac")
            self.send_header("Content-Length", "6"); self.end_headers(); self.wfile.write(b"fLaC12")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        fetch = voice.server_voice({"server_url": f"http://127.0.0.1:{srv.server_port}", "user": "rithik"})
        assert fetch("Good evening, Sir.") == (b"fLaC12", "audio/flac")
        assert seen["path"] == "/api/tts" and seen["body"] == {"text": "Good evening, Sir.", "user": "rithik"}
    finally:
        srv.shutdown()


def test_server_voice_treats_json_errors_and_a_dead_server_as_no_audio_and_backs_off():
    calls = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_POST(self):
            calls.append(1)
            self.rfile.read(int(self.headers["Content-Length"]))
            body = b'{"error":"Voice model loading","fallback":true}'
            self.send_response(503); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        fetch = voice.server_voice({"server_url": f"http://127.0.0.1:{srv.server_port}", "user": ""})
        assert [fetch("hi there") for _ in range(3)] == [None, None, None] and len(calls) == 3
        assert fetch("hi there") is None and len(calls) == 3       # paused after three failures, no more requests
    finally:
        srv.shutdown()


def test_speaker_plays_the_server_audio_and_skips_the_system_voice():
    played, done, os_ran = [], [], []
    sp = voice.Speaker(command=[sys.executable, "-c", f"open(r'{__file__}.os','w').write('x')"],
                       fetch=lambda t: (b"AUDIO:" + t.encode(), "audio/flac"),
                       player=lambda raw, mime, stop: played.append((raw, mime)) or True)
    assert sp.speak("Hello Sir", on_done=lambda: done.append(1))
    assert wait_for(lambda: done) and played == [(b"AUDIO:Hello Sir", "audio/flac")]
    import os
    assert not os.path.exists(__file__ + ".os") and not sp.speaking


def test_speaker_falls_back_to_the_system_voice_when_the_server_has_no_audio(tmp_path):
    out = tmp_path / "os.txt"
    code = f"import sys; open(r'{out}','w').write(sys.stdin.read())"
    done = []
    sp = voice.Speaker(command=[sys.executable, "-c", code], fetch=lambda t: None)
    sp.speak("backup voice", on_done=lambda: done.append(1))
    assert wait_for(lambda: done) and out.read_text() == "backup voice"


def test_speaker_falls_back_when_playback_itself_fails(tmp_path):
    out = tmp_path / "os.txt"
    code = f"import sys; open(r'{out}','w').write(sys.stdin.read())"
    done = []
    sp = voice.Speaker(command=[sys.executable, "-c", code], fetch=lambda t: (b"x", "audio/flac"),
                       player=lambda *a: False)
    sp.speak("still talks", on_done=lambda: done.append(1))
    assert wait_for(lambda: done) and out.read_text() == "still talks"


def test_speaker_counts_as_speaking_while_the_audio_is_still_being_fetched():
    gate = threading.Event()
    sp = voice.Speaker(command=[], fetch=lambda t: (gate.wait(5), (b"a", "audio/flac"))[1],
                       player=lambda *a: True)
    sp.speak("slow network")
    assert sp.speaking                                   # the mic stays deaf during the fetch too
    gate.set()
    assert wait_for(lambda: not sp.speaking)


def test_stopping_cuts_the_playback_and_never_reports_done():
    started, saw_stop, done = threading.Event(), [], []

    def player(raw, mime, should_stop):
        started.set()
        end = time.time() + 5
        while time.time() < end and not should_stop():
            time.sleep(0.01)
        saw_stop.append(should_stop())
        return True

    sp = voice.Speaker(command=[], fetch=lambda t: (b"a", "audio/flac"), player=player)
    sp.speak("long speech", on_done=lambda: done.append(1))
    assert started.wait(3)
    sp.stop()
    assert wait_for(lambda: saw_stop) and saw_stop == [True] and done == [] and not sp.speaking


def test_a_new_utterance_replaces_the_old_one():
    heard = []
    sp = voice.Speaker(command=[], fetch=lambda t: (t.encode(), "audio/flac"),
                       player=lambda raw, mime, stop: (time.sleep(0.2), heard.append(raw)) and True)
    sp.speak("first"); sp.speak("second")
    assert wait_for(lambda: not sp.speaking) and b"second" in heard
