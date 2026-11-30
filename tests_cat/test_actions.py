import sys

import pytest

from jarvis_cat import actions
from jarvis_cat.actions import Action, parse_action as P


def kind(text):
    a = P(text)
    return (a.kind, a.label) if a else None


def test_pictures_in_every_phrasing():
    assert kind("show me pictures of a pangolin") == ("images", "pangolin")          # article dropped
    assert kind("tony stark pictures") == ("images", "tony stark")
    assert kind("hey jarvis can you please show me images of tony stark") == ("images", "tony stark")
    assert kind("find photos of the eiffel tower") == ("images", "eiffel tower")
    assert kind("pictures of golden retrievers") == ("images", "golden retrievers")


def test_pictures_asked_with_an_article_before_the_word():
    assert kind("show me a picture of tony stark") == ("images", "tony stark")
    assert kind("show me an image of tony stark") == ("images", "tony stark")
    assert kind("show me a photo of the eiffel tower") == ("images", "eiffel tower")
    assert kind("find me a pic of iron man") == ("images", "iron man")
    assert kind("show me the picture of tony stark") == ("images", "tony stark")


def test_find_me_searches_for_the_thing_not_for_me():
    assert kind("find me a plumber") == ("search", "plumber")
    assert kind("find me the best laptop under 500") == ("search", "best laptop under 500")
    assert kind("find me plumbers near me") == ("search", "plumbers near me")
    assert kind("find me") is None


def test_open_a_site_and_play_something_is_one_local_action():
    assert kind("open youtube and play lofi music") == ("youtube", "lofi music")
    assert kind("open youtube, play lofi beats") == ("youtube", "lofi beats")
    assert kind("go to youtube then play lofi music on youtube") == ("youtube", "lofi music")
    assert kind("launch the youtube app and search for cats") == ("youtube", "cats")
    assert kind("open spotify and play jazz") == ("site", "jazz")
    assert kind("open youtube and play") is None


def test_pictures_without_a_subject_or_as_a_question_go_to_jarvis():
    assert P("show me pictures") is None
    assert P("find pictures") is None
    assert P("how do I take pictures at night") is None
    assert P("what are pictures") is None


def test_image_url_is_a_search_never_an_invented_file():
    a = P("show me pictures of tony stark")
    assert a.target == "https://www.google.com/search?tbm=isch&q=tony+stark"
    assert "example.com" not in a.target and not a.target.endswith(".jpg")


def test_youtube_and_search():
    assert kind("play lofi beats on youtube") == ("youtube", "lofi beats")
    assert kind("search youtube for cat videos") == ("youtube", "cat videos")
    assert kind("play despacito") == ("youtube", "despacito")
    assert kind("search for best ramen in portland") == ("search", "best ramen in portland")
    assert kind("google python asyncio") == ("search", "python asyncio")
    assert kind("look up how to tie a tie") == ("search", "how to tie a tie")


def test_open_sites_including_spoken_dot_com():
    assert P("open youtube dot com").target == "https://youtube.com"
    assert P("open youtube").target == "https://www.youtube.com"
    assert P("go to github.com").target == "https://github.com"
    assert P("take me to the reddit website").target == "https://www.reddit.com"


def test_open_apps_and_the_fixed_phrases_that_must_not_be_swallowed():
    assert kind("open notepad") == ("app", "notepad")
    assert kind("launch chrome") == ("app", "chrome")
    for ordinary in ("open the pod bay doors", "what's the weather", "tell me a joke",
                     "text this person hi", "find how do magnets work", "write me a poem"):
        assert P(ordinary) is None, ordinary


def test_queries_are_quoted_not_interpolated():
    a = P('search for cats & dogs; rm -rf / "now"')
    assert a.kind == "search" and "&" not in a.target.split("q=", 1)[1] and ";" not in a.target.split("q=", 1)[1]


def test_run_opens_browser_for_web_actions():
    seen = []
    ok, msg = actions.run(P("show me pictures of tony stark"), opener=lambda u: seen.append(u) or True)
    assert ok and seen and msg == "Here are pictures of tony stark"
    ok, msg = actions.run(P("open youtube"), opener=lambda u: False)
    assert not ok and "browser" in msg


def test_run_falls_back_to_the_website_when_the_app_is_missing(monkeypatch):
    monkeypatch.setattr(actions, "_launch_app", lambda name: (False, "I couldn't find spotify on this machine"))
    seen = []
    ok, msg = actions.run(Action("app", "spotify", "spotify", "x"), opener=lambda u: seen.append(u) or True)
    assert ok and seen == ["https://open.spotify.com"]


def test_unknown_app_says_so_instead_of_running_anything():
    ok, msg = actions.run(Action("app", "definitelynotanapp", "x", "x"))
    assert not ok and "definitelynotanapp" in msg


PAGE = ('{"channelRenderer":{"channelId":"UCaaaaaaaaaaaaaaaaaaaaaa"}} '
        '{"videoRenderer":{"videoId":"jfKfPfyJRdk","title":"lofi"}} '
        '{"videoRenderer":{"videoId":"5qap5aO4i9A","title":"other"}}')


def test_first_video_url_uses_only_a_video_youtube_returned():
    seen = []
    url = actions.first_video_url("lofi music", fetch=lambda u: seen.append(u) or PAGE)
    assert url == "https://www.youtube.com/watch?v=jfKfPfyJRdk"          # channel skipped, first video taken
    assert seen == ["https://www.youtube.com/results?search_query=lofi+music"]


def test_first_video_url_is_none_when_youtube_cannot_be_read():
    def boom(_u):
        raise OSError("offline")
    assert actions.first_video_url("lofi", fetch=boom) is None
    assert actions.first_video_url("lofi", fetch=lambda u: "<html>no videos here</html>") is None
    assert actions.first_video_url("lofi", fetch=lambda u: "") is None


def test_run_plays_the_first_video_for_a_youtube_action():
    seen = []
    act = P("open youtube and play lofi music")
    ok, msg = actions.run(act, opener=lambda u: seen.append(u) or True,
                          resolver=lambda q: "https://www.youtube.com/watch?v=jfKfPfyJRdk" if q == "lofi music" else None)
    assert ok and msg == "Playing lofi music on YouTube"
    assert seen == ["https://www.youtube.com/watch?v=jfKfPfyJRdk"]


def test_run_falls_back_to_the_results_page_when_no_video_is_found():
    seen = []
    ok, msg = actions.run(P("play lofi music"), opener=lambda u: seen.append(u) or True, resolver=lambda q: None)
    assert ok and "results for lofi music" in msg
    assert seen == ["https://www.youtube.com/results?search_query=lofi+music"]
    ok, msg = actions.run(P("play lofi music"), opener=lambda u: False, resolver=lambda q: None)
    assert not ok and "browser" in msg
