#!/usr/bin/env python3
"""Tests for generate_announcements.py. Run:  python3 tools/test_generate_announcements.py

Everything runs in a temporary copy of the site layout; no real file is touched.

© 2026 Studio Graphē One Ltd
"""
import datetime as dt
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_announcements as g  # noqa: E402

REAL_LANGUAGES = json.loads((Path(__file__).resolve().parent / "app_languages.json").read_text(encoding="utf-8"))["languages"]
TODAY = dt.date(2026, 11, 10)
NOW = "2026-11-10T09:00:00Z"


def post_text(pid="2026-11-05-weekly", published="2026-11-05", expires="2026-12-05", languages=None,
              platforms="macos, ios, windows, android", audience="all", action="none", target="",
              min_version="", max_version="", kind="weekly", title=None, body=None, extra="",
              languages_field=None, theme=None):
    languages = REAL_LANGUAGES if languages is None else languages
    text = (f"---\nid: {pid}\nkind: {kind}\npublished: {published}\nexpires: {expires}\n"
            f"platforms: {platforms}\nminVersion: {min_version}\nmaxVersion: {max_version}\n"
            f"audience: {audience}\n"
            + (f"languages: {languages_field}\n" if languages_field is not None else "")
            + (f"theme: {theme}\n" if theme is not None else "")
            + f"action: {action}\ntarget: {target}\n---\n\n")
    for code in languages:
        text += f"[{code}]\n{title or 'Title ' + code}\n\n{body or 'Body for ' + code + '.'}\n\n"
    return text + extra


