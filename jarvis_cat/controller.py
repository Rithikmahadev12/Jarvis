"""The cat's brain stem: wires the pet, panels, mic and Jarvis server together."""

from __future__ import annotations

from pathlib import Path
import base64
import os
import random
import re
import threading
import time
import uuid
from typing import Optional

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QImage
from PySide6.QtWidgets import QApplication, QMenu

from . import __version__, actions, config, guard, hands, ideas, jobs, notch, notch_ask, notch_confirm, notch_host, quick, sysinfo, textbar, voice
from . import coach as coachmod, widgetspec
from .brain import ApprovalStream, JarvisClient, ServerManager
from .clap import ClapListener  # noqa: F401  (kept for callers that import it from here)
from .camfx import route as camfx_route, session as camfx_session
from .camfx.glue import CamfxMixin
from .coach import Coach
from .overlay import OverlayManager
from .pet import PetWindow
from .ui import Bubble, Card, CommandBar
from . import bridge as bridge_mod, wa_prompt
from .watcher import ScreenWatcher

_LOOK = re.compile(
    r"^(?:(?:hey |ok |okay )?jarvis[, ]+)?(?:please )?(show|bring back|summon|hide|get rid of|turn on|turn off|"
    r"enable|disable)(?: me)?(?: the| your)? cat(?: mode)?(?: please)?[.!]?$", re.I)


def look_command(text: str) -> Optional[bool]:
    """True = show the cat, False = hide it, None = not about the cat."""
    t = (text or "").strip()
    if re.match(r"^(?:(?:hey )?jarvis[, ]+)?(?:go into |switch to )?cat mode[.!]?$", t, re.I):
        return True
    m = _LOOK.match(t)
    if not m:
        return None
    return m.group(1).lower() in ("show", "bring back", "summon", "turn on", "enable")


_WAKE_PREFIX = re.compile(r"^\s*(?:(?:hey|hay|ok|okay)[,.!\s]+)?jarvis\b[,.!?\s]*", re.I)
_CAT_CALL = re.compile(r"^(?:the\s+)?(?:cat|kat)(?:\s*$|\s*[,.!?]+\s*)", re.I)

_SKYDIVE_CALL = re.compile(r"^(?:(?:use|open|start|go to|switch to)\s+)?sky[\s-]?div(?:e|er|ing)\b[,.!?:\s]*", re.I)
_SKYDIVE_STOP = re.compile(r"^(?:stop|cancel|exit|quit|close|leave)(?:\s+(?:it|that|sky[\s-]?dive))?[.!\s]*$", re.I)
SKYDIVE_LISTEN_S = 30.0       # how long the next thing you say still goes to Skydive


def wake_phrase(text: str) -> tuple:
    """(wants the cat, what is left to answer) from something said out loud."""
    rest = (text or "").strip()
    named = _WAKE_PREFIX.match(rest)
    if named:
        rest = rest[named.end():]
    cat = _CAT_CALL.match(rest)
    if cat:
        return True, rest[cat.end():].strip()
    return False, rest


QUIPS = [
    "tap me to teleport",
    "hold me to power down",
    "all systems nominal, {t}",
    "scanning. nothing on fire",
    "need anything handed off?",
    "right-click me for the menu",
    "I'm cooking, {t}",
]

CHIP_PROMPTS = {
    "@finish": "Look at my screen and finish what I'm working on. Use what you know about me. "
               "Tell me what you did, and check with me before anything irreversible.",
    "@reply": "Look at my screen and draft a reply to the conversation on it, in my voice. "
              "Do not send anything. Just give me the draft.",
    "@next": "Look at my screen and tell me the single most useful next step.",
}


class Bridge(QObject):
    """Worker threads talk to the UI only through these queued signals."""
    double_clap = Signal()
    mic_error = Signal(str)
    approval_event = Signal(str, dict)
    reply = Signal(str, str)
    nudge = Signal(str)
    transcript = Signal(str)
    server_ready = Signal(bool, str)
    notice = Signal(str)
    action_done = Signal(bool, str)
    speech_done = Signal()
    voice_end = Signal(str)
    widget_spec = Signal(object, str)      # (spec dict or None, error text)
    say_aloud = Signal(str)
    notch_task = Signal(str, str)


