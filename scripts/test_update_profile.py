"""Regression checks for project-driven profile generation."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from xml.etree import ElementTree

import update_profile as profile


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "images").mkdir()
        self.original = (
            "INTRO\n<!-- PROJECTS:START -->\nOLD PROJECT\n<!-- PROJECTS:END -->\n"
            "<!-- PROFILE:START -->\nOLD STATS\n<!-- PROFILE:END -->\n"
        )
        (self.root / "README.md").write_text(self.original)
        self.now = datetime(2026, 12, 13, 16, tzinfo=timezone.utc)
        self.calendar = {
            (self.now.date() - timedelta(days=i)).isoformat(): 1 for i in range(30)
        }

    def generate(self, projects, languages, calendar=None):
        with patch.object(profile, "ROOT", self.root):
            profile.generate(
                projects + [{"name": profile.USER}], projects,
                ["HublotCheung/agile-sofl-toolchain"], languages,
                self.calendar if calendar is None else calendar, self.now,
            )
        return (self.root / "README.md").read_text()

    def repo(self, name):
        return {"name": name, "full_name": f"HublotCheung/{name}",
                "pushed_at": "2026-12-13T15:00:23Z"}

    def test_new_and_removed_projects_change_intro_and_statistics(self):
        projects = [self.repo("steel-frontier"), self.repo("cinderwake")]
        first = self.generate(projects, {"TypeScript": 900, "JavaScript": 100})
        self.assertIn("[CINDERWAKE · 烬醒]", first)
        self.assertIn("统计项目           3 个", first)
        self.assertIn("90.00%", first)
        self.assertNotIn("<sub>", first)
        self.assertTrue(first.endswith("<!-- PROFILE:END -->\n"))
        second = self.generate([self.repo("steel-frontier")], {"JavaScript": 200})
        self.assertNotIn("cinderwake", second)
        self.assertNotIn("TypeScript", second)
        self.assertIn("统计项目           2 个", second)
        self.assertIn("100.00%", second)
        state = json.loads((self.root / "data/profile.json").read_text())
        self.assertEqual(state["language_bytes"], {"JavaScript": 200})
        self.assertEqual(state["readable_projects"][0]["name"], "HublotCheung/steel-frontier")

    def test_image_revision_matches_published_content_and_changes_with_data(self):
        first = self.generate([self.repo("steel-frontier")], {"JavaScript": 100})
        image = self.root / "images/languages-light.svg"
        revision = hashlib.sha256(image.read_bytes()).hexdigest()[:12]
        self.assertIn(f"languages-light.svg?v={revision}", first)
        second = self.generate([self.repo("steel-frontier")], {"JavaScript": 200})
        new_revision = hashlib.sha256(image.read_bytes()).hexdigest()[:12]
        self.assertNotEqual(revision, new_revision)
        self.assertIn(f"languages-light.svg?v={new_revision}", second)
        for path in (self.root / "images").glob("*.svg"):
            ElementTree.fromstring(path.read_text())

    def test_missing_calendar_or_markers_preserves_previous_outputs(self):
        self.generate([self.repo("steel-frontier")], {"JavaScript": 100})
        def files():
            return {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        before = files()
        incomplete = dict(self.calendar)
        del incomplete[self.now.date().isoformat()]
        with self.assertRaises(ValueError):
            self.generate([], {}, incomplete)
        self.assertEqual(files(), before)
        (self.root / "README.md").write_text("no markers")
        before = files()
        with self.assertRaises(ValueError):
            self.generate([], {})
        self.assertEqual(files(), before)

    def test_private_reference_is_counted_without_language_collection(self):
        repos = [self.repo("steel-frontier"), dict(self.repo("hidden"), private=True)]
        with patch.object(profile, "fetch", return_value=json.dumps({
            "full_name": "HublotCheung/agile-sofl-toolchain", "private": True,
        })):
            public, projects, unavailable = profile.collect_projects(repos, None)
        self.assertEqual(len(public), 1)
        self.assertEqual(projects, [repos[0]])
        self.assertEqual(unavailable, ["HublotCheung/agile-sofl-toolchain"])
        with patch.object(profile, "fetch", side_effect=HTTPError("", 403, "", {}, None)):
            with self.assertRaises(HTTPError):
                profile.collect_projects(repos, None)

    def test_language_bytes_and_transient_network_retry(self):
        with patch.object(profile, "fetch", side_effect=[
            '{"JavaScript": 100, "CSS": 20}', '{"JavaScript": 900}'
        ]):
            self.assertEqual(
                profile.collect_languages([self.repo("steel-frontier"), self.repo("cinderwake")], None),
                Counter({"JavaScript": 1000, "CSS": 20}),
            )
        with patch.object(profile, "fetch", return_value='{"JavaScript": true}'):
            with self.assertRaises(ValueError):
                profile.collect_languages([self.repo("steel-frontier")], None)
        with patch.object(profile, "urlopen", side_effect=[
            HTTPError("", 503, "", {}, None), HTTPError("", 404, "", {}, None)
        ]) as request, patch.object(profile.time, "sleep"):
            with self.assertRaises(HTTPError) as raised:
                profile.fetch("https://api.github.com/example")
            self.assertEqual(raised.exception.code, 404)
            self.assertEqual(request.call_count, 2)


if __name__ == "__main__":
    unittest.main()