class Site:
    """A throwaway site layout with the real language list."""
    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "tools").mkdir()
        (self.root / "announcements").mkdir()
        (self.root / "tools" / "app_languages.json").write_text(
            json.dumps({"languages": REAL_LANGUAGES, "languageFilterMinVersion": "2.3.3"}), encoding="utf-8")

    def add(self, name, text):
        (self.root / "announcements" / name).write_text(text, encoding="utf-8")

    def run(self, **kw):
        return g.run(self.root, kw.pop("today", TODAY), NOW, **kw)

    def feed(self):
        return json.loads((self.root / "docs/ScriptureStudy/resources/announcements/announcements.json")
                          .read_text(encoding="utf-8"))

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def written(self):
        return (self.root / "docs").exists()


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.site = Site()

    def tearDown(self):
        self.site.dir.cleanup()

    def assertRejected(self, fragment):
        errors, written = self.site.run()
        self.assertTrue(any(fragment in e for e in errors), f"expected {fragment!r} in {errors}")
        self.assertEqual(written, [])
        self.assertFalse(self.site.written(), "nothing may be written when a post is invalid")

    # ---- the empty feed
    def test_no_posts_writes_an_empty_feed(self):
        errors, written = self.site.run()
        self.assertEqual(errors, [])
        self.assertEqual(len(written), 3)
        feed = self.site.feed()
        self.assertEqual((feed["schema"], feed["items"], feed["generated"]), (1, [], NOW))
        self.assertIn("No announcements yet.", self.site.read("docs/ScriptureStudy/news.html"))
        ET.fromstring(self.site.read("docs/ScriptureStudy/resources/announcements/feed.xml"))

    def test_templates_and_underscore_files_are_ignored(self):
        self.site.add("_TEMPLATE.md", "not a post")
        self.assertEqual(self.site.run()[0], [])

    # ---- a valid post
    def test_valid_post_carries_every_language_in_order(self):
        self.site.add("2026-11-05-weekly.md", post_text())
        self.assertEqual(self.site.run()[0], [])
        item = self.site.feed()["items"][0]
        self.assertEqual(list(item["title"]), REAL_LANGUAGES)
        self.assertEqual(list(item["body"]), REAL_LANGUAGES)
        self.assertEqual(item["platforms"], ["macos", "ios", "windows", "android"])
        self.assertEqual(item["action"], {"type": "none", "target": None})
        self.assertIsNone(item["minVersion"])
        self.assertEqual(item["audience"], "all")

    def test_platform_list_is_normalised_and_versions_kept(self):
        self.site.add("2026-11-05-weekly.md",
                      post_text(platforms="windows, macos", min_version="2.4", audience="basic"))
        self.site.run()
        item = self.site.feed()["items"][0]
        self.assertEqual(item["platforms"], ["macos", "windows"])
        self.assertEqual((item["minVersion"], item["audience"]), ("2.4", "basic"))

    def test_trial_and_expired_audiences_are_accepted(self):
        for name, audience in (("2026-11-05-weekly.md", "trial"), ("2026-11-06-weekly.md", "expired")):
            self.site.add(name, post_text(pid=name[:-3], audience=audience))
        self.site.run()
        audiences = {i["id"]: i["audience"] for i in self.site.feed()["items"]}
        self.assertEqual(audiences, {"2026-11-05-weekly": "trial", "2026-11-06-weekly": "expired"})

    # ---- themes
    def test_theme_is_carried_into_the_feed_and_standard_is_null(self):
        for name, theme in (("2026-11-05-weekly.md", "update"), ("2026-11-06-weekly.md", "new"),
                            ("2026-11-07-weekly.md", "standard"), ("2026-11-08-weekly.md", None)):
            self.site.add(name, post_text(pid=name[:-3], theme=theme))
        self.assertEqual(self.site.run()[0], [])
        themes = {i["id"]: i["theme"] for i in self.site.feed()["items"]}
        self.assertEqual(themes, {"2026-11-05-weekly": "update", "2026-11-06-weekly": "new",
                                  "2026-11-07-weekly": None, "2026-11-08-weekly": None})

    def test_an_unknown_theme_is_refused(self):
        self.site.add("2026-11-05-weekly.md", post_text(theme="sparkly"))
        self.assertRejected("theme 'sparkly'")

    # ---- posts for chosen languages
    def test_a_post_for_chosen_languages_needs_only_those_texts_and_English(self):
        self.site.add("2026-11-05-weekly.md", post_text(
            languages=["en", "he"], languages_field="he", min_version="2.3.3"))
        self.assertEqual(self.site.run()[0], [])
        item = self.site.feed()["items"][0]
        self.assertEqual(item["languages"], ["he"])
        self.assertEqual(list(item["title"]), ["en", "he"])
        self.assertEqual(list(item["body"]), ["en", "he"])
        self.assertIn("For readers of Hebrew only.", self.site.read("docs/ScriptureStudy/news.html"))

    def test_a_post_for_every_language_is_the_same_as_no_restriction(self):
        self.site.add("2026-11-05-weekly.md", post_text(languages_field=", ".join(REAL_LANGUAGES)))
        self.assertEqual(self.site.run()[0], [])
        self.assertIsNone(self.site.feed()["items"][0]["languages"])

    def test_a_post_with_no_languages_field_has_none_in_the_feed(self):
        self.site.add("2026-11-05-weekly.md", post_text())
        self.site.run()
        self.assertIsNone(self.site.feed()["items"][0]["languages"])

    def test_chosen_languages_need_a_minimum_version_old_apps_would_ignore_the_filter(self):
        for version in ("", "2.3.2", "2.3"):
            self.site = Site()
            self.site.add("2026-11-05-weekly.md", post_text(
                languages=["en", "he"], languages_field="he", min_version=version))
            errors, _ = self.site.run()
            self.assertTrue(any("needs minVersion 2.3.3" in e for e in errors), f"{version!r}: {errors}")
        self.site = Site()
        self.site.add("2026-11-05-weekly.md", post_text(
            languages=["en", "he"], languages_field="he", min_version="2.4"))
        self.assertEqual(self.site.run()[0], [])

    def test_unknown_and_repeated_languages_and_stray_texts_are_refused(self):
        cases = [
            (dict(languages=["en", "he"], languages_field="xx", min_version="2.3.3"), "unknown language 'xx'"),
            (dict(languages=["en", "he"], languages_field="he, he", min_version="2.3.3"), "twice"),
            (dict(languages=["en"], languages_field="he", min_version="2.3.3"), "missing 1 of 2 languages: he"),
            (dict(languages=["en", "he", "de"], languages_field="he", min_version="2.3.3"), "not for: de"),
            (dict(languages=["he"], languages_field="he", min_version="2.3.3"), "missing 1 of 2 languages: en"),
        ]
        for kwargs, fragment in cases:
            self.site = Site()
            self.site.add("2026-11-05-weekly.md", post_text(**kwargs))
            errors, written = self.site.run()
            self.assertTrue(any(fragment in e for e in errors), f"{fragment!r} not in {errors}")
            self.assertEqual(written, [])

    def test_actions_with_targets(self):
        self.site.add("2026-11-05-weekly.md",
                      post_text(action="openUrl", target="https://example.com/x"))
        self.assertEqual(self.site.run()[0], [])
        self.assertEqual(self.site.feed()["items"][0]["action"],
                         {"type": "openUrl", "target": "https://example.com/x"})

    # ---- the language rule
    def test_a_missing_language_blocks_publication(self):
        self.site.add("2026-11-05-weekly.md", post_text(languages=[c for c in REAL_LANGUAGES if c != "lt"]))
        self.assertRejected(f"missing 1 of {len(REAL_LANGUAGES)} languages: lt")

    def test_an_unknown_language_is_rejected(self):
        self.site.add("2026-11-05-weekly.md", post_text(languages=REAL_LANGUAGES + ["xx"]))
        self.assertRejected("unknown language(s): xx")

    def test_an_empty_body_is_rejected(self):
        text = post_text().replace("Body for de.", "")
        self.site.add("2026-11-05-weekly.md", text)
        self.assertRejected("[de] has no body")

    def test_a_language_given_twice_is_rejected(self):
        self.site.add("2026-11-05-weekly.md", post_text(extra="[de]\nAgain\n\nAgain.\n"))
        self.assertRejected("[de] appears twice")

    # ---- limits and markup
    def test_long_title_and_body_are_rejected(self):
        self.site.add("2026-11-05-weekly.md", post_text(title="T" * 81))
        self.assertRejected("title is 81 characters")

    def test_long_body_is_rejected(self):
        self.site.add("2026-11-05-weekly.md", post_text(body="B" * 601))
        self.assertRejected("body is 601 characters")

    def test_translations_have_no_length_limit(self):
        text = post_text().replace("Title de\n", "T" * 300 + "\n").replace("Body for de.", "B" * 2500)
        self.site.add("2026-11-05-weekly.md", text)
        self.assertEqual(self.site.run()[0], [])

    def test_only_the_english_is_checked_against_the_limit(self):
        text = post_text().replace("Title en\n", "T" * 81 + "\n").replace("Body for en.", "B" * 601)
        self.site.add("2026-11-05-weekly.md", text)
        errors = self.site.run()[0]
        self.assertTrue(any("[en] title is 81 characters" in e for e in errors), errors)
        self.assertTrue(any("[en] body is 601 characters" in e for e in errors), errors)

    def test_html_is_rejected(self):
        self.site.add("2026-11-05-weekly.md", post_text(body="Click <b>here</b>"))
        self.assertRejected("HTML is not allowed")

    def test_non_https_links_are_rejected(self):
        self.site.add("2026-11-05-weekly.md", post_text(body="See [this](http://example.com)."))
        self.assertRejected("links must look like")

    def test_https_links_and_bold_are_allowed(self):
        self.site.add("2026-11-05-weekly.md",
                      post_text(body="See **this** [page](https://example.com/a?b=1&c=2)."))
        self.assertEqual(self.site.run()[0], [])

    def test_unbalanced_bold_is_rejected(self):
        self.site.add("2026-11-05-weekly.md", post_text(body="A **broken bold."))
        self.assertRejected("unbalanced")

    # ---- front matter
    def test_id_must_match_the_file_name(self):
        self.site.add("2026-11-05-weekly.md", post_text(pid="something-else"))
        self.assertRejected("must equal the file name")

    def test_expiry_must_follow_publication(self):
        self.site.add("2026-11-05-weekly.md", post_text(expires="2026-11-05"))
        self.assertRejected("expires must be after published")

    def test_bad_date_kind_platform_audience_version(self):
        for kwargs, fragment in [
            (dict(published="05/11/2026"), "must be a date"),
            (dict(kind="gossip"), "kind 'gossip'"),
            (dict(platforms="macos, symbian"), "unknown platform 'symbian'"),
            (dict(audience="vip"), "audience 'vip'"),
            (dict(min_version="two"), "minVersion 'two'"),
        ]:
            with self.subTest(fragment=fragment):
                site = Site()
                site.add("2026-11-05-weekly.md", post_text(**kwargs))
                errors, _ = site.run()
                self.assertTrue(any(fragment in e for e in errors), errors)
                site.dir.cleanup()

    def test_action_targets(self):
        for kwargs, fragment in [
            (dict(action="openModule"), "needs a target"),
            (dict(action="openUrl", target="http://example.com"), "must start with https://"),
            (dict(action="openCatalogue", target="x"), "must not have a target"),
            (dict(action="openLegacy"), "action 'openLegacy'"),
        ]:
            with self.subTest(fragment=fragment):
                site = Site()
                site.add("2026-11-05-weekly.md", post_text(**kwargs))
                errors, _ = site.run()
                self.assertTrue(any(fragment in e for e in errors), errors)
                site.dir.cleanup()

    def test_missing_front_matter_is_rejected(self):
        self.site.add("2026-11-05-weekly.md", "just text")
        self.assertRejected("missing front matter")

    # ---- dates decide what the app sees
    def test_expired_and_scheduled_posts_stay_out_of_the_feed(self):
        self.site.add("2026-10-01-old.md", post_text(pid="2026-10-01-old", published="2026-10-01", expires="2026-11-01"))
        self.site.add("2026-11-05-now.md", post_text(pid="2026-11-05-now"))
        self.site.add("2026-12-01-later.md", post_text(pid="2026-12-01-later", published="2026-12-01", expires="2027-01-01"))
        self.assertEqual(self.site.run()[0], [])
        self.assertEqual([i["id"] for i in self.site.feed()["items"]], ["2026-11-05-now"])

    def test_the_public_page_keeps_expired_posts_but_not_scheduled_ones(self):
        self.site.add("2026-10-01-old.md", post_text(pid="2026-10-01-old", published="2026-10-01", expires="2026-11-01"))
        self.site.add("2026-12-01-later.md", post_text(pid="2026-12-01-later", published="2026-12-01", expires="2027-01-01"))
        self.site.run()
        news = self.site.read("docs/ScriptureStudy/news.html")
        self.assertIn('id="2026-10-01-old"', news)
        self.assertNotIn("2026-12-01-later", news)
        rss = ET.fromstring(self.site.read("docs/ScriptureStudy/resources/announcements/feed.xml"))
        self.assertEqual([i.find("guid").text for i in rss.iter("item")], ["2026-10-01-old"])

    def test_newest_first(self):
        for day in ("01", "05", "03"):
            self.site.add(f"2026-11-{day}-w.md", post_text(pid=f"2026-11-{day}-w", published=f"2026-11-{day}", expires="2026-12-31"))
        self.site.run()
        self.assertEqual([i["id"] for i in self.site.feed()["items"]],
                         ["2026-11-05-w", "2026-11-03-w", "2026-11-01-w"])

    # ---- the public pages
    def test_news_page_and_rss_use_english_and_render_markup_safely(self):
        self.site.add("2026-11-05-weekly.md",
                      post_text(title="Fish & chips", body="A **bold** claim & [a link](https://example.com/?a=1&b=2)."))
        self.site.run()
        news = self.site.read("docs/ScriptureStudy/news.html")
        self.assertIn("Fish &amp; chips", news)
        self.assertIn("<strong>bold</strong>", news)
        self.assertIn('<a href="https://example.com/?a=1&amp;b=2">a link</a>', news)
        rss = ET.fromstring(self.site.read("docs/ScriptureStudy/resources/announcements/feed.xml"))
        self.assertEqual(rss.find("channel/item/title").text, "Fish & chips")

    def test_platform_specific_posts_say_so_on_the_public_page(self):
        self.site.add("2026-11-05-weekly.md", post_text(platforms="macos, ios"))
        self.site.run()
        self.assertIn("For macOS, iPhone and iPad only.", self.site.read("docs/ScriptureStudy/news.html"))

    def test_output_is_identical_on_a_second_run(self):
        self.site.add("2026-11-05-weekly.md", post_text())
        self.site.run()
        first = {p: self.site.read(p) for p in (
            "docs/ScriptureStudy/resources/announcements/announcements.json",
            "docs/ScriptureStudy/resources/announcements/feed.xml", "docs/ScriptureStudy/news.html")}
        self.site.run()
        self.assertEqual(first, {p: self.site.read(p) for p in first})

    def test_check_mode_writes_nothing(self):
        self.site.add("2026-11-05-weekly.md", post_text())
        errors, written = self.site.run(check_only=True)
        self.assertEqual((errors, written), ([], []))
        self.assertFalse(self.site.written())

    # ---- cross-check with the app's own languages
    def test_app_languages_cross_check(self):
        strings = self.site.root / "Localizable.xcstrings"
        langs = {c: {} for c in REAL_LANGUAGES if c != "en"}
        strings.write_text(json.dumps({"sourceLanguage": "en", "strings": {"k": {"localizations": langs}}}))
        self.assertEqual(self.site.run(check_only=True, app_strings=strings)[0], [])
        langs["xx"] = {}
        strings.write_text(json.dumps({"sourceLanguage": "en", "strings": {"k": {"localizations": langs}}}))
        errors = self.site.run(check_only=True, app_strings=strings)[0]
        self.assertTrue(any("missing from tools/app_languages.json: xx" in e for e in errors), errors)

    def test_the_real_language_list_has_no_duplicates_and_starts_with_english(self):
        self.assertEqual(len(set(REAL_LANGUAGES)), len(REAL_LANGUAGES))
        self.assertEqual(REAL_LANGUAGES[0], "en")
        self.assertEqual(len(REAL_LANGUAGES), 46)  # English + the 45 app languages (21 added for 2.3.4)