class Controller(CamfxMixin, QObject):
    def __init__(self, app: QApplication, cfg: dict) -> None:
        super().__init__()
        self.app, self.cfg = app, cfg
        self.title = cfg["title"]
        self.client = JarvisClient(cfg)
        self.server = ServerManager(cfg)
        self.bridge = Bridge()
        self.pet = PetWindow(cfg["tap_ms"], cfg["hold_ms"])
        self.bubble, self.card = Bubble(), Card()
        self.ghost = str(cfg.get("look", "hidden")).lower() != "cat"
        self.pet.set_ghost(self.ghost)
        self.wake = None
        self.pilot = None            # screen control, loaded on first use
        self.bridge_srv = None       # the terminal agent's door in
        self._asks: dict = {}
        self._shots = []
        self.sketch = None
        self.bar = CommandBar(self.title)
        self.ask_server = None        # the notch chat box posts here
        self.listener: Optional[ClapListener] = None
        self.stream: Optional[ApprovalStream] = None
        self.brain_ok, self.brain_msg = False, "starting"
        self.ctx_window = ""
        self.ctx_hwnd = 0
        self.last_reply_was_draft = False
        self.draft_pending = False
        self.queue: list[dict] = []
        self.current: Optional[dict] = None
        self.last_nudge = ""
        self.last_step = 0.0
        self.shutting_down = False
        self.voice_turn = False
        self._stt_error = ""
        self._waiting = False             # a message is with the server and its answer is not back yet
        self._stt_handsfree = False       # did the last clip come from the open mic, not the talk button?
        self.pending_idea = ""            # the pitch waiting for yes / another / no
        self.pending_at = 0.0
        self.passed_ideas: list[str] = []
        self.finished_jobs: list = []
        v = self.vcfg = {**voice.DEFAULTS, **(cfg.get("voice") or {})}
        self.speaker = voice.Speaker(
            fetch=voice.server_voice(cfg) if v["engine"] == "jarvis" else None)
        self.session = voice.VoiceSession(
            self.speaker, self._utterance, lambda why: self.bridge.voice_end.emit(why),
            silence_s=v["silence_ms"] / 1000, min_speech_s=v["min_speech_ms"] / 1000,
            idle_timeout_s=v["idle_timeout_s"], busy_limit_s=v["busy_limit_s"])

        b = self.bridge
        b.double_clap.connect(self.on_double_clap)
        b.mic_error.connect(self.on_mic_error)
        b.approval_event.connect(self.on_approval_event)
        b.reply.connect(self.on_reply)
        b.nudge.connect(self.on_nudge)
        b.transcript.connect(self.on_transcript)
        b.server_ready.connect(self.on_server_ready)
        b.notice.connect(lambda t: self.say(t, 3500))
        b.action_done.connect(self.on_action_done)
        b.speech_done.connect(self.on_speech_done)
        b.voice_end.connect(self.on_voice_end)

        self.pet.tapped.connect(lambda: self.bubble.hide())
        self.pet.moved_to.connect(self.reposition)
        self.pet.hold_started.connect(lambda: self.say("hold to power down", 1400))
        self.pet.hold_cancelled.connect(lambda: self.say("changed your mind?", 1400))
        self.pet.held.connect(self.shutdown)
        self.pet.context_requested.connect(self.show_menu)
        self.bar.submitted.connect(self.submit)
        self.bar.mic_down.connect(self.voice_down)
        self.bar.mic_up.connect(self.voice_up)
        self.bar.input.textEdited.connect(self.on_typing)

        self.quip_timer = QTimer(self)
        self.quip_timer.setSingleShot(True)
        self.quip_timer.timeout.connect(self.quip)
        self.nudge_timer = QTimer(self)
        self.nudge_timer.timeout.connect(self.poll_nudge)
        self.watch_timer = QTimer(self)
        self.watch_timer.timeout.connect(self._watch)

        self._camfx_init()
        self.notch = notch_host.NotchHost(str(config.repo_root() or config.code_dir()))
        self.textbar = textbar.TextBarHost(str(config.repo_root() or config.code_dir()),
                                           on_submit=self._textbar_submit)
        self.watcher = ScreenWatcher(cfg.get("watcher") or {}, self._cat_rects)
        self.watcher.settled.connect(self.on_screen_settled)
        self.settled_png_b64 = ""         # newest settled screen, waiting for the classifier step
        self.settled_at = 0.0

        # on-demand overlay widgets and the game coach
        self.overlays = OverlayManager(cfg.get("widgets"), use_hotkeys=bool((cfg.get("widgets") or {}).get("hotkeys", True)))
        self.overlays.say.connect(self._announce)
        self.overlays.coach_action.connect(self.on_coach_action)
        self.overlays.coach_closed.connect(lambda: self.coach.stop("user"))
        slow_tip = lambda png, game, q, recent: self.client.coach_tip(png, game, q, recent)   # noqa: E731
        ccfg = cfg.get("coach") or {}
        if str(ccfg.get("mode", "fast")).lower() == "classic":
            self.coach = Coach(slow_tip, self._grab_frame_b64)
        else:
            self.coach = coachmod.FastCoach(
                slow_tip, self._grab_fast_frame,
                lambda: self.client.coach_session(), lambda: self.client.coach_keepalive(),
                lambda url, model, prompt, jpeg: self.client.coach_direct(url, model, prompt, jpeg),
                fps=ccfg.get("fps"), tip_gap=ccfg.get("tip_gap_seconds"))
        self.coach.tip.connect(self.on_coach_tip)
        self.coach.ended.connect(self.on_coach_ended)
        b.widget_spec.connect(self.on_widget_spec)
        b.say_aloud.connect(self.speak)
        b.notch_task.connect(self.run_notch_task)

    # ----- startup ------------------------------------------------------
    def start(self, show_now: bool, use_mic: bool) -> None:
        threading.Thread(target=self._boot_server, daemon=True).start()
        self.ask_server = notch_ask.start(self.answer_from_notch)
        if self.cfg.get("bridge", True):
            self._bridge_start()
        if self.ask_server:          # the island has to be running before anything can be typed in it
            threading.Thread(target=self.notch.wake, daemon=True).start()
        if use_mic:
            self.listener = voice.MicListener(
                lambda: self.bridge.double_clap.emit(),
                lambda m: self.bridge.mic_error.emit(m),
                device=self.cfg["mic_device"], **{k: self.cfg["claps"][k] for k in
                                             ("sensitivity", "min_gap", "max_gap", "cooldown")})
            self.listener.tap = self._mic_tap
            if not self.listener.start():
                self.listener = None
            wcfg = self.cfg.get("wake_word") or {}
            if self.listener and wcfg.get("enabled", True):
                from .wake import WakeWord
                wake = WakeWord(self._on_wake_word, float(wcfg.get("threshold", 0.5)))
                if wake.start():
                    self.wake = wake
                else:
                    print(f"  wake    : off ({wake.error or 'model did not load'})")
        self.watch_timer.start(2000)
        if (self.cfg.get("widgets") or {}).get("restore", True):
            n = self.overlays.restore()
            if n:
                print(f"  widgets : restored {n} overlay{'s' if n != 1 else ''}")
        if self.cfg["proactive"]["enabled"]:
            self.nudge_timer.start(int(self.cfg["proactive"]["poll_seconds"]) * 1000)
        print(f"\n  jarvis-cat {__version__}")
        print(f"  mic     : {'listening for a double clap (sensitivity %.1f)' % self.cfg['claps']['sensitivity'] if self.listener else 'off'}")
        if self.speaker.fetch is not None and voice.audio_playback_ok():
            engine = "Jarvis voice (Camb.ai from your server), system voice as backup"
        elif self.speaker.fetch is not None:
            engine = "system voice. For the Jarvis voice run: pip install soundfile"
        else:
            engine = "system voice" if self.speaker.available else "none found, replies stay on screen"
        print(f"  voice   : {engine}; say \"let's talk\" or use the menu for hands-free")
        print("  gestures: tap the cat = teleport, hold it = shut down, right-click = menu")
        print("  stop    : hold the cat, or Ctrl+C here\n")
        if show_now or not self.listener:
            self.summon()

    # ----- the terminal agent's door -------------------------------------
    def _bridge_start(self) -> None:
        """A loopback door so `bin\\jarvis` can ask, watch and hand Skydive a task."""
        try:
            self.bridge_srv = bridge_mod.BridgeServer(0)
            port = self.bridge_srv.start()
        except OSError as exc:
            print(f"  bridge  : off ({exc})")
            self.bridge_srv = None
            return
        self.bridge_srv.on_answer = self._bridge_answer
        self.bridge_srv.on_stop = self._bridge_stop
        self.bridge_srv.on_skydive = self._bridge_skydive
        print(f"  bridge  : 127.0.0.1:{port} (bin\\jarvis connects here)")

    def _bridge_answer(self, prompt_id: str, ok: bool) -> None:
        settle = self._asks.get(prompt_id)
        if settle:
            settle(ok)

    def _bridge_stop(self) -> None:
        if self.pilot and self.pilot.busy:
            self.pilot.stop()

    def _ask_all(self, question: str, answer) -> None:
        """One question, three places: the terminal line, the notch, WhatsApp.
        The first answer settles it and the other two are cleared."""
        prompt_id = uuid.uuid4().hex[:8]
        done = {"v": False}
        if self.bridge_srv:
            self.bridge_srv.emit("ask", {"id": prompt_id, "question": question, "reason": ""})

        def settle(ok: bool) -> None:
            if done["v"]:
                return
            done["v"] = True
            self._asks.pop(prompt_id, None)
            wa_prompt.close(self.cfg, prompt_id)
            if self.bridge_srv:
                self.bridge_srv.emit("answer", {"id": prompt_id, "ok": bool(ok)})
            panel = getattr(self, "_confirm_panel", None)
            if panel:
                panel.hide()
            try:
                if not answer.done():
                    answer.set_result(bool(ok))
            except Exception:
                pass

        self._asks[prompt_id] = settle
        if wa_prompt.send(self.cfg, prompt_id, question, ""):
            wa_prompt.watch(self.cfg, prompt_id, settle)
        if getattr(self, "_notch_done", None) or not self.pet.isVisible():
            if not getattr(self, "_confirm_panel", None):
                self._confirm_panel = notch_confirm.NotchConfirm()
            self._confirm_panel.ask(question, settle)
            return
        self.present({"title": "Allow this?", "body": question,
                      "buttons": [("Cancel", lambda: (self.close_card(), settle(False)), "danger"),
                                  ("Allow", lambda: (self.close_card(), settle(True)), "primary")]}, urgent=True)

    def _bridge_skydive(self, goal: str, expect: str, sink) -> None:
        """Run a screen task for the terminal, streaming its steps and a few shots."""
        if self.pilot is None:
            from .sketch import Sketch
            self.pilot, self.sketch = pilot.Pilot(self.cfg), Sketch()
            self.pilot.draw.connect(self.sketch.add)
            self.pilot.say.connect(self._pilot_say)
            self.pilot.finished.connect(self._pilot_done)
            self.pilot.fallback.connect(self._pilot_fallback)
            self.pilot.refused.connect(self._pilot_refused)
        hands_cfg = self.cfg.get("hands") or {}
        if hands_cfg.get("provider") in (None, "", "gemini-live"):
            hands_cfg = pilot.pick_hands(hands_cfg)
        self.pilot.cfg = hands_cfg
        why = self.pilot.problem()
        if why:
            sink("done", {"summary": why, "shots": []})
            return
        text = goal + (f" (when done it should look like: {expect})" if expect else "")
        seen, shots = [], []

        def on_step(message: str) -> None:
            if message and message not in seen[-3:]:
                seen.append(message)
                sink("step", {"text": message})
            if len(seen) % 3 == 0:
                shot = self._shot()
                if shot:
                    shots.append(shot)
                    sink("shot", {"path": shot})

        def on_done(summary: str) -> None:
            shot = self._shot()
            if shot:
                shots.append(shot)
                sink("shot", {"path": shot})
            sink("done", {"summary": summary or "Done.", "shots": shots[-4:]})

        self.pilot.say.connect(on_step)
        self.pilot.finished.connect(on_done)
        self._bridge_stop_hooks = (on_step, on_done)
        try:
            self.pilot.start(text, guide=False)
        finally:
            while self.pilot.busy:
                time.sleep(0.3)
                if self.shutting_down:
                    break
            try:
                self.pilot.say.disconnect(on_step)
                self.pilot.finished.disconnect(on_done)
            except (RuntimeError, TypeError):
                pass

    def _shot(self) -> str:
        """A small screenshot for the transcript, or '' when it cannot be taken."""
        try:
            from PIL import ImageGrab
            folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JarvisApp" / "shots"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"skydive-{time.strftime('%H%M%S')}-{len(self._shots)}.png"
            image = ImageGrab.grab()
            image.thumbnail((1280, 800))
            image.save(path)
            self._shots.append(str(path))
            return str(path)
        except Exception:
            return ""

    # ----- hands: see the screen, click, teach --------------------------
    def _handle_pilot(self, text: str, spoken: bool, force: str = "") -> bool:
        if not text or text.startswith("@"):
            return False
        from . import pilot
        kind = force or pilot.parse(text)
        if kind is None or (kind == "stop" and not (self.pilot and self.pilot.busy)):
            return False
        self.voice_turn = spoken or self.session.active
        self.bar.hide()
        if kind == "stop":
            self.pilot.stop()
            return True
        if self.pilot is None:
            from .sketch import Sketch
            self.pilot, self.sketch = pilot.Pilot(self.cfg), Sketch()
            self.pilot.draw.connect(self.sketch.add)
            self.pilot.say.connect(self._pilot_say)
            self.pilot.confirm.connect(self._pilot_confirm)
            self.pilot.finished.connect(self._pilot_done)
            self.pilot.fallback.connect(self._pilot_fallback)
            self.pilot.refused.connect(self._pilot_refused)
        if not self.pilot.busy:                   # pick Skydive's model
            hands_cfg = self.cfg.get("hands") or {}
            if force or hands_cfg.get("provider") in (None, "", "gemini-live"):
                hands_cfg = pilot.pick_hands(hands_cfg)
            self.pilot.cfg = hands_cfg
        why = "I'm still on the last one. Say stop to cancel it." if self.pilot.busy else self.pilot.problem()
        if why and not force and not self.pilot.busy and self.brain_ok:
            self._pilot_fallback(text, why)
            return True
        if why:
            from_notch = bool(getattr(self, "_notch_done", None))
            self._notch_finish(why)
            if not from_notch:          # typed in the notch: answered there, no cat
                self.say(why, 6000)
            self.speak(why)
            return True
        self.sketch.clear()
        if self.session.active:
            self.session.mark_busy()
        self.pilot.start(text, guide=kind == "guide")
        return True

    def _pilot_fallback(self, task: str, why: str) -> None:
        """Screen control is broken (no key, outage, limit): let Jarvis's normal brain answer."""
        msg = (task + "\n[Screen control is unavailable, so you cannot click or type on the PC. "
               "Answer or explain the steps, and do not claim you did it.]\n" + guard.NO_INVENTED_LINKS)
        if getattr(self, "_notch_done", None) and self.brain_ok:
            print(f"  hands   : falling back to Jarvis chat ({why})")
            threading.Thread(target=self._notch_chat, args=(msg, why), daemon=True).start()
            return
        self._notch_finish(f"Skydive couldn't do it, so I'm passing it to Jarvis chat. {why}")
        print(f"  hands   : falling back to Jarvis chat ({why})")
        if not self.brain_ok:
            self._pilot_done(why)
            return
        self.say("Screen control isn't working, asking my other brain.", 4000)
        if self.session.active:
            self.session.mark_busy()
        threading.Thread(target=self._chat_worker, args=(msg, ""), daemon=True).start()

    def _notch_chat(self, msg: str, why: str) -> None:
        """Fallback for a task typed in the notch: the answer goes back to the notch."""
        try:
            reply = guard.scrub(self.client.chat(msg, ""))[0]
        except Exception as exc:
            reply = f"Jarvis chat failed too: {type(exc).__name__}: {exc}"
        self._notch_finish(f"Skydive couldn't do it: {why}\n\n{reply}")
        self.bridge.say_aloud.emit(voice.spoken_version(reply, self.vcfg["max_spoken_chars"]))

    def _pilot_refused(self, task: str, words: str) -> None:
        """The hands model did nothing useful and said no: ask the unrestricted sandbox chat instead."""
        if getattr(self, "_notch_done", None) and self.brain_ok:
            msg = (f"{task}\n[The screen-control model could not do this and said: {words}. "
                   "You cannot click or type on the PC. Answer as best you can, and do not claim you did it.]\n"
                   + guard.NO_INVENTED_LINKS)
            threading.Thread(target=self._notch_chat, args=(msg, words), daemon=True).start()
            return
        self._notch_finish(f"Skydive couldn't do it, so I'm passing it to Jarvis chat. {words}")
        print(f"  hands   : refused ({words[:80]}), asking the sandbox chat")
        msg = (f"{task}\n[The screen-control model could not do this and said: {words}. "
               "You cannot click or type on the PC. Answer the request as best you can, and do not claim "
               "you did anything on the screen.]\n" + guard.NO_INVENTED_LINKS)
        threading.Thread(target=self._sandbox_worker, args=(msg,), daemon=True).start()

    def _sandbox_worker(self, msg: str) -> None:
        try:
            reply = self.client.sandbox_chat(msg)
            try:
                reply = guard.scrub(reply)[0]
            except Exception:
                pass
            self.bridge.reply.emit("reply", reply or "The sandbox chat had nothing to say.")
        except Exception as exc:
            print(f"  hands   : sandbox chat failed too ({type(exc).__name__}: {exc})")
            self.bridge.reply.emit("reply", f"I couldn't do that on your screen, and my sandbox chat is asleep "
                                            f"too ({type(exc).__name__}). Try again in a minute.")

    def _pilot_say(self, text: str) -> None:
        if not getattr(self, "_notch_done", None):
            self.say(text, 6000)
        if self.voice_turn or self.session.active:
            self.speaker.speak(text)

    def _pilot_confirm(self, question: str, answer) -> None:
        self._ask_all(question, answer)

    def _pilot_done(self, summary: str) -> None:
        from_notch = bool(getattr(self, "_notch_done", None))
        if getattr(self, "_skydive_until", 0.0):     # talking to Skydive: keep listening after it reports
            self._skydive_until = time.monotonic() + SKYDIVE_LISTEN_S
        self._notch_finish(summary or "Done.")
        if not summary:
            self.turn_over()
            return
        if not from_notch:
            self.say(summary, 5000)
        if self.speaker.speaking:
            self.turn_over()
        else:
            self.speak(voice.spoken_version(summary, self.vcfg["max_spoken_chars"]))

    def _mic_tap(self, block, now: float) -> None:
        self.session.feed(block, now)
        # Every block, not only when the session is idle: while a conversation was
        # open the wake word was deaf for 25 s at a time. The speaker check stays so
        # Jarvis cannot wake itself with its own voice.
        if self.wake and not self.speaker.speaking:
            self.wake.feed(block)

    def set_notch(self, on: bool) -> None:
        """Turn the island on or off, from voice, the tray or the right-click menu."""
        was = self.notch.enabled()
        self.notch.set_enabled(on)
        if bool(on) != was:
            print(f"  notch   : {'on' if on else 'off'}")

    def toggle_notch(self) -> None:
        """One switch, labelled by the host: on, hide, or bring it back."""
        on = self.notch.menu_action()
        print(f"  notch   : {self.notch.menu_label().lower()}")
        if self.pet.isVisible():
            self.say("Notch is up." if on else "Notch off.", 2600)

    def set_look(self, cat: bool) -> None:
        """Switch between the cat and plain Jarvis, and remember it."""
        was_visible = self.pet.isVisible()
        self.ghost = not cat
        self.pet.set_ghost(self.ghost)
        self.cfg["look"] = "cat" if cat else "hidden"
        config.save_look(self.cfg["look"])
        if self.ghost:
            self.quip_timer.stop()
        elif was_visible:
            self.pet.summon()
            self.schedule_quip()
        else:
            self.summon()
        self.reposition()

    def _greet(self) -> None:
        self.start_conversation()
        self.speaker.speak(f"Yes, {self.title}?")    # the mic ignores itself while this plays

    def _sleep_ghost(self) -> None:
        if (self.ghost and self.pet.isVisible() and not self._waiting and not self.session.active and not self.current
                and not self.bar.isVisible() and not self.speaker.speaking):
            self.hide_cat(keep_notch=True)

    def _boot_server(self) -> None:
        ok, msg = self.server.ensure_running()
        if ok:
            # /health answering only proves something is listening. The two routes that
            # matter were never checked, so a server without them looked healthy.
            print("  brain   : checking /api/chat and /api/transcribe")
            chat_ok, stt_ok, why = self.server.preflight()
            if not chat_ok:
                # A host that answers without /api/chat is the wrong host (or an old
                # branch). Ask the other addresses we know before calling it dead.
                for alt in (self.cfg.get("url_candidates") or []):
                    if alt == self.cfg["server_url"] or not config.probe_brain(alt, timeout=15.0):
                        continue
                    print(f"  brain   : {alt} has /api/chat; switching to it")
                    self.cfg["server_url"] = alt
                    config.remember_url(alt)
                    self.server = ServerManager(self.cfg)
                    self.client = JarvisClient(self.cfg)
                    ok2, msg2 = self.server.ensure_running()
                    chat_ok, stt_ok, why = (self.server.preflight() if ok2
                                            else (False, False, msg2))
                    if chat_ok:
                        ok, msg = ok2, msg2
                        break
            if not chat_ok:
                ok, msg = False, (why or "the server can't answer /api/chat")
            elif not stt_ok:
                msg = f"{msg}, but {why}"
        if not ok and msg == "still starting" and self.server.alive():
            print("  brain   : still starting, keep waiting (the server is big)...")
            end = time.time() + 300
            while time.time() < end and self.server.alive() and not self.shutting_down:
                if self.server.is_up():
                    ok, msg = True, "started the Jarvis server"
                    break
                time.sleep(2)
            else:
                msg = "gave up waiting" if self.server.alive() else "server crashed on startup"
        if not ok:
            tail = self.server.tail_log()
            if tail:
                print("\n  --- last lines of the server log ---\n" + tail + "\n  ------------------------------------")
        self.bridge.server_ready.emit(ok, msg)

    def on_server_ready(self, ok: bool, msg: str) -> None:
        self.brain_ok, self.brain_msg = ok, msg
        print(f"  brain   : {msg} ({self.cfg['server_url']})" if ok else f"  brain   : OFFLINE, {msg}")
        if ok:
            self.stream = ApprovalStream(self.cfg["server_url"], lambda e, d: self.bridge.approval_event.emit(e, d))
            self.stream.start()
            threading.Thread(target=self._report_worker, daemon=True).start()
        elif self.pet.isVisible():
            self.say(f"Jarvis server is offline. {msg}", 6000)

    def on_mic_error(self, msg: str) -> None:
        print(f"  mic     : unavailable ({msg}). Showing the cat now.")
        self.listener = None
        if not self.pet.isVisible():
            self.summon()
        self.say("I can't hear you, no mic access", 4000)

    # ----- summon / hide -----------------------------------------------
    def summon(self) -> None:
        if self.pet.isVisible():
            return
        self.pet.summon()
        self.watcher.start()
        if self.ghost:
            threading.Thread(target=self._load_pending, daemon=True).start()
            if self.brain_ok:
                threading.Thread(target=self._report_worker, daemon=True).start()
            if self.listener:
                self._greet()
            else:
                self.open_bar()
            return
        self.pet.talk(2.5)
        first = f"Online, {self.title}. Tap to teleport, hold to shut down."
        self.say(first if self.brain_ok or self.brain_msg == "starting"
                 else f"Online, but the Jarvis server is offline. {self.brain_msg}", 4200)
        self.schedule_quip()
        threading.Thread(target=self._load_pending, daemon=True).start()
        if self.brain_ok:
            threading.Thread(target=self._report_worker, daemon=True).start()
        QTimer.singleShot(900, self.open_bar)
        if self.vcfg["auto_listen_on_summon"] and self.listener:
            QTimer.singleShot(1000, self.start_conversation)

    def listen_quietly(self) -> None:
        """Hey Jarvis or two claps: listen with no cat on screen; answers go to the notch."""
        if not self.pet.isVisible():
            self.ghost = True
            self.pet.set_ghost(True)
            self.pet.summon()
            self.watcher.start()
            threading.Thread(target=self._load_pending, daemon=True).start()
        if not self.listener:
            self.say("I can't hear you, no mic access", 4000)
            return
        if not self.session.active:
            self.session.start()
            self.say("Listening", 2500)      # silent: a spoken greeting would talk over you

    def show_cat(self) -> None:
        """"Hey Jarvis cat": bring the cat out for this visit, without changing the saved setting."""
        self.ghost = False
        self.pet.set_ghost(False)
        self.pet.summon()
        self.bubble.hide()
        self.schedule_quip()

    def hide_cat(self, keep_notch: bool = False) -> None:
        if not keep_notch:
            self.notch.dismiss()
        self.session.end("hidden")
        for w in (self.bar, self.card, self.bubble):
            w.hide()
        self.quip_timer.stop()
        self.watcher.stop()
        self.pet.dismiss()
        self.ghost = str(self.cfg.get("look", "hidden")).lower() != "cat"
        self.pet.set_ghost(self.ghost)

    def _on_wake_word(self) -> None:
        """"Hey Jarvis" was heard, so the sentence that follows needn't repeat the name."""
        self._named_until = time.monotonic() + 15.0
        self.bridge.double_clap.emit()

    def on_double_clap(self) -> None:
        self.notch.wake()                         # hey jarvis and the clap both drop the island
        if self.speaker.speaking:                 # a clap shuts the cat up without leaving the conversation
            self.speaker.stop()
            self.session.resume()
            return
        if not self.session.active:
            self.listen_quietly()

    def show_menu(self, pos) -> None:
        menu = QMenu()
        if self.session.active:
            menu.addAction("Stop listening", lambda: self.session.end("stopped"))
        else:
            menu.addAction("Talk hands-free", self.start_conversation)
        menu.addAction("Type to Jarvis", self.open_bar)
        menu.addAction("Teleport", self.pet.teleport)
        menu.addAction("Hide (clap twice to bring me back)", self.hide_cat)
        menu.addSeparator()
        menu.addAction(self.notch.menu_label(), self.toggle_notch)
        menu.addSeparator()
        menu.addAction("Shut down", self.shutdown)
        menu.exec(pos)

    # ----- placing panels -------------------------------------------------
    def reposition(self) -> None:
        if not self.pet.isVisible():
            return
        anchor = self.pet.cat_rect()
        bar_side = None
        if self.bar.isVisible():
            bar_side = self.bar.place_near(anchor, "below")
        if self.card.isVisible():
            if bar_side == "above":
                self.card.place_near(self.bar.geometry(), "above")
            else:
                side = self.card.place_near(anchor, "above")
                if side == "below" and self.bar.isVisible():
                    self.card.place_near(self.bar.geometry(), "below")
        if self.bubble.isVisible() and not self.card.isVisible():
            self.bubble.place_near(anchor, "above")

    def say(self, text: str, ttl: int = 3200) -> None:
        text = text.replace("{t}", self.title)
        self.textbar.reply(text)
        if not self.pet.isVisible():          # never write it to a window that is not up
            self.pet.summon()
        if self.card.isVisible():
            return
        if self.ghost and self.notch.card("Jarvis", text):
            return                              # no cat: the notch is the screen
        self.bubble.say(text.replace("{t}", self.title), ttl)
        self.bubble.place_near(self.pet.cat_rect(), "above")
        self.pet.talk(min(3.0, 0.8 + len(text) / 25))

    def schedule_quip(self) -> None:
        if self.cfg["quips"] and not self.ghost:
            self.quip_timer.start(random.randint(45_000, 110_000))

    def quip(self) -> None:
        if self.pet.isVisible() and not (self.bar.isVisible() or self.card.isVisible()):
            self.say(random.choice(QUIPS))
        self.schedule_quip()

    # ----- command bar --------------------------------------------------
    def open_textbar(self) -> None:
        """The tray's Own text bar: one window, no cat, same submit path."""
        if not self.textbar.open():
            self.open_bar()

    def run_notch_task(self, text: str, mode: str) -> None:
        """Skydive from the island, on the Qt thread."""
        if mode == "stop":
            if self.pilot:
                self.pilot.stop()
            return
        if mode == "camfx":                     # camera effects need the Qt thread
            self.voice_camfx(text)
            return
        try:
            self._handle_pilot(text, False, force="guide" if mode == "guide" else "act")
        except Exception as exc:
            self._notch_finish(f"Skydive couldn't start: {type(exc).__name__}: {exc}")

    def _notch_finish(self, message: str) -> None:
        if getattr(self, "_confirm_panel", None):
            self._confirm_panel.dismiss()        # the run is over, so its question is too
        done = getattr(self, "_notch_done", None)
        if done:
            self._notch_done, self._notch_result = None, message
            done.set()

    def _notch_camfx(self, text: str) -> str:
        """Camera-effects commands typed in the island stay on this PC, never the server."""
        said = wake_phrase(text)[1]
        running = self._camfx is not None
        previewing = running and self._camfx.state == camfx_session.PREVIEW
        cmd = camfx_route.read(said, previewing=previewing, running=running, known=self._camfx_known())
        if cmd is None or (cmd.kind == camfx_route.STOP and not running):
            return ""                           # a bare "stop" with effects off is just chat
        self.bridge.notch_task.emit(said, "camfx")
        return "On it: camera effects."

    def answer_from_notch(self, text: str, mode: str = "") -> str:
        """Runs on the listener's thread: answer what was typed in the notch, and read it out."""
        if mode == "stop":
            self.bridge.notch_task.emit("", "stop")
            return "Stopping."
        if not text:
            return ""
        if mode != "guide" and (reply := self._notch_camfx(text)):
            return reply
        job = quick.plan(text) if mode != "guide" else None        # easy ones skip the screen and the model
        if job and (reply := job()):
            self.bridge.say_aloud.emit(voice.spoken_version(reply, self.vcfg["max_spoken_chars"]))
            return reply
        mail = actions.parse_action(text) if mode != "guide" else None
        if mail and mail.kind == "email":
            ok, reply = actions.run(mail)
            if ok or not reply.startswith(actions.UNSENT):
                self.bridge.say_aloud.emit(voice.spoken_version(reply, self.vcfg["max_spoken_chars"]))
                return reply
            # the draft is open but the shortcut was not safe to press: look at the screen instead
            text, mode = actions.click_send_task(mail.label), "skydive"
        elif mail and mail.kind in ("draft", "need_address"):
            mode = ""
        if mode in ("skydive", "guide"):
            if getattr(self, "_notch_done", None):
                return "I'm still on the last one. Press Stop to cancel it."
            done = self._notch_done = threading.Event()
            self.bridge.notch_task.emit(text, mode)
            return self._notch_result if done.wait(140) else "Still working. Press Stop to cancel."
        act = actions.parse_action(text)
        if act:
            ok, reply = actions.run(act)
        elif not self.brain_ok:
            reply = f"Jarvis server is offline. {self.brain_msg}"
        else:
            reply = guard.scrub(self.client.chat(text + "\n" + guard.NO_INVENTED_LINKS, ""))[0]
        self.bridge.say_aloud.emit(voice.spoken_version(reply, self.vcfg["max_spoken_chars"]))
        return reply

    def _textbar_submit(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.on_typing()
        if not self.brain_ok:
            # The separate bar window can't show a brain problem, so put the answer bar up too.
            self.open_bar()
            self.say(f"Jarvis server is offline. {self.brain_msg}", 6000)
        self.submit(text, spoken=False)

    def open_bar(self) -> None:
        if not self.pet.isVisible():
            return
        if not self.bar.isVisible():
            self.ctx_window = sysinfo.active_window_title()   # read before the bar takes focus
            self.ctx_hwnd = hands.foreground_window()
        self.bubble.hide()
        self.bar.show()
        self.reposition()
        self.bar.activate()

    def _quick(self, text: str, spoken: bool) -> bool:
        """An easy request done straight away, off the Qt thread. Falls back to Skydive if it can't."""
        job = quick.plan(text)
        if not job:
            return False
        self.voice_turn = spoken or self.session.active
        self.bar.hide()

        def work() -> None:
            reply = job()
            if reply:
                self.bridge.say_aloud.emit(voice.spoken_version(reply, self.vcfg["max_spoken_chars"]))
            else:
                self.bridge.notch_task.emit(text, "skydive")

        threading.Thread(target=work, daemon=True).start()
        return True

    def submit(self, text: str, spoken: bool = False) -> None:
        if self._quick(text, spoken):
            return
        notch_on = notch.parse_command(text)
        if notch_on is not None:
            self.voice_turn = spoken or self.session.active
            self.bar.hide()
            self.set_notch(notch_on)
            self.speak("Notch is up." if notch_on else "Notch off.")
            return
        look = look_command(text)
        if look is not None:
            self.voice_turn = spoken or self.session.active
            self.bar.hide()
            self.set_look(look)
            self.speak("Here's the cat." if look else "Cat hidden.")
            return
        if voice.is_start_phrase(text):
            # Without a brain a listening turn ends in an empty transcript, and the reason
            # never gets said. Say it here instead of opening the mic.
            if not self.brain_ok:
                self.bar.hide()
                self.say(f"Jarvis server is offline. {self.brain_msg}", 6000)
                self.turn_over()
                return
            self.bar.hide()
            self.start_conversation()
            return
        if self.voice_camfx(text):
            self.voice_turn = spoken or self.session.active
            self.bar.hide()
            self.turn_over()
            return
        if self._handle_pilot(text, spoken):
            return
        if self.pending_idea and time.time() - self.pending_at < 900 and not text.startswith("@"):
            v = ideas.verdict(text)
            if v:
                self.voice_turn = spoken or self.session.active
                self.bar.hide()
                self.idea_verdict(v)
                return
        if self._handle_overlay_request(text, spoken):
            return
        is_chip = text in CHIP_PROMPTS
        wants_screen = is_chip or bool(re.search(r"\b(screen|on my display|look at this)\b", text, re.I))
        sendable = hands.parse_send(text) if text not in CHIP_PROMPTS else None
        draft_request = text == "@reply"
        text = CHIP_PROMPTS.get(text, text).strip()
        if not text:
            self.turn_over()
            return
        if sendable:
            self.bar.hide()
            self.propose_send(sendable[1])
            self.turn_over()
            return
        act = None if is_chip else actions.parse_action(text)
        self.voice_turn = spoken or self.session.active
        if not is_chip and ideas.is_business_request(text):
            self.pitch_idea()
            return
        if act:                                       # the cat does this itself, no server needed
            self.bar.hide()
            if self.session.active:
                self.session.mark_busy()
            self.pet.set_working(True, 6)
            self.say(act.spoken + "…", 2200)
            threading.Thread(target=self._action_worker, args=(act,), daemon=True).start()
            return
        self.draft_pending = draft_request
        if not self.brain_ok:
            self.say(f"Jarvis server is offline. {self.brain_msg}", 5000)
            self.turn_over()
            return
        if self.session.active:
            self.session.mark_busy()
        self._waiting = True
        msg = text + "\n" + guard.NO_INVENTED_LINKS
        if self.ctx_window:
            msg += f'\n[Context: the window I was in is "{self.ctx_window}"]'
        self.bar.hide()
        self.pet.set_working(True)
        self.say(f"On it, {self.title}.", 2200)
        if wants_screen:
            self.pet.hide()          # keep the cat out of its own screenshot
            QTimer.singleShot(250, lambda: self._grab_and_send(msg))
        else:
            threading.Thread(target=self._chat_worker, args=(msg, ""), daemon=True).start()

    def propose_send(self, message: str, press_enter: bool = True) -> None:
        """Ask before the cat types anything into another app."""
        if not hands.SUPPORTED:
            self.say("I can only type into other apps on Windows so far.", 4500)
            return
        if not self.ctx_hwnd:
            self.say("I lost track of your window. Click into the chat, then call me again.", 4500)
            return
        where = self.ctx_window or "your last window"
        verb = "Type this and press Enter" if press_enter else "Type this"
        self.present({
            "title": "Send this?" if press_enter else "Type this in?",
            "body": f"{verb} in:\n{where}\n\n{message}",
            "buttons": [("Cancel", self.close_card, ""),
                        ("Send" if press_enter else "Type it",
                         lambda m=message, e=press_enter: self.do_send(m, e), "primary")],
        }, urgent=True)

    def do_send(self, message: str, press_enter: bool) -> None:
        hwnd = self.ctx_hwnd
        self.close_card()
        threading.Thread(target=self._send_worker, args=(hwnd, message, press_enter), daemon=True).start()

    def _send_worker(self, hwnd: int, message: str, press_enter: bool) -> None:
        try:
            ok, info = hands.type_into(hwnd, message, press_enter)
        except Exception as exc:
            ok, info = False, f"{type(exc).__name__}: {exc}"
        self.bridge.notice.emit(f"Done, {self.title}." if ok else f"Couldn't, {self.title}: {info}.")

    def _grab_and_send(self, msg: str) -> None:
        png_b64 = ""
        try:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            shot = screen.grabWindow(0)
            if shot.width() > 1920:
                shot = shot.scaledToWidth(1920, Qt.SmoothTransformation)
            raw = QByteArray()
            buf = QBuffer(raw)
            buf.open(QIODevice.WriteOnly)
            shot.save(buf, "PNG")
            png_b64 = base64.b64encode(bytes(raw)).decode()
        except Exception:
            png_b64 = ""
        self.pet.show()
        self.pet.set_working(True)
        threading.Thread(target=self._chat_worker, args=(msg, png_b64), daemon=True).start()

    def _chat_worker(self, msg: str, png_b64: str = "", kind: str = "reply") -> None:
        try:
            screen_text = ""
            if png_b64:
                try:
                    screen_text = self.client.screen_text(png_b64)
                except Exception as exc:
                    msg += f"\n[Screen capture failed: {type(exc).__name__}]"
            reply = self.client.chat(msg, screen_text)
            try:
                reply = guard.scrub(reply)[0]          # drop links that do not exist
            except Exception:
                pass
            self.bridge.reply.emit(kind, reply)
        except Exception as exc:
            self.bridge.reply.emit("error", f"{type(exc).__name__}: {exc}")

    def on_reply(self, kind: str, text: str) -> None:
        self._waiting = False
        self.pet.set_working(False)
        if not self.pet.isVisible():
            return
        if kind == "handoff":
            self.pet.talk(2.5)
            self.present({
                "title": "Handed to Jarvis",
                "body": f"Jarvis is building \"{text}\" on the server now. It keeps going if you close me. Code changes "
                        "still wait for your Allow tap, and I'll tell you what happened next time I'm open.",
                "buttons": [("Close", self.close_card, "primary")],
            })
            self.speak(f"It's with Jarvis now, {self.title}. You can close me.")
            return
        if kind == "handoff_busy":
            self.present({
                "title": "Jarvis is still busy",
                "body": "Jarvis is still working on an earlier idea. Ask again when it's done.",
                "buttons": [("Close", self.close_card, "primary")],
            })
            self.speak(f"Jarvis is still on the last one, {self.title}.")
            return
        if kind == "jobs":
            body, _, spoken = text.rpartition("\n\n")
            self.pet.talk(2.5)
            self.present({"title": "While I was closed", "body": body,
                          "buttons": [("Close", self.close_card, "primary")]})
            jobs.save_seen(jobs.load_seen() | {str(j.get("id")) for j in getattr(self, "finished_jobs", [])})
            self.speak(spoken)
            return
        if kind in ("pitch", "pitch_retry"):
            if ideas.looks_like_pitch(text):
                self.show_pitch(text)
            elif kind == "pitch":
                self.say(f"That wasn't an idea. Asking again, {self.title}.", 3000)
                self.pitch_idea(retry=True)
            else:
                self.show_no_idea(text)
            return
        if self.ghost and not self.draft_pending and self.notch.card("Jarvis", text[:600]):
            self.speak(voice.spoken_version(text, self.vcfg["max_spoken_chars"]) if kind == "reply"
                       else f"Something went wrong, {self.title}.")
            if self.ghost and not self.session.active:
                QTimer.singleShot(8000, self._sleep_ghost)
            return
        self.pet.talk(2.5)
        buttons = [("Copy", lambda t=text: self.app.clipboard().setText(t), "")]
        if kind == "reply" and self.draft_pending and hands.SUPPORTED and self.ctx_hwnd:
            buttons.append(("Type it in", lambda t=text: self.propose_send(t, press_enter=False), ""))
        buttons.append(("Close", self.close_card, "primary"))
        self.draft_pending = False
        self.present({
            "title": "Jarvis" if kind == "reply" else "Something went wrong",
            "body": text,
            "buttons": buttons,
        })
        self.speak(voice.spoken_version(text, self.vcfg["max_spoken_chars"]) if kind == "reply"
                   else f"Something went wrong, {self.title}.")

    # ----- on-demand overlay widgets and the game coach ------------------
    def _announce(self, text: str) -> None:
        """Bubble plus (when voice is on) speech. Also ends the current turn."""
        if self.pet.isVisible() and not self.card.isVisible():
            self.say(text, 4200)
        self.speak(voice.spoken_version(text, self.vcfg["max_spoken_chars"]))

    def _handle_overlay_request(self, text: str, spoken: bool) -> bool:
        """True if the request was a widget or coach request and has been handled here."""
        t = (text or "").strip()
        if not t or t.startswith("@"):
            return False
        coach_cmd = coachmod.parse_coach_command(t)
        if coach_cmd:
            self.voice_turn = spoken or self.session.active
            self.bar.hide()
            self._coach_command(coach_cmd)
            return True
        cmd = widgetspec.parse_widget_command(t)
        if cmd and (self.overlays.count() or cmd[0] == "close_all"):
            self.voice_turn = spoken or self.session.active
            self.bar.hide()
            self._widget_command(cmd)
            return True
        spec = widgetspec.parse_widget_request(t)
        if spec:
            self.voice_turn = spoken or self.session.active
            self.bar.hide()
            self._spawn_widget(spec)
            return True
        if widgetspec.looks_like_widget_request(t) and self.brain_ok:
            self.voice_turn = spoken or self.session.active
            self.bar.hide()
            if self.session.active:
                self.session.mark_busy()
            self.pet.set_working(True, 8)
            self.say(f"Designing that, {self.title}.", 2500)
            threading.Thread(target=self._widget_worker, args=(t,), daemon=True).start()
            return True
        return False

    def _spawn_widget(self, spec: dict) -> None:
        if not self.overlays.spawn(spec):      # spawn() announces itself on success
            self._announce(f"I couldn't build that one, {self.title}.")

    def _widget_worker(self, text: str) -> None:
        try:
            spec = self.client.widget_spec(text)
            self.bridge.widget_spec.emit(spec, "")
        except Exception as exc:
            self.bridge.widget_spec.emit(None, f"{type(exc).__name__}")

    def on_widget_spec(self, spec, err: str) -> None:
        self.pet.set_working(False)
        clean = widgetspec.normalize(spec) if spec else None
        if clean:
            self._spawn_widget(clean)
        else:
            self._announce(f"I couldn't design that one, {self.title}." if not err
                           else f"The server couldn't design that, {self.title}. It may need the latest update.")

    def _widget_command(self, cmd: tuple) -> None:
        verb, hint = cmd
        if verb in ("inc", "dec"):
            ok, msg = self.overlays.bump(hint, 1 if verb == "inc" else -1)
        elif verb == "reset":
            ok, msg = self.overlays.reset(hint)
        elif verb == "close":
            n = self.overlays.close_matching(hint)
            ok, msg = bool(n), "Closed" if n else "I don't see one like that"
        else:
            n = self.overlays.close_all()
            ok, msg = True, f"Cleared {n}" if n else "Nothing was up"
        self._announce(msg if ok else f"Couldn't, {self.title}. {msg}.")

    def _coach_command(self, cmd: tuple) -> None:
        kind = cmd[0]
        if kind == "stop":
            if self.coach.active:
                self.coach.stop("user")
            else:
                self._announce(f"Coach wasn't on, {self.title}.")
            return
        if not self.brain_ok:
            self._announce(f"Jarvis server is offline, so I can't coach. {self.brain_msg}")
            return
        if kind == "start" or not self.coach.active:
            game = cmd[1] if kind == "start" else ""
            fast = bool(getattr(self.coach, "fast", False))
            every = cmd[2] if kind == "start" else None
            if not fast:
                every = every or (self.cfg.get("coach") or {}).get("interval_seconds")
            self.overlays.open_coach(game)
            self.coach.start(game, every)
            if kind == "start":
                if fast:
                    self._announce(f"Coach is on{' for ' + game if game else ''}, {self.title}. Waking my PC now, the "
                                   f"first time takes a few minutes. Then I'll watch at {self.coach.fps:g} frames a second "
                                   f"and only speak up when it matters. Close the coach window or say stop coaching to end it.")
                else:
                    self._announce(f"Coach is on{' for ' + game if game else ''}, {self.title}. I'll check your screen "
                                   f"every {self.coach.interval} seconds and only speak up when it matters. "
                                   f"Close the coach window or say stop coaching to end it.")
                return
        self.overlays.coach_text("Looking\u2026")
        self.coach.ask(cmd[1])
        self.turn_over()

    def on_coach_action(self, name: str) -> None:
        if name == "pause":
            self.coach.set_paused(self.overlays.coach_paused())
            self.overlays.coach_text("Paused. I'm not looking at your screen." if self.coach.paused else "Back on.")
        elif name == "ask":
            self.overlays.coach_text("Looking\u2026")
            self.coach.ask("What is the single most important thing I should do right now?")

    def on_coach_tip(self, text: str, kind: str) -> None:
        self.overlays.coach_text(text)
        if kind != "status" and (self.cfg.get("coach") or {}).get("speak", True) and self.speaker.available \
                and not self.shutting_down:
            self.speaker.speak(voice.spoken_version(text, 160))

    def on_coach_ended(self, why: str) -> None:
        w = self.overlays.coach_window()
        if w:
            self.overlays.close(w.wid)
        if not self.shutting_down and why == "user":
            self._announce(f"Coach off, {self.title}.")

    def _grab_frame_b64(self) -> str:
        """One downsized frame of the screen under the mouse, for the coach. Runs on the UI thread."""
        try:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            shot = screen.grabWindow(0)
            if shot.isNull():
                return ""
            if shot.width() > 1280:
                shot = shot.scaledToWidth(1280, Qt.TransformationMode.SmoothTransformation)
            raw = QByteArray()
            buf = QBuffer(raw)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            shot.save(buf, "PNG")
            return base64.b64encode(bytes(raw)).decode()
        except Exception:
            return ""

    def _grab_fast_frame(self, width: int = 448):
        """For the fast coach: (small JPEG base64, 32x18 grayscale thumbnail bytes) of the screen under the mouse.
        JPEG at 448px is about 20 KB, so it travels in milliseconds. Runs on the UI thread."""
        try:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            shot = screen.grabWindow(0)
            if shot.isNull():
                return None
            small = shot if shot.width() <= width else shot.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
            thumb = small.scaled(32, 18, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.FastTransformation).toImage()
            thumb = thumb.convertToFormat(QImage.Format.Format_Grayscale8)
            sig = bytes(thumb.constBits())[:32 * 18]
            raw = QByteArray()
            buf = QBuffer(raw)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            small.save(buf, "JPG", 70)
            return base64.b64encode(bytes(raw)).decode(), sig
        except Exception:
            return None

    # ----- business ideas: pitch, verdict, build --------------------------
    def pitch_idea(self, retry: bool = False) -> None:
        if not self.brain_ok:
            self.say(f"Jarvis server is offline. {self.brain_msg}", 5000)
            self.turn_over()
            return
        if self.session.active:
            self.session.mark_busy()
        self.bar.hide()
        self.pet.set_working(True)
        self.say(f"Thinking of one worth your time, {self.title}.", 3000)
        msg = ideas.pitch_prompt(self.passed_ideas, strict=retry) + "\n" + guard.NO_INVENTED_LINKS
        kind = "pitch_retry" if retry else "pitch"
        threading.Thread(target=self._chat_worker, args=(msg, "", kind), daemon=True).start()

    def show_pitch(self, text: str) -> None:
        self.pending_idea, self.pending_at = text, time.time()
        self.pet.talk(2.5)
        self.present({
            "title": "Business idea",
            "body": text,
            "buttons": [("No", lambda: self.idea_verdict("no"), ""),
                        ("Another", lambda: self.idea_verdict("another"), ""),
                        ("Build it", lambda: self.idea_verdict("yes"), "primary")],
        })
        self.speak(voice.spoken_version(text, self.vcfg["max_spoken_chars"]) + " Want me to build it, try another, or drop it?")

    def _build_worker(self, msg: str, title: str) -> None:
        """Hand the build to the server so it keeps going if the cat is closed. Old servers get the foreground path."""
        try:
            self.client.start_build(msg, title)
            self.bridge.reply.emit("handoff", title)
            return
        except Exception as exc:
            if getattr(getattr(exc, "response", None), "status_code", None) == 409:
                self.bridge.reply.emit("handoff_busy", title)
                return
        self._chat_worker(msg, "", "reply")           # no hand-off route on this server, or it was unreachable

    def _report_worker(self) -> None:
        """Tell the user about builds that finished while the cat was closed."""
        try:
            finished = jobs.unseen_finished(self.client.jobs(), jobs.load_seen())
        except Exception:
            return
        if finished:
            self.finished_jobs = finished
            body, spoken = jobs.report(finished, self.title)
            self.bridge.reply.emit("jobs", body + "\n\n" + spoken)

    def show_no_idea(self, text: str) -> None:
        """Jarvis answered twice without a real pitch: show what it said, offer no Build it button."""
        self.pending_idea = ""
        route = str(getattr(self.client, "last_route", "") or "")
        self.pet.talk(2.5)
        self.present({
            "title": "No idea came back",
            "body": ("Jarvis didn't return an idea, so there's nothing to build. This is what it said instead:\n\n" + text
                     + (f"\n\n[server route: {route}]" if route else "")),
            "buttons": [("Copy", lambda t=text: self.app.clipboard().setText(t), ""),
                        ("Try again", lambda: (self.close_card(), self.pitch_idea()), ""),
                        ("Close", self.close_card, "primary")],
        })
        self.speak(f"Jarvis didn't come back with an idea, {self.title}. Ask me again and I'll retry.")

    def idea_verdict(self, verdict: str) -> None:
        idea, self.pending_idea = self.pending_idea, ""
        self.close_card()
        if not idea:
            return
        if verdict == "yes":
            if not self.brain_ok:
                self.say(f"Jarvis server is offline. {self.brain_msg}", 5000)
                self.turn_over()
                return
            if self.session.active:
                self.session.mark_busy()
            self.pet.set_working(True)
            self.say(f"On it. You'll get an Allow card before any code changes, {self.title}.", 4000)
            self.speak(f"Starting. You'll get an Allow card before any code changes, {self.title}.")
            msg = ideas.build_prompt(idea) + "\n" + guard.NO_INVENTED_LINKS
            threading.Thread(target=self._build_worker, args=(msg, ideas.idea_title(idea)), daemon=True).start()
        elif verdict == "another":
            self.passed_ideas.append(ideas.idea_title(idea))
            self.pitch_idea()
        else:
            self.passed_ideas.append(ideas.idea_title(idea))
            self.say("Dropped. Ask me again anytime.", 2500)
            self.speak(f"Dropped, {self.title}.")

    def voice_down(self) -> None:
        if self.listener:
            self.listener.start_capture()
        else:
            self.say("no mic access", 2500)

    def voice_up(self) -> None:
        if not self.listener:
            return
        wav = self.listener.stop_capture()
        if not wav:
            self.say("too short, hold a bit longer", 2500)
            return
        self.say("listening…", 4000)
        self._stt_handsfree = False
        threading.Thread(target=self._stt_worker, args=(wav,), daemon=True).start()

    def _stt_worker(self, wav: bytes) -> None:
        self._stt_error = ""
        try:
            text = self.client.transcribe(wav)
        except Exception as exc:
            # keep the reason: an empty string alone is indistinguishable from silence
            self._stt_error = f"{type(exc).__name__}: {exc}"
            if not self.brain_ok:
                self._stt_error = f"Jarvis server is offline. {self.brain_msg}"
            text = ""
        self.bridge.transcript.emit(text)

    def on_transcript(self, text: str) -> None:
        if self._stt_handsfree and not self.session.active:
            return          # the conversation ended (typing, hide, stop) while this clip was being transcribed
        if not text:
            why = (getattr(self, "_stt_error", "") or "").strip()
            if not why and self._stt_handsfree:
                self.turn_over()        # open mic picked up a noise, not words: keep listening, say nothing
                return
            self.say(why if why else "didn't catch that", 6000 if why else 2500)
            if why:
                self.speak(why)
            self.turn_over()
            return
        talking = time.monotonic() < getattr(self, "_skydive_until", 0.0)
        if talking or (self.pilot and self.pilot.busy):
            if _SKYDIVE_STOP.match(wake_phrase(text)[1]):
                self._skydive_until = 0.0
                if self.pilot and self.pilot.busy:
                    self.pilot.stop()
                self.turn_over()
                return
        if self.session.active:
            kind = voice.stop_kind(text)
            if kind == "end":
                self._skydive_until = 0.0
                self.session.end("done")
                self.speaker.speak(f"Okay {self.title}, I'll be here.")
                return
            if kind == "hush":
                self.speaker.stop()
                self.turn_over()
                return
        if (self._stt_handsfree and not re.search(r"\bj[ae]rv[ie]s\b", text, re.I)
                and time.monotonic() >= getattr(self, "_named_until", 0.0) and not talking):
            self.turn_over()                    # not said to Jarvis: no reply, no thinking
            return
        wants_cat, text = wake_phrase(text)
        if text:
            self._named_until = 0.0
        if wants_cat:
            self.show_cat()
        if not text:
            self.turn_over()
            return
        if self.voice_camfx(text):
            self.turn_over()
            return
        if self._voice_skydive(text, talking):
            return
        self.submit(text, spoken=True)

    def _voice_skydive(self, text: str, talking: bool) -> bool:
        """"Skydive" by voice: what follows it, or the next thing said, is a task for Skydive."""
        called = _SKYDIVE_CALL.match(text)
        if not called and not talking:
            return False
        task = text[called.end():].strip() if called else text
        self._skydive_until = time.monotonic() + SKYDIVE_LISTEN_S
        if not task:
            self.voice_turn = True
            self.speak("Skydive here. What should I do?")
            return True
        if self.pilot and self.pilot.busy:        # chatter while it works is not a new task
            self.turn_over()
            return True
        if not self._quick(task, True):
            self._handle_pilot(task, True, force="act")
            self.turn_over()
        return True

    # ----- hands-free conversation --------------------------------------
    def _utterance(self, wav: bytes) -> None:
        """A full spoken sentence arrived from the mic thread. Transcribe it off that thread."""
        self._stt_handsfree = True
        threading.Thread(target=self._stt_worker, args=(wav,), daemon=True).start()

    def on_typing(self, _text: str = "") -> None:
        """The keyboard is in use: close the open mic so key clicks are not heard as speech."""
        if self.session.active:
            self.session.end("typing")

    def start_conversation(self) -> None:
        if self.session.active or not self.pet.isVisible():
            return
        if not self.listener:
            self.say("I can't hear you, no mic access", 3500)
            return
        self.session.start()
        self.say(f"I'm listening, {self.title}. Say \"that's all\" when you're done.", 3800)

    def on_voice_end(self, reason: str) -> None:
        if self.ghost:
            QTimer.singleShot(8000, self._sleep_ghost)
        if reason == "idle" and self.pet.isVisible():
            self.say("Went quiet. Say \"let's talk\" or clap if you need me.", 4000)
        elif reason == "done":
            return
        elif reason == "stopped" and self.pet.isVisible():
            self.say("Not listening.", 1800)

    def speak(self, text: str) -> None:
        """Read text aloud if the turn was spoken (or voice is set to always, the default). Always ends the turn."""
        mode = self.vcfg["speak"]
        wanted = mode is True or mode == "always" or (mode == "auto" and (self.voice_turn or self.session.active))
        if wanted and text and self.speaker.available and not self.shutting_down:
            if self.session.active:      # speaking alone must not open a conversation and the mic
                self.session.speaking_started()
            if self.speaker.speak(text, lambda: self.bridge.speech_done.emit()):
                return
        self.turn_over()

    def on_speech_done(self) -> None:
        self.turn_over()

    def turn_over(self) -> None:
        """Back to listening, if a conversation is running."""
        if self.session.active:
            self.session.resume()

    def _watch(self) -> None:
        if self.session.watchdog():
            self.say("That one got stuck. I'm listening again.", 3500)

    def _action_worker(self, act) -> None:
        try:
            ok, msg = actions.run(act)
        except Exception as exc:
            ok, msg = False, f"{type(exc).__name__}: {exc}"
        self.bridge.action_done.emit(ok, msg)

    def on_action_done(self, ok: bool, msg: str) -> None:
        self.pet.set_working(False)
        if self.pet.isVisible():
            self.pet.talk(2.0)
            self.say(f"{msg}, {self.title}." if ok else f"Couldn't, {self.title}: {msg}.", 3500)
        self.speak(msg)

    # ----- live screen watching ----------------------------------------
    def _cat_rects(self) -> list:
        return [w.geometry() for w in (self.pet, self.bubble, self.card, self.bar) if w.isVisible()]

    def on_screen_settled(self) -> None:
        """The screen changed and then held still. Keep the frame; no server call yet."""
        if self.shutting_down or not self.pet.isVisible():
            return
        png_b64 = self.watcher.grab_png_b64()
        if not png_b64:
            return
        self.settled_png_b64, self.settled_at = png_b64, time.time()
        if self.watcher.debug:
            print(f"  watcher : settled screen captured ({len(png_b64) // 1024} KB)")

    # ----- cards: replies, approvals, nudges ---------------------------
    def present(self, item: dict, urgent: bool = False) -> None:
        if self.current and urgent and not self.current.get("urgent"):
            self.queue.insert(0, self.current)
        elif self.current:
            self.queue.append(item)
            return
        item["urgent"] = urgent
        self.current = item
        self.bubble.hide()
        self.card.configure(item["title"], item["body"], item["buttons"],
                            mono=item.get("mono", False), key=item.get("key"))
        self.card.show()
        self.reposition()

    def close_card(self) -> None:
        self.card.hide()
        self.current = None
        if self.queue:
            self.present(self.queue.pop(0), urgent=False)
        elif self.ghost:
            QTimer.singleShot(8000, self._sleep_ghost)

    def _load_pending(self) -> None:
        try:
            self.bridge.approval_event.emit("snapshot", self.client.pending())
        except Exception:
            pass

    def on_approval_event(self, event: str, data: dict) -> None:
        if event == "snapshot":
            for entry in data.get("pending", []):
                self.add_approval(entry)
        elif event == "approval":
            self.add_approval(data)
        elif event == "resolved":
            rid = data.get("id")
            self.queue = [q for q in self.queue if q.get("key") != rid]
            if self.current and self.current.get("key") == rid:
                self.close_card()
        elif event == "step":
            if self.pet.isVisible() and time.time() - self.last_step > 1.0 and not self.card.isVisible():
                self.last_step = time.time()
                self.pet.set_working(True, 2.5)
                self.say(str(data.get("title", ""))[:90], 2200)

    def add_approval(self, e: dict) -> None:
        if not self.pet.isVisible():
            return
        aid = e.get("id")
        if (self.current and self.current.get("key") == aid) or any(q.get("key") == aid for q in self.queue):
            return
        buttons = []
        if e.get("options"):
            for opt in e["options"]:
                buttons.append((str(opt), lambda o=opt, i=aid: self.respond(i, "answer", o), ""))
            buttons.append(("Skip", lambda i=aid: self.respond(i, "decide", "deny"), "danger"))
        else:
            buttons.append(("Deny", lambda i=aid: self.respond(i, "decide", "deny"), "danger"))
            if e.get("canAlways"):
                buttons.append(("Always", lambda i=aid: self.respond(i, "decide", "always"), ""))
            buttons.append(("Allow", lambda i=aid: self.respond(i, "decide", "allow"), "primary"))
        self.present({
            "title": e.get("title") or "Jarvis needs your OK",
            "body": e.get("detail") or "",
            "mono": str(e.get("detail", "")).startswith("$"),
            "key": aid, "buttons": buttons,
        }, urgent=True)
        self.pet.talk(2.0)

    def respond(self, aid: str, how: str, value: str) -> None:
        self.close_card()
        threading.Thread(target=self._respond_worker, args=(aid, how, value), daemon=True).start()

    def _respond_worker(self, aid: str, how: str, value: str) -> None:
        try:
            ok, err = (self.client.answer(aid, value) if how == "answer" else self.client.decide(aid, value))
            if not ok:
                self.bridge.reply.emit("error", err or "That request already expired.")
        except Exception as exc:
            self.bridge.reply.emit("error", f"{type(exc).__name__}: {exc}")

    def poll_nudge(self) -> None:
        if not (self.pet.isVisible() or self.cfg["proactive"]["wake"]) or not self.brain_ok:
            return
        threading.Thread(target=self._nudge_worker, daemon=True).start()
        threading.Thread(target=self._reminder_tile, daemon=True).start()

    def _reminder_tile(self) -> None:
        """The account's next reminder, as the island's one live tile."""
        tile = getattr(self.bridge, "tile", None)      # the Tk notch has no tiles
        if tile is None:
            return
        account = (self.cfg.get("user") or self.cfg.get("owner_user") or "").strip()
        if not account:
            return
        try:
            items = self.client.reminders(account, self.cfg.get("timezone") or "")
        except Exception:
            return
        if not items:
            tile("reminder", "Next reminder", "none", "")
            return
        first = items[0] or {}
        when = str(first.get("dueAt") or "")
        if when.isdigit():
            when = time.strftime("%H:%M", time.localtime(int(when) / 1000))
        tile("reminder", str(first.get("label") or "Reminder")[:28], when, "from your account")

    def _nudge_worker(self) -> None:
        try:
            text = self.client.nudge()
            if text:
                self.bridge.nudge.emit(text)
        except Exception:
            pass

    def on_nudge(self, text: str) -> None:
        if text == self.last_nudge:
            return
        self.last_nudge = text
        if not self.pet.isVisible():
            self.summon()
        self.present({
            "title": "Jarvis noticed",
            "body": text,
            "buttons": [("Not now", self.close_card, ""),
                        ("Hand it off", lambda t=text: (self.close_card(),
                                                        self.submit(f"Take care of this for me: {t}")), "primary")],
        })

    # ----- shutdown -----------------------------------------------------
    def shutdown(self) -> None:
        if self.shutting_down:
            return
        self.shutting_down = True
        print("\n  powering down…")
        if self.bridge_srv:
            self.bridge_srv.shutdown()
        self.notch.stop()
        if self.ask_server:
            self.ask_server.shutdown()
        self.textbar.stop()
        self.session.end("shutdown")
        self.coach.stop("shutdown")
        self.overlays.shutdown()
        self.watch_timer.stop()
        self.watcher.stop()
        if self.listener:
            self.listener.stop()
        if self.stream:
            self.stream.stop()
        for w in (self.bar, self.card):
            w.hide()
        self.quip_timer.stop()
        self.nudge_timer.stop()
        if self.pet.isVisible():
            self.pet.set_sleeping(True)
            self.bubble.hide()
            self.say(f"Later, {self.title}.", 1200)
        QTimer.singleShot(1100, self._finish)
        failsafe = threading.Timer(8.0, lambda: os._exit(0))    # never leave the terminal hanging
        failsafe.daemon = True                                  # but don't delay a clean exit
        failsafe.start()

    def _finish(self) -> None:
        self.server.shutdown()
        self.app.quit()
