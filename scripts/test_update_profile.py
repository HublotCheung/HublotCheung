"""Regression checks for project-driven profile generation."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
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
                [r for r in projects if not r.get("private")] + [{"name": profile.USER}], projects,
                [], languages,
                self.calendar if calendar is None else calendar, self.now,
            )
        return (self.root / "README.md").read_text()

    def repo(self, name):
        return {"name": name, "full_name": f"HublotCheung/{name}",
                "pushed_at": "2026-12-13T15:00:23Z"}

    def test_new_and_removed_projects_change_intro_and_statistics(self):
        projects = [self.repo("steel-frontier"), self.repo("cinderwake")]
        first = self.generate(projects, {"TypeScript": 900, "JavaScript": 100})
        self.assertIn("CINDERWAKE", first)
        self.assertIn("2 projects", first)
        self.assertIn("90.00%", first)
        self.assertNotIn("<sub>", first)
        self.assertTrue(first.endswith("<!-- PROFILE:END -->\n"))
        second = self.generate([self.repo("steel-frontier")], {"JavaScript": 200})
        self.assertNotIn("cinderwake", second)
        self.assertNotIn("TypeScript", second)
        self.assertIn("1 projects", second)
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

    def test_neon_layout_survives_refresh_and_keeps_identity(self):
        intro = "你好，我是 Hublot，一名软件开发初学者。\nA little slow, a little fast.\n"
        (self.root / "README.md").write_text(intro + self.original)
        result = self.generate([self.repo("cinderwake"), self.repo("future-tool")],
                               {"TypeScript": 80, "JavaScript": 20})
        self.assertTrue(result.startswith(intro))
        self.assertIn("https://hublotcheung.github.io/cinderwake/", result)
        self.assertIn("https://github.com/HublotCheung/future-tool", result)
        self.assertNotIn("https://hublotcheung.github.io/future-tool/", result)
        self.assertIn("## Development log", result)
        self.assertIn("## Let's connect", result)
        self.assertNotIn("<details", result)
        self.assertNotIn("<summary", result)
        for theme in profile.THEMES:
            image = self.root / f"images/overview-{theme}.svg"
            ElementTree.fromstring(image.read_text())
            self.assertIn(profile.THEMES[theme][0], image.read_text())
        again = self.generate([self.repo("cinderwake")], {})
        self.assertNotIn("future-tool", again)
        self.assertTrue(again.startswith(intro))

    def test_snake_skin_preserves_animation_and_is_idempotent(self):
        source = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-16 -32 880 192">'
                  '<style>:root{--cb:#111;--cs:#222;--ce:#333;--c0:#444;'
                  '--c1:#555;--c2:#666;--c3:#777;--c4:#888}'
                  '@keyframes s0{0%{transform:translate(0px,0px)}100%{transform:translate(12px,0px)}}'
                  '.s{fill:var(--cs);animation:s0 15100ms linear infinite}</style>'
                  '<rect class="s" x="0" y="0" width="12" height="12"/></svg>')
        result = profile.skin_snake(source)
        ElementTree.fromstring(result)
        self.assertIn("--cs:#7ce9f5", result)
        self.assertIn('fill="#08090d"', result)
        self.assertIn("animation:s0 15100ms linear infinite", result)
        self.assertIn("100%{transform:translate(12px,0px)}", result)
        self.assertEqual(profile.skin_snake(result), result)
        self.assertEqual(profile.skin_snake("<svg/>"), "<svg/>")

    def test_all_private_fork_and_archived_projects_are_collected(self):
        repos = [self.repo("steel-frontier"), dict(self.repo("hidden"), private=True)]
        repos += [dict(self.repo("forked"), fork=True), dict(self.repo("old"), archived=True)]
        public, projects, unavailable = profile.collect_projects(repos, None)
        self.assertEqual(len(public), 3)
        self.assertEqual(len(projects), 4)
        self.assertEqual(unavailable, [])
        self.assertNotIn("hidden", profile.project_intro(projects))
        self.assertNotIn("forked", profile.project_intro(projects))
        self.assertNotIn("old", profile.project_intro(projects))

    def test_private_names_never_enter_public_outputs(self):
        secret_name = "confidential-project-123"
        private_repo = dict(self.repo(secret_name), private=True)
        result = self.generate([self.repo("steel-frontier"), private_repo],
                               {"JavaScript": 100, "Java": 900})
        # Supply the true public subset and total list as main() does.
        with patch.object(profile, "ROOT", self.root):
            profile.generate(
                [self.repo("steel-frontier"), self.repo(profile.USER)],
                [self.repo("steel-frontier"), private_repo], [],
                {"JavaScript": 100, "Java": 900}, self.calendar, self.now,
                [self.repo("steel-frontier"), self.repo(profile.USER), private_repo],
            )
        result = (self.root / "README.md").read_text()
        self.assertIn("1 private", result)
        self.assertIn("90.00%", result)
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret_name, path.read_text())
        state = json.loads((self.root / "data/profile.json").read_text())
        self.assertEqual(state["private_project_count"], 1)
        self.assertEqual(state["total_repositories"], 3)

    def test_decimal_units_and_snake_metrics_survive_repeat_refresh(self):
        self.assertEqual(profile.byte_size(1000), "1.0 KB")
        self.assertEqual(profile.byte_size(1000000), "1.0 MB")
        self.assertEqual(profile.byte_size(1000000000), "1.0 GB")
        self.assertEqual(profile.byte_size(1000000000000), "1.0 TB")
        source = ('<svg viewBox="-16 -32 880 192" xmlns="http://www.w3.org/2000/svg">'
                  '<style>:root{--cb:#111;--cs:#222;--ce:#333;--c0:#444;'
                  '--c1:#555;--c2:#666;--c3:#777;--c4:#888}'
                  '.s{animation:s0 15100ms linear infinite}</style>'
                  '<rect class="s s0" x="0" y="0" width="12" height="12"/></svg>')
        days = {"2026-12-21": 3, "2026-12-22": 0}
        result = profile.skin_snake(source, days)
        self.assertEqual(profile.skin_snake(result, days), result)
        self.assertIn('id="snake-particles"', result)
        self.assertIn("prefers-reduced-motion", result)
        self.assertIn(">2026-12-21</text>", result)
        self.assertIn(">2026-12-22</text>", result)
        updated = profile.skin_snake(result, {"2026-12-23": 9}, mobile=True)
        self.assertIn(">9</text>", updated)
        self.assertNotIn("2026-12-21 —", updated)
        self.assertIn('viewBox="0 0 470 450"', updated)
        ElementTree.fromstring(updated)

    def test_particles_emit_from_path_then_move_and_expire_independently(self):
        source = (
            '<style>.s{animation:none linear 2000ms infinite}'
            '@keyframes s0{0%,100%{transform:translate(0px,0px)}'
            '50%{transform:translate(100px,0px)}}'
            '.s.s0{animation-name:s0}</style>'
        )
        stops, duration = profile.snake_motion(source)
        self.assertEqual(duration, 2)
        self.assertEqual(profile.motion_point(stops, .25), (58, 8))
        self.assertEqual(profile.motion_point(stops, .75), (58, 8))
        effects = profile.particle_effects(source)
        root = ElementTree.fromstring("<svg>" + effects + "</svg>")
        particles = root.findall(".//circle[@class='particle']")
        self.assertGreater(len(particles), 20)
        self.assertGreater(len({p.attrib["data-life"] for p in particles}), 10)
        self.assertTrue(all("spark" in p.attrib["style"] for p in particles))
        self.assertTrue(all("s0" not in p.attrib["style"] for p in particles))
        self.assertIn("scale(.05)", effects)
        self.assertIn("opacity:0", effects)
        self.assertEqual(profile.particle_effects(source), effects)
        self.assertEqual(len(root.findall(".//circle[@class='bite']")), 0)

    def snake_fixture(self, food_count=12):
        food = "".join(
            f'@keyframes c{i}{{{(i+1)*5-.01:.2f}%{{fill:var(--c1)}}'
            f'{(i+1)*5}%,100%{{fill:var(--ce)}}}}.c.c{i}{{animation-name:c{i}}}'
            for i in range(food_count)
        )
        cells = "".join(f'<rect class="c c{i}" x="{(i+1)*16+2}" y="2"/>'
                        for i in range(food_count))
        return (
            '<svg viewBox="-40 -32 400 200" xmlns="http://www.w3.org/2000/svg">'
            '<style>:root{--cb:#000;--cs:#222;--ce:#333;--c0:#444;--c1:#555;--c2:#666;--c3:#777;--c4:#888}'
            '.s{animation:s0 4000ms linear infinite}'
            '@keyframes s0{0%{transform:translate(0px,0px)}'
            '100%{transform:translate(320px,0px)}}.s.s0{animation-name:s0}'
            '@keyframes s1{0%,100%{transform:translate(-16px,0px)}}.s.s1{animation-name:s1}'
            '@keyframes s2{0%,100%{transform:translate(-32px,0px)}}.s.s2{animation-name:s2}'
            + food + '</style>' + cells + '<rect class="c" x="242" y="2"/></svg>'
        )

    def test_snake_starts_with_three_distinct_cells_and_only_grows_on_food(self):
        source = self.snake_fixture()
        events = profile.snake_food_events(source)
        self.assertEqual(len(events), 12)
        self.assertEqual(events[0], (.05, (24, 8)))
        result = profile.skin_snake(source)
        root = ElementTree.fromstring(result)
        ns = "{http://www.w3.org/2000/svg}"
        cells = root.findall(f".//{ns}rect[@class='snake-cell']") + root.findall(f".//{ns}g[@class='snake-head']")
        self.assertEqual(len(cells), 15)  # No former ten-cell cap.
        initial = [c for c in cells if float(c.get("data-born")) == 0]
        self.assertEqual(len(initial), 3)
        self.assertEqual(len({c.get("transform") for c in initial}), 3)
        for phase in (0, .0499, .05, .0501, .075, .10, .5999, .60, .9, .9999):
            visible = sum(float(c.get("data-born")) <= phase for c in cells)
            self.assertEqual(visible, 3 + sum(t <= phase for t, _ in events))
        for k in range(3, 15):
            self.assertIn(f"snake-grow{k} 4.0s steps(1,end) infinite", result)
        self.assertEqual(len(root.findall(f".//{ns}circle[@class='bite']")), 12)
        self.assertEqual(profile.skin_snake(result), result)
        empty = ElementTree.fromstring(profile.skin_snake(self.snake_fixture(0)))
        self.assertEqual(len(empty.findall(f".//{ns}rect[@class='snake-cell']")), 2)
        self.assertEqual(len(empty.findall(f".//{ns}circle[@class='bite']")), 0)

    def test_tail_emitter_uses_last_visible_cell_after_growth_and_turn(self):
        source = self.snake_fixture(1).replace(
            '100%{transform:translate(320px,0px)}',
            '50%{transform:translate(160px,0px)}100%{transform:translate(160px,160px)}')
        tail, duration = profile.snake_tail_motion(source)
        self.assertEqual(profile.motion_point(tail, 0), (-24, 8))
        # After the first bite, the tail is three cells behind the head, not two.
        self.assertEqual(profile.motion_point(tail, .5), (120, 8))
        self.assertEqual(profile.motion_point(tail, .65), (168, 8))
        self.assertAlmostEqual(profile.motion_point(tail, .7)[1], 24)
        fx = ElementTree.fromstring('<svg>'+profile.particle_effects(source)+'</svg>')
        seen = set()
        for group in fx.iter('g'):
            spark = group.find("circle[@class='particle']")
            if spark is None:
                continue
            t = float(spark.get('data-born'))/duration
            x, y = map(float, group.get('transform')[10:-1].split())
            cx, cy = profile.motion_point(tail, t)
            if .25 < t < .64:
                self.assertAlmostEqual(x, cx-2, delta=.02)
                self.assertAlmostEqual(y, cy, delta=.02)
                seen.add("right")
            elif t > .68:
                self.assertAlmostEqual(x, cx, delta=.02)
                self.assertAlmostEqual(y, cy-2, delta=.02)
                seen.add("down")
        self.assertEqual(seen, {"right", "down"})

    def test_foraging_depends_on_meals_and_contribution_level(self):
        empty = profile.snake_body_layers(self.snake_fixture(0))
        self.assertNotIn('snake-eyes', empty)
        self.assertNotIn('eye-focus', empty)
        self.assertNotIn('@keyframes jaw-bite', empty)
        self.assertNotIn('@keyframes neck-wave', empty)
        small = self.snake_fixture(1)
        big = small.replace('--c1)', '--c4)')
        for source,peak in ((small, 1.24), (big, 1.45)):
            scene = profile.snake_body_layers(source)
            self.assertIn('5.000000%{transform:scale(.88,1.12)}', scene)
            self.assertIn(f'brightness({peak:.3f})', scene)
            self.assertIn('data-food-count="1"', scene)
            self.assertIn('neck-wave3', scene)
            self.assertNotIn('neck-wave4', scene)

    def test_snake_preserves_body_width_tail_and_empty_traversal(self):
        source = (
            '<svg viewBox="0 0 200 200" xmlns="http://www.w3.org/2000/svg">'
            '<style>:root{--cb:#000;--cs:#222;--ce:#333;--c0:#444;--c1:#555;--c2:#666;--c3:#777;--c4:#888}'
            '.s{animation:s0 4000ms linear infinite}'
            '@keyframes s0{0%,100%{transform:translate(0px,0px)}'
            '25%{transform:translate(160px,0px)}50%{transform:translate(160px,160px)}'
            '75%{transform:translate(0px,160px)}}.s.s0{animation-name:s0}</style>'
            '<rect class="s s0" x="0.8" y="0.8" width="14.4" height="14.4"/></svg>'
        )
        result = profile.skin_snake(source)
        root = ElementTree.fromstring(result)
        ns = "{http://www.w3.org/2000/svg}"
        cells = root.findall(f".//{ns}rect[@class='snake-cell']")
        ghosts = root.findall(f".//{ns}rect[@class='snake-ghost']")
        self.assertEqual(len(cells), profile.SNAKE_INITIAL - 1)
        self.assertEqual(len(ghosts), profile.SNAKE_GHOST)
        self.assertEqual((cells[0].attrib["width"], cells[0].attrib["height"]), ("13", "13"))
        self.assertEqual((ghosts[0].attrib["width"], ghosts[0].attrib["height"]), ("4", "4"))
        self.assertNotIn("@keyframes snake-grow", result)
        self.assertIn('class="snake-head"', result)
        self.assertIn(".s{opacity:0", result)
        self.assertEqual(profile.skin_snake(result), result)

    def test_homepage_assets_are_english_and_hero_has_no_trailing_periods(self):
        self.generate([self.repo("steel-frontier"), self.repo("cinderwake")], {"JavaScript": 10})
        for path in [self.root/"README.md", *(self.root/"images").glob("*.svg")]:
            self.assertNotRegex(path.read_text(), r"[\u3400-\u9fff]")
        for mobile in (False, True):
            hero = ElementTree.fromstring(profile.identity_panel(mobile))
            texts = hero.findall(".//{http://www.w3.org/2000/svg}text")
            self.assertTrue(all(not (t.text or "").endswith(".") for t in texts))
        skin = profile.skin_snake(self.snake_fixture(12))
        self.assertNotIn("snake-eyes", skin)
        self.assertIn("--taper-step:2.25px", skin)
        self.assertIn("--taper-step:0.32142857px", skin)

    def test_overview_restored_and_language_donut_has_colored_emission(self):
        for mobile in (False, True):
            overview = profile.overview_chart([1]*7, 5, 4, 1, 1000, {"Java": 1000}, "dark", mobile)
            self.assertNotIn("<circle", overview)
            self.assertIn(">1.0 KB</text>", overview)
            languages = profile.language_chart({"Java": 900, "CSS": 100}, "dark", mobile)
            self.assertIn('stroke-width="17"', languages)
            self.assertIn('filter="url(#halo-wide)"', languages)
            self.assertIn(">90.00%</text>", languages)
            self.assertNotIn('stroke="#f4ffff"', languages)
            root = ElementTree.fromstring(languages)
            circles = root.findall(".//{http://www.w3.org/2000/svg}circle")
            self.assertTrue(all("filter" not in c.attrib for c in circles))
            self.assertEqual(len([c for c in circles if c.get("stroke","").startswith("url(#face-")]), 2)

    def test_project_cards_keep_both_links_and_mobile_assets(self):
        projects = [self.repo("cinderwake"), self.repo("future-tool"),
                    dict(self.repo("hidden"), private=True)]
        result = self.generate(projects, {"JavaScript": 100})
        self.assertNotIn("<table", result)
        self.assertIn('href="https://hublotcheung.github.io/cinderwake/"', result)
        self.assertIn('href="https://github.com/HublotCheung/cinderwake" title="View source code for CINDERWAKE"', result)
        self.assertIn('href="https://github.com/HublotCheung/future-tool"', result)
        section = result.split("<!-- PROJECTS:START -->")[1].split("<!-- PROJECTS:END -->")[0]
        self.assertEqual(section.count("<p>"), 1)
        self.assertEqual(section.count("<picture>"), 8)
        self.assertNotIn("<strong>Play", section)
        self.assertIn("projects-top-mobile-dark.svg", result)
        root = ElementTree.fromstring((self.root/"images/projects-top-mobile-dark.svg").read_text())
        self.assertEqual(root.get("width"), "470")
        self.assertLess(int(root.get("height")), 300)
        self.assertIn("CINDERWAKE", "".join(root.itertext()))
        self.assertIn("future-tool", "".join(root.itertext()))
        self.assertNotIn("hidden", result)
        self.assertIn("Play CINDERWAKE in your browser", result)
        self.assertNotIn('href="https://github.com/HublotCheung/cinderwake"><picture>', result)
        slices = profile.project_slices(projects, "dark", True)
        self.assertEqual(len(slices),8)
        for repo in projects[:2]:
            key=hashlib.sha256(repo["full_name"].encode()).hexdigest()[:12]
            widths=[float(ElementTree.fromstring(slices[f"projects-link-{key}-{part}"]).get("width"))
                    for part in ("name","play","source")]
            self.assertAlmostEqual(sum(widths),470)

    def test_language_bars_sort_and_use_the_same_gradients_as_arcs(self):
        chart = ElementTree.fromstring(profile.language_chart({"Java": 40, "CSS": 10, "HTML": 50}, "dark"))
        ns="{http://www.w3.org/2000/svg}"
        bars=chart.findall(f".//{ns}rect[@class='language-bar']")
        self.assertEqual([b.get("data-language") for b in bars],["HTML","Java","CSS"])
        self.assertEqual([int(b.get("data-bytes")) for b in bars],[50,40,10])
        widths=[float(b.get("width")) for b in bars]
        self.assertAlmostEqual(widths[0]/widths[-1],5)
        arcs=[c.get("stroke") for c in chart.findall(f".//{ns}circle") if c.get("stroke","").startswith("url(#face-")]
        self.assertEqual([b.get("fill") for b in bars],arcs)

    def test_calendar_months_require_matching_weekday_geometry(self):
        source='<svg>'+''.join(f'<rect class="c" x="{2+16*(i//7)}" y="{2+16*(i%7)}"/>' for i in range(10))+'</svg>'
        labeled=profile.calendar_annotations(source,"2027-01-05")
        root=ElementTree.fromstring(labeled)
        self.assertEqual([r.find("title").text for r in root.findall("rect")][:1],["2026-12-27"])
        self.assertEqual(root.findall("rect")[-1].find("title").text,"2027-01-05")
        self.assertIn("Jan &#x27;27",labeled)
        labels=root.find("g[@id='calendar-weekdays']").findall("text")
        self.assertEqual([t.text for t in labels],["Mon","Wed","Fri"])
        self.assertEqual([float(t.get("y"))-3.5 for t in labels],[24,56,88])
        mobile=ElementTree.fromstring(profile.calendar_annotations(source,"2027-01-05", True))
        labels=mobile.find("g[@id='calendar-weekdays']").findall("text")
        self.assertEqual([round(float(t.get("y"))-6.3,5) for t in labels],[24,56,88])
        self.assertEqual(profile.calendar_annotations(source,"2027-01-06"),source)

    def test_authenticated_listing_and_failure_are_explicit(self):
        with self.assertRaises(ValueError):
            profile.collect_repositories(None)
        with patch.object(profile, "fetch", side_effect=[
            '{"login":"HublotCheung"}',
            json.dumps([dict(self.repo("hidden"), private=True)]),
        ]) as fetch:
            projects = profile.collect_repositories("test-token")
        self.assertTrue(projects[0]["private"])
        self.assertIn("user/repos?affiliation=owner&visibility=all", fetch.call_args[0][0])
        with patch.object(profile, "fetch", side_effect=HTTPError("", 403, "", {}, None)):
            with self.assertRaises(HTTPError):
                profile.collect_repositories("invalid-token")

    def test_authenticated_calendar_rejects_partial_or_failed_graphql(self):
        response = {"data": {"user": {"contributionsCollection": {
            "contributionCalendar": {"weeks": [{"contributionDays": [
                {"date": "2026-12-13", "contributionCount": 7}
            ]}]}
        }}}}
        with patch.object(profile, "fetch", return_value=json.dumps(response)) as request:
            self.assertEqual(profile.collect_calendar("token", self.now), {"2026-12-13": 7})
        self.assertEqual(request.call_args.args[0], "https://api.github.com/graphql")
        with patch.object(profile, "fetch", return_value='{"errors":[{"message":"denied"}]}'):
            with self.assertRaises(ValueError):
                profile.collect_calendar("token", self.now)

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