# ---------------------------------------------------------------------------------------- TV Studio One

TV_LANGUAGES = json.loads((Path(__file__).resolve().parent / "app_languages_tvstudioone.json").read_text(encoding="utf-8"))["languages"]
TV_FEED = "docs/TVStudioOne/resources/announcements/announcements.json"


class TVSite(Site):
    """The same throwaway layout, with TV Studio One's own posts folder and language list."""
    def __init__(self):
        super().__init__()
        (self.root / "announcements" / "tvstudioone").mkdir()
        (self.root / "tools" / "app_languages_tvstudioone.json").write_text(
            json.dumps({"languages": TV_LANGUAGES, "languageFilterMinVersion": "1.0"}), encoding="utf-8")

    def add(self, name, text):
        (self.root / "announcements" / "tvstudioone" / name).write_text(text, encoding="utf-8")

    def run(self, **kw):
        return g.run(self.root, kw.pop("today", TODAY), NOW, app="tvstudioone", **kw)

    def feed(self):
        return json.loads((self.root / TV_FEED).read_text(encoding="utf-8"))


def tv_post(**kw):
    kw.setdefault("languages", TV_LANGUAGES)
    kw.setdefault("platforms", "android")
    kw.setdefault("pid", "2026-11-05-app")      # the file name used in these tests
    kw.setdefault("kind", "app")
    return post_text(**kw)


