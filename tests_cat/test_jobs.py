import requests

from tests_cat.test_controller import wait
from tests_cat.test_controller_voice import make
from tests_cat.test_ideas import buttons, pitch

from jarvis_cat import jobs


class FakeResponse:
    def __init__(self, status):
        self.status_code = status


def pitched(ctrl):
    ctrl.client.chat = lambda msg, screen="": (ctrl.client.sent.append(msg), pitch())[1]
    ctrl.submit("find more ways for me to earn money")
    assert wait(lambda: ctrl.current and ctrl.current["title"] == "Business idea")


def test_unseen_finished_skips_running_and_already_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.config, "LOG_DIR", tmp_path)
    all_jobs = [{"id": "a", "status": "done"}, {"id": "b", "status": "running"}, {"id": "c", "status": "failed"},
                {"id": "d", "status": "interrupted"}]
    jobs.save_seen({"c"})
    assert [j["id"] for j in jobs.unseen_finished(all_jobs, jobs.load_seen())] == ["a", "d"]
    assert jobs.load_seen() == {"c"}


def test_report_names_every_outcome():
    body, spoken = jobs.report([{"title": "Pet Prints", "status": "done", "summary": "Listed three mock-ups."},
                                {"title": "Logo Packs", "status": "failed", "summary": "Groq rate limit."}], "Sir")
    assert "Pet Prints: Jarvis finished its turn." in body and "Listed three mock-ups." in body
    assert "Logo Packs: it failed." in body and spoken.startswith("Sir, ")


def test_yes_hands_the_build_to_the_server_and_does_not_wait_in_the_foreground():
    ctrl = make()
    handed = []
    ctrl.client.start_build = lambda msg, title: (handed.append((msg, title)), "job1")[1]
    pitched(ctrl)
    n = len(ctrl.client.sent)
    buttons(ctrl)["Build it"]()
    assert wait(lambda: handed and ctrl.current and ctrl.current["title"] == "Handed to Jarvis")
    assert "I like this idea" in handed[0][0] and "Allow card" in handed[0][0] and handed[0][1] == "Pet Photo Prints"
    assert len(ctrl.client.sent) == n                         # no foreground chat turn
    assert "close me" in ctrl.current["body"]


def test_busy_server_says_so_and_does_not_start_a_second_build():
    ctrl = make()

    def busy(msg, title):
        raise requests.HTTPError(response=FakeResponse(409))
    ctrl.client.start_build = busy
    pitched(ctrl)
    n = len(ctrl.client.sent)
    buttons(ctrl)["Build it"]()
    assert wait(lambda: ctrl.current and ctrl.current["title"] == "Jarvis is still busy")
    assert len(ctrl.client.sent) == n


def test_old_or_unreachable_server_falls_back_to_the_foreground_build():
    ctrl = make()

    def down(msg, title):
        raise requests.ConnectionError("no route")
    ctrl.client.start_build = down
    pitched(ctrl)
    n = len(ctrl.client.sent)
    buttons(ctrl)["Build it"]()
    assert wait(lambda: len(ctrl.client.sent) == n + 1) and "I like this idea" in ctrl.client.sent[-1]


def test_jobs_that_finished_while_closed_are_reported_once(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.config, "LOG_DIR", tmp_path)
    ctrl = make()
    ctrl.client.jobs = lambda: [{"id": "j1", "title": "Pet Prints", "status": "done", "summary": "Started the site."}]
    ctrl._report_worker()
    assert wait(lambda: ctrl.current and ctrl.current["title"] == "While I was closed")
    assert "Pet Prints" in ctrl.current["body"] and "Started the site." in ctrl.current["body"]
    assert wait(lambda: "j1" in jobs.load_seen())
    ctrl.current = None
    ctrl._report_worker()
    assert ctrl.current is None                              # already told you