class TVStudioOneTests(unittest.TestCase):
    def setUp(self):
        self.site = TVSite()

    def tearDown(self):
        self.site.dir.cleanup()

    def assertRejected(self, fragment):
        errors, written = self.site.run()
        self.assertTrue(any(fragment in e for e in errors), f"expected {fragment!r} in {errors}")
        self.assertEqual(written, [])

    def test_the_language_list_is_the_27_besides_english(self):
        self.assertEqual(TV_LANGUAGES[0], "en")
        self.assertEqual(TV_LANGUAGES[1:], "bg cs da de el es fi fr hi hr hu id it lt lv nb nl pl pt ro ru sk sv ta te tr uk".split())
        self.assertEqual(len(TV_LANGUAGES) - 1, 27)

    def test_the_feed_is_written_at_the_address_the_app_reads_and_nothing_else(self):
        errors, written = self.site.run()
        self.assertEqual(errors, [])
        self.assertEqual([Path(w).relative_to(self.site.root).as_posix() for w in written], [TV_FEED])
        feed = self.site.feed()
        self.assertEqual((feed["schema"], feed["items"]), (1, []))
        self.assertFalse((self.site.root / "docs/ScriptureStudy").exists(), "the other app's files are not touched")

    def test_a_post_has_all_28_languages_in_the_same_format(self):
        self.site.add("2026-11-05-app.md", tv_post())
        self.assertEqual(self.site.run()[0], [])
        item = self.site.feed()["items"][0]
        self.assertEqual(list(item["title"]), TV_LANGUAGES)
        self.assertEqual(item["platforms"], ["android"])
        self.assertEqual(set(item), {"id", "kind", "published", "expires", "platforms", "minVersion", "maxVersion",
                                     "audience", "theme", "languages", "title", "body", "action"})

    def test_only_this_apps_folder_is_read(self):
        (self.site.root / "announcements" / "2026-11-05-weekly.md").write_text(post_text(), encoding="utf-8")   # ScriptureStudy's
        self.assertEqual(self.site.run()[0], [])
        self.assertEqual(self.site.feed()["items"], [])

    def test_a_missing_language_is_refused(self):
        self.site.add("2026-11-05-app.md", tv_post(languages=[c for c in TV_LANGUAGES if c != "lv"]))
        self.assertRejected("missing 1 of 28 languages: lv")

    def test_it_is_android_and_ios_only(self):
        for plat in ("android", "ios", "android, ios"):
            self.setUp()
            self.site.add("2026-11-05-app.md", tv_post(platforms=plat))
            self.assertEqual(self.site.run()[0], [], plat)
            self.tearDown()
        for plat in ("macos", "android, windows"):
            self.setUp()
            self.site.add("2026-11-05-app.md", tv_post(platforms=plat))
            self.assertRejected("is Android and iPhone and iPad only")
            self.tearDown()
        self.setUp()
        self.site.add("2026-11-05-app.md", tv_post(platforms=""))
        self.assertRejected("platforms is empty")

    def test_audiences_are_all_trial_full_and_expired_never_basic(self):
        for audience in ("all", "trial", "full", "expired"):
            self.setUp()
            self.site.add("2026-11-05-app.md", tv_post(audience=audience))
            self.assertEqual(self.site.run()[0], [], audience)
            self.assertEqual(self.site.feed()["items"][0]["audience"], audience)
            self.tearDown()
        self.setUp()
        self.site.add("2026-11-05-app.md", tv_post(audience="basic"))
        self.assertRejected("has no basic audience")

    def test_only_open_url_and_open_settings_make_a_button(self):
        for action, target in (("none", ""), ("openUrl", "https://graphe.one/TVStudioOne/"), ("openSettings", "language")):
            self.setUp()
            self.site.add("2026-11-05-app.md", tv_post(action=action, target=target))
            self.assertEqual(self.site.run()[0], [], action)
            self.tearDown()
        for action, target in (("openCatalogue", ""), ("openModule", "x")):
            self.setUp()
            self.site.add("2026-11-05-app.md", tv_post(action=action, target=target))
            self.assertRejected("shows no button in TV Studio One")
            self.tearDown()
        self.setUp()

    def test_only_the_english_has_a_length_limit(self):
        text = tv_post().replace("Body for de.", "B" * 2500).replace("Title de\n", "T" * 300 + "\n")
        self.site.add("2026-11-05-app.md", text)
        self.assertEqual(self.site.run()[0], [])
        self.setUp()
        self.site.add("2026-11-05-app.md", tv_post().replace("Body for en.", "B" * 601))
        self.assertRejected("[en] body is 601 characters")

    def test_the_language_list_is_checked_against_the_apps_own_catalogue(self):
        catalogue = self.site.root / "Localizable.xcstrings"
        langs = {"en": {}, **{c: {} for c in TV_LANGUAGES[1:]}}
        catalogue.write_text(json.dumps({"sourceLanguage": "en", "strings": {"Hi": {"localizations": {c: {} for c in langs}}}}), encoding="utf-8")
        self.assertEqual(self.site.run(check_only=True, app_strings=str(catalogue))[0], [])
        langs.pop("lv")
        catalogue.write_text(json.dumps({"sourceLanguage": "en", "strings": {"Hi": {"localizations": {c: {} for c in langs}}}}), encoding="utf-8")
        errors = self.site.run(check_only=True, app_strings=str(catalogue))[0]
        self.assertTrue(any("app_languages_tvstudioone.json lists languages the app does not have: lv" in e for e in errors), errors)


# ---------------------------------------------------------------------------------------- TVStudioOneUSA

USA_LANGUAGES = json.loads((Path(__file__).resolve().parent / "app_languages_tvstudiousa.json").read_text(encoding="utf-8"))["languages"]
USA_FEED = "docs/TVStudioUSA/resources/announcements/announcements.json"


class USASite(TVSite):
    """TV Studio One's layout plus TVStudioOneUSA's own posts folder and language list, side by side."""
    def __init__(self):
        super().__init__()
        (self.root / "announcements" / "tvstudiousa").mkdir()
        (self.root / "tools" / "app_languages_tvstudiousa.json").write_text(
            json.dumps({"languages": USA_LANGUAGES, "languageFilterMinVersion": "1.0.1"}), encoding="utf-8")

    def add_usa(self, name, text):
        (self.root / "announcements" / "tvstudiousa" / name).write_text(text, encoding="utf-8")

    def run_usa(self, **kw):
        return g.run(self.root, kw.pop("today", TODAY), NOW, app="tvstudiousa", **kw)

    def usa_feed(self):
        return json.loads((self.root / USA_FEED).read_text(encoding="utf-8"))


class TVStudioOneUSATests(unittest.TestCase):
    def setUp(self):
        self.site = USASite()

    def tearDown(self):
        self.site.dir.cleanup()

    def test_the_languages_are_english_and_spanish(self):
        self.assertEqual(USA_LANGUAGES, ["en", "es"])

    def test_a_usa_post_reaches_only_the_usa_feed(self):
        self.site.add_usa("2026-12-18-app.md", tv_post(languages=USA_LANGUAGES, pid="2026-12-18-app"))
        errors, written = self.site.run_usa()
        self.assertEqual(errors, [])
        self.assertEqual([Path(w).relative_to(self.site.root).as_posix() for w in written], [USA_FEED])
        self.assertEqual([i["id"] for i in self.site.usa_feed()["items"]], ["2026-12-18-app"])
        # The UK app's feed is neither written nor fed this post.
        self.assertFalse((self.site.root / TV_FEED).exists())
        self.assertEqual(self.site.run()[0], [])
        self.assertEqual(self.site.feed()["items"], [])

    def test_a_tv_studio_one_post_never_reaches_the_usa_feed(self):
        self.site.add("2026-11-05-app.md", tv_post())
        self.assertEqual(self.site.run_usa()[0], [])
        self.assertEqual(self.site.usa_feed()["items"], [])

    def test_spanish_is_required(self):
        self.site.add_usa("2026-12-18-app.md", tv_post(languages=["en"], pid="2026-12-18-app"))
        errors, written = self.site.run_usa()
        self.assertTrue(any("missing 1 of 2 languages: es" in e for e in errors), errors)
        self.assertEqual(written, [])

    def test_the_same_rules_as_tv_studio_one(self):
        for key in ("platforms", "audiences", "actions", "extras"):
            self.assertEqual(g.APPS["tvstudiousa"][key], g.APPS["tvstudioone"][key], key)
        self.site.add_usa("2026-12-18-app.md", tv_post(languages=USA_LANGUAGES, pid="2026-12-18-app", audience="basic"))
        self.assertTrue(any("basic" in e for e in self.site.run_usa()[0]))


# ---------------------------------------------------------------------------------------- Scrib

SCRIB_LANGUAGES = json.loads((Path(__file__).resolve().parent / "app_languages_scrib.json").read_text(encoding="utf-8"))["languages"]
SCRIB_FEED = "docs/Scrib/resources/announcements/announcements.json"


class ScribSite(Site):
    """The same throwaway layout, with Scrib's own posts folder and language list."""
    def __init__(self):
        super().__init__()
        (self.root / "announcements" / "scrib").mkdir()
        (self.root / "tools" / "app_languages_scrib.json").write_text(
            json.dumps({"languages": SCRIB_LANGUAGES, "languageFilterMinVersion": "1.0.9"}), encoding="utf-8")

    def add(self, name, text):
        (self.root / "announcements" / "scrib" / name).write_text(text, encoding="utf-8")

    def run(self, **kw):
        return g.run(self.root, kw.pop("today", TODAY), NOW, app="scrib", **kw)

    def feed(self):
        return json.loads((self.root / SCRIB_FEED).read_text(encoding="utf-8"))


def scrib_post(**kw):
    kw.setdefault("languages", SCRIB_LANGUAGES)
    kw.setdefault("platforms", "ios, macos")
    kw.setdefault("pid", "2026-11-05-app")
    kw.setdefault("kind", "app")
    return post_text(**kw)


class ScribTests(unittest.TestCase):
    def setUp(self):
        self.site = ScribSite()

    def tearDown(self):
        self.site.dir.cleanup()

    def assertRejected(self, fragment):
        errors, written = self.site.run()
        self.assertTrue(any(fragment in e for e in errors), f"expected {fragment!r} in {errors}")
        self.assertEqual(written, [])

    def test_the_language_list_is_english_and_the_34_translations_without_en_gb(self):
        self.assertEqual(SCRIB_LANGUAGES[0], "en")
        self.assertEqual(len(SCRIB_LANGUAGES), 35)
        self.assertNotIn("en-GB", SCRIB_LANGUAGES)
        for code in ("es-419", "pt-BR", "pt-PT", "zh-Hans", "zh-Hant", "nb", "ca", "ms", "vi"):
            self.assertIn(code, SCRIB_LANGUAGES)

    def test_the_feed_is_written_at_the_address_the_app_reads_and_nothing_else(self):
        errors, written = self.site.run()
        self.assertEqual(errors, [])
        self.assertEqual([Path(w).relative_to(self.site.root).as_posix() for w in written], [SCRIB_FEED])
        feed = self.site.feed()
        self.assertEqual((feed["schema"], feed["items"]), (1, []))
        self.assertFalse((self.site.root / "docs/ScriptureStudy").exists(), "the other apps' files are not touched")
        self.assertFalse((self.site.root / "docs/TVStudioOne").exists())

    def test_a_post_has_every_language_in_the_same_format(self):
        self.site.add("2026-11-05-app.md", scrib_post())
        self.assertEqual(self.site.run()[0], [])
        item = self.site.feed()["items"][0]
        self.assertEqual(list(item["title"]), SCRIB_LANGUAGES)
        self.assertEqual(item["platforms"], ["macos", "ios"])
        self.assertEqual(set(item), {"id", "kind", "published", "expires", "platforms", "minVersion", "maxVersion",
                                     "audience", "theme", "languages", "title", "body", "action"})

    def test_only_this_apps_folder_is_read(self):
        (self.site.root / "announcements" / "2026-11-05-weekly.md").write_text(post_text(), encoding="utf-8")
        self.assertEqual(self.site.run()[0], [])
        self.assertEqual(self.site.feed()["items"], [])

    def test_a_missing_language_is_refused(self):
        self.site.add("2026-11-05-app.md", scrib_post(languages=[c for c in SCRIB_LANGUAGES if c != "th"]))
        self.assertRejected("missing 1 of 35 languages: th")

    def test_it_is_ios_macos_and_android_only(self):
        for plat in ("windows", "ios, windows"):
            self.setUp()
            self.site.add("2026-11-05-app.md", scrib_post(platforms=plat))
            self.assertRejected("platforms must be ios, macos, android")
            self.tearDown()
        self.setUp()
        self.site.add("2026-11-05-app.md", scrib_post(platforms=""))
        self.assertRejected("platforms is empty")
        self.tearDown()
        for plat in ("ios", "macos", "macos, ios", "android", "ios, macos, android"):
            self.setUp()
            self.site.add("2026-11-05-app.md", scrib_post(platforms=plat))
            self.assertEqual(self.site.run()[0], [], plat)
            self.tearDown()
        self.setUp()

    def test_audiences_are_all_trial_full_and_expired_never_basic(self):
        for audience in ("all", "trial", "full", "expired"):
            self.setUp()
            self.site.add("2026-11-05-app.md", scrib_post(audience=audience))
            self.assertEqual(self.site.run()[0], [], audience)
            self.assertEqual(self.site.feed()["items"][0]["audience"], audience)
            self.tearDown()
        self.setUp()
        self.site.add("2026-11-05-app.md", scrib_post(audience="basic"))
        self.assertRejected("has no basic audience")

    def test_only_open_url_and_open_settings_make_a_button(self):
        for action, target in (("none", ""), ("openUrl", "https://graphe.one/Scrib/"), ("openSettings", "toolbar")):
            self.setUp()
            self.site.add("2026-11-05-app.md", scrib_post(action=action, target=target))
            self.assertEqual(self.site.run()[0], [], action)
            self.tearDown()
        for action, target in (("openCatalogue", ""), ("openModule", "x")):
            self.setUp()
            self.site.add("2026-11-05-app.md", scrib_post(action=action, target=target))
            self.assertRejected("shows no button in Scrib")
            self.tearDown()
        self.setUp()

    def test_a_post_for_chosen_languages_needs_minversion_1_0_9(self):
        self.site.add("2026-11-05-app.md", scrib_post(languages=["en", "de"], languages_field="de"))
        self.assertRejected("needs minVersion 1.0.9 or later")
        self.setUp()
        self.site.add("2026-11-05-app.md", scrib_post(languages=["en", "de"], languages_field="de", min_version="1.1"))
        self.assertEqual(self.site.run()[0], [])

    def test_a_version_with_a_missing_part_equals_the_same_with_zero(self):
        self.assertEqual(g.version_tuple("1.1"), g.version_tuple("1.1.0"))
        self.assertLess(g.version_tuple("1.0.9"), g.version_tuple("1.1"))

    def test_only_the_english_has_a_length_limit(self):
        text = scrib_post().replace("Body for de.", "B" * 2500).replace("Title de\n", "T" * 300 + "\n")
        self.site.add("2026-11-05-app.md", text)
        self.assertEqual(self.site.run()[0], [])
        self.setUp()
        self.site.add("2026-11-05-app.md", scrib_post().replace("Body for en.", "B" * 601))
        self.assertRejected("[en] body is 601 characters")

    def test_the_language_list_matches_the_apps_catalogue_and_en_gb_is_an_alias_of_en(self):
        catalogue = self.site.root / "Localizable.xcstrings"
        langs = {c: {} for c in SCRIB_LANGUAGES[1:]}
        langs["en-GB"] = {}
        catalogue.write_text(json.dumps({"sourceLanguage": "en", "strings": {"Hi": {"localizations": {**langs}}}}), encoding="utf-8")
        self.assertEqual(self.site.run(check_only=True, app_strings=str(catalogue))[0], [])
        langs.pop("th")
        catalogue.write_text(json.dumps({"sourceLanguage": "en", "strings": {"Hi": {"localizations": {**langs}}}}), encoding="utf-8")
        errors = self.site.run(check_only=True, app_strings=str(catalogue))[0]
        self.assertTrue(any("app_languages_scrib.json lists languages the app does not have: th" in e for e in errors), errors)

    def test_a_language_the_app_gains_is_reported(self):
        catalogue = self.site.root / "Localizable.xcstrings"
        langs = {c: {} for c in SCRIB_LANGUAGES[1:]}
        langs["sw"] = {}
        catalogue.write_text(json.dumps({"sourceLanguage": "en", "strings": {"Hi": {"localizations": {**langs}}}}), encoding="utf-8")
        errors = self.site.run(check_only=True, app_strings=str(catalogue))[0]
        self.assertTrue(any("missing from tools/app_languages_scrib.json: sw" in e for e in errors), errors)

    def test_the_real_catalogue_matches_the_real_language_list(self):
        real = Path("/Users/richardbillings/XcodeOffline/Scrib/Scrib/Localizable.xcstrings")
        if not real.exists():
            self.skipTest("Scrib's catalogue is not on this machine")
        self.assertEqual(self.site.run(check_only=True, app_strings=str(real))[0], [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
