#!/usr/bin/env python3
"""Unit tests for the pure helpers in android_qa.py (no device needed).

Run: python3 -m unittest qa/test_android_qa.py   (from the repo root)
 or: python3 qa/test_android_qa.py
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import android_qa as qa  # noqa: E402

HIERARCHY = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="" content-desc="" resource-id="" class="android.widget.FrameLayout"
        package="com.yidmusic.app" clickable="false" enabled="true" bounds="[0,0][1080,2400]">
    <node index="0" text="Sign in" content-desc="" resource-id="" class="android.widget.TextView"
          package="com.yidmusic.app" clickable="false" enabled="true" bounds="[100,200][400,280]" />
    <node index="1" text="Email" content-desc="" resource-id="email" class="android.widget.EditText"
          package="com.yidmusic.app" clickable="true" enabled="true" password="false" bounds="[80,400][1000,520]" />
    <node index="2" text="Password" content-desc="" resource-id="password" class="android.widget.EditText"
          package="com.yidmusic.app" clickable="true" enabled="true" password="true" bounds="[80,560][1000,680]" />
    <node index="3" text="Continue with Google" content-desc="" resource-id="" class="android.widget.Button"
          package="com.yidmusic.app" clickable="true" enabled="true" bounds="[80,760][1000,880]" />
    <node index="4" text="Sign in" content-desc="" resource-id="" class="android.widget.Button"
          package="com.yidmusic.app" clickable="true" enabled="true" bounds="[80,920][1000,1040]" />
    <node index="5" text="Home" content-desc="Home" resource-id="" class="android.view.View"
          package="com.yidmusic.app" clickable="true" enabled="true" selected="true" bounds="[0,2200][270,2400]" />
    <node index="6" text="Samples" content-desc="Samples" resource-id="" class="android.view.View"
          package="com.yidmusic.app" clickable="true" enabled="true" bounds="[270,2200][540,2400]" />
    <node index="7" text="Explore" content-desc="Explore" resource-id="" class="android.view.View"
          package="com.yidmusic.app" clickable="true" enabled="true" bounds="[540,2200][810,2400]" />
    <node index="8" text="Library" content-desc="Library" resource-id="" class="android.view.View"
          package="com.yidmusic.app" clickable="true" enabled="true" bounds="[810,2200][1080,2400]" />
    <node index="9" text="All" content-desc="" resource-id="" class="android.view.View"
          package="com.yidmusic.app" clickable="true" enabled="true" bounds="[40,300][180,380]" />
    <node index="10" text="Weddings" content-desc="" resource-id="" class="android.view.View"
          package="com.yidmusic.app" clickable="true" enabled="true" bounds="[200,300][420,380]" />
    <node index="11" text="A Song Title, Some Singer" content-desc="A Song Title, Some Singer"
          resource-id="" class="android.view.View" package="com.yidmusic.app"
          clickable="true" enabled="true" bounds="[0,900][1080,1080]" />
  </node>
</hierarchy>"""

CRASH_OURS = """01-01 00:00:01.000  1234  1234 E AndroidRuntime: FATAL EXCEPTION: main
01-01 00:00:01.000  1234  1234 E AndroidRuntime: Process: com.yidmusic.app, PID: 1234
01-01 00:00:01.000  1234  1234 E AndroidRuntime: java.lang.RuntimeException: boom
01-01 00:00:01.000  1234  1234 E AndroidRuntime: \tat com.yidmusic.app.MainActivity.onCreate(MainActivity.kt:10)
"""

CRASH_THEIRS = """01-01 00:00:01.000  999  999 E AndroidRuntime: FATAL EXCEPTION: main
01-01 00:00:01.000  999  999 E AndroidRuntime: Process: com.example.other, PID: 999
01-01 00:00:01.000  999  999 E AndroidRuntime: java.lang.RuntimeException: boom
"""


class TestHierarchy(unittest.TestCase):
    def setUp(self):
        self.nodes = qa.parse_hierarchy(HIERARCHY)

    def test_parse_bounds(self):
        self.assertEqual(qa.parse_bounds("[0,2200][270,2400]"),
                         (0, 2200, 270, 2400))
        self.assertIsNone(qa.parse_bounds(""))
        self.assertIsNone(qa.parse_bounds("junk"))

    def test_parse_nodes_and_junk_prefix(self):
        self.assertEqual(len(self.nodes), 13)
        noisy = "UI hierchary dumped to: /sdcard/x.xml\n" + HIERARCHY
        self.assertEqual(len(qa.parse_hierarchy(noisy)), 13)
        self.assertEqual(qa.parse_hierarchy("no xml here"), [])
        # uiautomator dump /dev/tty appends a status line after the XML.
        tty = HIERARCHY + "\nUI hierchary dumped to: /dev/tty\n"
        self.assertEqual(len(qa.parse_hierarchy(tty)), 13)

    def test_bottom_bar_prefers_bottom_clickable(self):
        home = qa.best_match(self.nodes, "Home", exact=True,
                             prefer_bottom=True)
        self.assertEqual(home.center, (135, 2300))
        self.assertTrue(home.selected)

    def test_submit_prefers_lowest_sign_in_button(self):
        submit = qa.best_match(self.nodes, "Sign in", exact=True,
                               prefer_bottom=True, clickable_only=True)
        self.assertEqual(submit.center, (540, 980))

    def test_fields_by_label_and_position(self):
        self.assertEqual(qa.pick_field(self.nodes, "email").resource_id,
                         "email")
        self.assertTrue(qa.pick_field(self.nodes, "password").password)
        self.assertEqual(len(qa.edit_texts(self.nodes)), 2)

    def test_chips_and_song_rows(self):
        chips = [c.label for c in qa.chip_candidates(self.nodes, 2400,
                                                      screen_w=1080)]
        self.assertEqual(chips, ["All", "Weddings"])
        rows = qa.song_candidates(self.nodes, 1080, 2400)
        self.assertEqual([r.label for r in rows],
                         ["A Song Title, Some Singer"])

    def test_labelled_song_rows_and_player(self):
        xml = """<hierarchy>
        <node text="" content-desc="Song: Ose Shalom by Singer" class="android.view.View"
              package="com.yidmusic.app" clickable="true" enabled="true" bounds="[0,900][1080,1080]" />
        <node text="" content-desc="Album: X by Y" class="android.view.View"
              package="com.yidmusic.app" clickable="true" enabled="true" bounds="[0,400][500,700]" />
        <node text="" content-desc="Sample video: Clip by Singer" class="android.view.View"
              package="com.yidmusic.app" clickable="true" enabled="true" bounds="[0,200][1080,1600]" />
        <node text="" content-desc="Player: Ose Shalom by Singer" class="android.view.View"
              package="com.yidmusic.app" clickable="false" enabled="true" bounds="[0,0][1080,2400]" />
        <node text="0:07" content-desc="Playback position" class="android.widget.TextView"
              package="com.yidmusic.app" clickable="false" enabled="true" bounds="[40,1800][140,1860]" />
        <node text="" content-desc="Pause" class="android.view.View"
              package="com.yidmusic.app" clickable="true" enabled="true" bounds="[470,1900][610,2040]" />
        <node text="" content-desc="Settings" class="android.view.View"
              package="com.yidmusic.app" clickable="true" enabled="true" bounds="[950,80][1080,210]" />
        </hierarchy>"""
        nodes = qa.parse_hierarchy(xml)
        self.assertEqual([r.desc for r in qa.song_candidates(nodes, 1080, 2400)],
                         ["Song: Ose Shalom by Singer"])
        self.assertEqual([r.desc for r in qa.sample_candidates(nodes, 2400)],
                         ["Sample video: Clip by Singer"])
        self.assertEqual(qa.playback_position(nodes), 7)
        self.assertEqual(qa.parse_time("12:05"), 725)
        self.assertIsNone(qa.parse_time("--:--"))
        self.assertEqual(qa.player_title(nodes), "Ose Shalom by Singer")
        self.assertTrue(qa.is_playing_ui(nodes))
        self.assertIsNotNone(qa.best_match(nodes, "Settings", exact=True,
                                           clickable_only=True))


class TestCrashScan(unittest.TestCase):
    def test_our_crash_fails(self):
        hits = qa.scan_logcat_for_crash(CRASH_OURS, "com.yidmusic.app")
        self.assertEqual(len(hits), 1)
        self.assertIn("FATAL EXCEPTION", hits[0])

    def test_other_apps_crash_ignored(self):
        self.assertEqual(
            qa.scan_logcat_for_crash(CRASH_THEIRS, "com.yidmusic.app"), [])
        self.assertEqual(
            qa.scan_logcat_for_crash("all quiet\n", "com.yidmusic.app"), [])


class TestTextHelpers(unittest.TestCase):
    def test_escape_input_text(self):
        self.assertEqual(
            qa.escape_input_text("qa-1@example.com"), "qa-1@example.com")
        self.assertEqual(qa.escape_input_text("a b%c$d"), r"a%sb%%c\$d")

    def test_redact(self):
        self.assertEqual(qa.redact("pw=hunter2 mail=a@b.c",
                                   ["hunter2", "a@b.c"]),
                         "pw=*** mail=***")

    def test_random_credentials_shape(self):
        email = qa.random_qa_email("123-1")
        self.assertRegex(email, r"^qa-123-1-[a-z0-9]{8}@example\.com$")
        pw = qa.random_password()
        self.assertEqual(len(pw), 20)
        self.assertTrue(pw.isalnum())  # safe for adb input text


def node(**kw):
    return qa.Node(**kw)


class TestGateAndDialogs(unittest.TestCase):
    def test_gate_or_inside(self):
        gate = qa.parse_hierarchy(HIERARCHY)
        # Fixture has both gate fields and a bottom bar: inside wins.
        self.assertEqual(qa.gate_or_inside(gate), "inside")
        gate_only = [n for n in gate if n.label not in ("Home", "Library",
                                                        "Samples", "Explore")]
        self.assertEqual(qa.gate_or_inside(gate_only), "gate")
        splash = [node(text="YidMusic", bounds=(0, 0, 1080, 2400))]
        self.assertIsNone(qa.gate_or_inside(splash))
        self.assertIsNone(qa.gate_or_inside([]))

    def test_notification_dialog_button(self):
        xml = """<hierarchy>
        <node text="Allow YidMusic to send you notifications?" class="android.widget.TextView"
              package="com.android.permissioncontroller" bounds="[80,900][1000,1100]" />
        <node text="Allow" class="android.widget.Button" clickable="true"
              package="com.android.permissioncontroller" bounds="[80,1200][1000,1330]" />
        <node text="Don't allow" class="android.widget.Button" clickable="true"
              package="com.android.permissioncontroller" bounds="[80,1360][1000,1490]" />
        </hierarchy>"""
        btn = qa.notification_dialog_button(qa.parse_hierarchy(xml))
        self.assertEqual(btn.label, "Allow")
        # A stray Allow with no permission context is not tapped.
        stray = [node(text="Allow", clickable=True, bounds=(0, 0, 200, 100))]
        self.assertIsNone(qa.notification_dialog_button(stray))

    def test_update_dialog_later(self):
        xml = """<hierarchy>
        <node text="Update available — 1.2" class="android.widget.TextView" bounds="[80,900][1000,1000]" />
        <node text="Update now" class="android.widget.Button" clickable="true" bounds="[600,1200][1000,1330]" />
        <node text="Later" class="android.widget.Button" clickable="true" bounds="[80,1200][500,1330]" />
        </hierarchy>"""
        self.assertEqual(
            qa.update_dialog_later(qa.parse_hierarchy(xml)).label, "Later")
        stray = [node(text="Later", clickable=True, bounds=(0, 0, 200, 100))]
        self.assertIsNone(qa.update_dialog_later(stray))

    def test_launcher_detection(self):
        home = [node(text="YidMusic", package="com.google.android.apps.nexuslauncher",
                     bounds=(0, 0, 200, 200))]
        self.assertTrue(qa.looks_like_launcher(home, "com.yidmusic.app"))
        ours = home + [node(text="Home", package="com.yidmusic.app",
                            bounds=(0, 2200, 270, 2400))]
        self.assertFalse(qa.looks_like_launcher(ours, "com.yidmusic.app"))


class TestVisibilityAndChips(unittest.TestCase):
    def test_node_on_screen(self):
        self.assertTrue(qa.node_on_screen(
            node(bounds=(80, 400, 1000, 520)), 1080, 2400))
        # Centre under the bottom-bar zone / off the side: not tappable.
        self.assertFalse(qa.node_on_screen(
            node(bounds=(80, 2100, 1000, 2240)), 1080, 2400))
        self.assertFalse(qa.node_on_screen(
            node(bounds=(1000, 300, 1400, 380)), 1080, 2400))
        self.assertFalse(qa.node_on_screen(node(), 1080, 2400))

    def test_visible_match_skips_below_fold(self):
        below = node(text="Send feedback", desc="Send feedback",
                     clickable=True, bounds=(0, 2050, 1080, 2200))
        above = node(text="Send feedback", desc="Send feedback",
                     clickable=True, bounds=(0, 900, 1080, 1050))
        self.assertIs(qa.visible_match([below, above], "Send feedback",
                                       1080, 2400), above)
        self.assertIsNone(qa.visible_match([below], "Send feedback",
                                           1080, 2400))

    def test_chips_filter_offscreen_and_prefer_unselected(self):
        nodes = [
            node(text="All", desc="All", clickable=True, selected=True,
                 bounds=(40, 300, 180, 380)),
            node(text="Weddings", desc="Weddings", clickable=True,
                 bounds=(200, 300, 420, 380)),
            node(text="Artists", desc="Artists", clickable=True,
                 bounds=(1000, 300, 1400, 380)),  # centre off screen
        ]
        chips = [c.label for c in qa.chip_candidates(nodes, 2400,
                                                      screen_w=1080)]
        self.assertEqual(chips, ["Weddings", "All"])

    def test_chip_verified_selected_or_header(self):
        selected = [node(text="New releases", desc="New releases",
                         clickable=True, selected=True,
                         bounds=(40, 300, 320, 380))]
        self.assertTrue(qa.chip_verified(selected, "New releases", 2400))
        header = [node(text="Albums", bounds=(120, 90, 400, 160))]
        self.assertTrue(qa.chip_verified(header, "Albums", 2400))
        # The unselected chip itself, and a low section title, prove nil.
        chip = [node(text="Albums", desc="Albums", clickable=True,
                     bounds=(40, 300, 220, 380))]
        self.assertFalse(qa.chip_verified(chip, "Albums", 2400))
        section = [node(text="Artists", bounds=(40, 1500, 300, 1570))]
        self.assertFalse(qa.chip_verified(section, "Artists", 2400))


class TestPasswordAndSearchHelpers(unittest.TestCase):
    def test_password_field_length(self):
        self.assertEqual(qa.password_field_length(None), 0)
        self.assertEqual(qa.password_field_length(
            node(text="", desc="Password", password=True)), 0)
        self.assertEqual(qa.password_field_length(
            node(text="Password", desc="Password", password=True)), 0)
        self.assertEqual(qa.password_field_length(
            node(text="••••••••", desc="Password", password=True)), 8)
        self.assertEqual(qa.password_field_length(
            node(text="hunter2x", desc="Password", password=True)), 8)

    def test_search_query_from_catalog(self):
        payload = [
            {"artist": "Unknown artist", "artists": ["Unknown artist"]},
            {"artist": "Avraham Fried", "artists": ["Avraham Fried"]},
            {"artist": "Avraham Fried", "artists": ["Avraham Fried"]},
            {"artist": "Yaakov Shwekey", "artists": ["Yaakov Shwekey"]},
        ]
        self.assertEqual(qa.search_query_from_catalog(payload), "Avraham")
        self.assertEqual(qa.search_query_from_catalog({"songs": payload}),
                         "Avraham")
        self.assertEqual(qa.search_query_from_catalog([]), "")
        self.assertEqual(qa.search_query_from_catalog("junk"), "")

    def test_search_results_ignores_echo_and_empty_state(self):
        nodes = [
            node(text="Fried", cls="android.widget.EditText",
                 bounds=(80, 100, 1000, 220)),
            node(text='No results for "Fried"', bounds=(80, 600, 1000, 700)),
        ]
        rows, hits = qa.search_results(nodes, "Fried", 1080, 2400)
        self.assertEqual((rows, hits), ([], []))
        nodes.append(node(desc="Song: A Nigun by Avraham Fried",
                          clickable=True, bounds=(0, 900, 1080, 1080)))
        rows, hits = qa.search_results(nodes, "Fried", 1080, 2400)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(hits), 1)

    def test_player_overlay_detection(self):
        self.assertTrue(qa.has_player_overlay(
            [node(desc="Player: X by Y", bounds=(0, 0, 1080, 2400))]))
        self.assertFalse(qa.has_player_overlay(
            [node(desc="Now playing: X by Y", bounds=(0, 2000, 1080, 2200))]))


PKG = "com.yidmusic.app"
LAUNCHER = "com.google.android.apps.nexuslauncher"
SETTINGS = "com.android.settings"


def app_node(label, bounds=(0, 2200, 270, 2400), **kw):
    return node(text=label, desc=label, package=PKG, clickable=True,
                bounds=bounds, **kw)


def inside_nodes():
    return [app_node("Home", selected=True),
            app_node("Library", (810, 2200, 1080, 2400)),
            app_node("Settings", (950, 80, 1080, 210))]


def launcher_nodes():
    # run6 hierarchy 22: launcher icons labelled Home/Search.
    return [node(text="Home", desc="Home", package=LAUNCHER,
                 clickable=True, bounds=(0, 1800, 270, 2050)),
            node(text="Search", desc="Search", package=LAUNCHER,
                 clickable=True, bounds=(270, 1800, 540, 2050)),
            node(text="YidMusic", desc="Predicted app: YidMusic",
                 package=LAUNCHER, clickable=True,
                 bounds=(540, 1800, 810, 2050))]


def settings_nodes():
    # run6 hierarchy 34: Android Settings rows with our labels.
    return [node(text="Settings", desc="Settings", package=SETTINGS,
                 clickable=True, bounds=(0, 200, 1080, 350)),
            node(text="Notifications", desc="Notifications",
                 package=SETTINGS, clickable=True,
                 bounds=(0, 350, 1080, 500)),
            node(text="Family profiles", desc="Family profiles",
                 package=SETTINGS, clickable=True,
                 bounds=(0, 500, 1080, 650))]


def make_driver():
    d = object.__new__(qa.Driver)
    d.package = PKG
    d.base_url = "https://example.invalid"
    d.email = "qa@example.com"
    d.password = "secret"
    d.screen_w, d.screen_h = 1080, 2400
    d.counter = 0
    d._signed_in_once = True
    d._recovering = False
    d.relaunches = 0
    d._dump_in_app = False
    d._dump_foreign = ""
    d.records = []
    d.taps = []
    d.record = lambda name, status, detail="", shot="", hier="", t0=None: \
        d.records.append((name, status, detail))
    d.capture = lambda label, nodes=None: \
        (nodes if nodes is not None else d._capture_nodes, "s.png", "h.xml")
    d._last_nodes = []
    d._last_dump_at = 0.0
    d._dirty = True
    d.stats = {}
    d._settings_depths = {}
    d._settings_scan_complete = False
    d.deadline_seconds = 20 * 60
    d._run_t0 = qa.time.time()
    d.phase_times = []
    d._fail_shots = 0
    d._dump_via_tty = None
    d._component = ""
    d._keyboard_hidden = False
    d._capture_nodes = inside_nodes()
    d.app_pid = lambda: "1234"
    d.foreground_package = lambda: ""
    d.recover_anr = lambda nodes: False
    d.dismiss_update_dialog = lambda nodes=None: False
    d.dismiss_notification_dialog = lambda nodes=None: False
    d.crash_dialog = lambda nodes: ""
    d.media_state = lambda: None
    d.shell = lambda *a, **kw: (0, "")
    d._player_expected_open = False
    return d


class TestForegroundState(unittest.TestCase):
    def test_launcher_and_settings_are_foreign(self):
        self.assertEqual(qa.foreground_state(launcher_nodes(), PKG),
                         (False, LAUNCHER))
        self.assertEqual(qa.foreground_state(settings_nodes(), PKG),
                         (False, SETTINGS))
        self.assertEqual(qa.foreground_state(inside_nodes(), PKG),
                         (True, ""))
        self.assertEqual(qa.foreground_state([], PKG), (False, "unknown"))

    def test_dumpsys_wins_over_hierarchy(self):
        # App nodes in a stale dump do not make Settings foreground ours.
        self.assertEqual(
            qa.foreground_state(inside_nodes(), PKG, SETTINGS),
            (False, SETTINGS))
        self.assertEqual(qa.foreground_state([], PKG, PKG), (True, ""))
        # Permission dialog over the app: not tappable app foreground.
        self.assertEqual(
            qa.foreground_state(
                inside_nodes(), PKG, "com.android.permissioncontroller"),
            (False, "com.android.permissioncontroller"))

    def test_parse_foreground_package(self):
        self.assertEqual(qa.parse_foreground_package(
            "  mCurrentFocus=Window{abc u0 com.yidmusic.app/"
            "com.yidmusic.app.MainActivity}\n"), PKG)
        self.assertEqual(qa.parse_foreground_package(
            "  mFocusedApp=ActivityRecord{abc u0 com.android.settings/"
            ".Settings t42}\n"), SETTINGS)
        self.assertEqual(qa.parse_foreground_package(
            "    topResumedActivity=ActivityRecord{abc u0 "
            "com.google.android.apps.nexuslauncher/.NexusLauncherActivity"
            " t1}\n"), LAUNCHER)
        self.assertEqual(qa.parse_foreground_package("nothing"), "")

    def test_labels_filtered_by_package(self):
        mixed = launcher_nodes() + settings_nodes() + inside_nodes()
        home = qa.best_match(mixed, "Home", exact=True, prefer_bottom=True,
                             package=PKG)
        self.assertEqual(home.package, PKG)
        self.assertIsNone(qa.best_match(settings_nodes(), "Settings",
                                        exact=True, package=PKG))
        self.assertIsNone(qa.visible_match(settings_nodes(), "Notifications",
                                           1080, 2400, package=PKG))
        self.assertFalse(qa.is_inside_app(launcher_nodes(), package=PKG))
        self.assertTrue(qa.is_inside_app(inside_nodes(), package=PKG))
        self.assertEqual(qa.in_package(mixed, PKG), inside_nodes())


class TestEnsureInApp(unittest.TestCase):
    def test_relaunches_from_launcher_and_waits_inside(self):
        d = make_driver()
        dumps = iter([launcher_nodes(), inside_nodes()])
        d.dump = lambda label=None: (next(dumps), "")
        starts = []
        d._start_app = lambda: starts.append(1)
        d.wait_in_app = lambda timeout=45: (inside_nodes(), "inside")
        nodes, ok = d.ensure_in_app("bottom bar Samples")
        self.assertTrue(ok)
        self.assertEqual(starts, [1])
        self.assertEqual(d.relaunches, 1)
        self.assertTrue(qa.is_inside_app(nodes, package=PKG))

    def test_relaunches_from_android_settings(self):
        d = make_driver()
        d.dump = lambda label=None: (settings_nodes(), "")
        d._start_app = lambda: None
        d.wait_in_app = lambda timeout=45: (inside_nodes(), "inside")
        _, ok = d.ensure_in_app("additions settings rows")
        self.assertTrue(ok)
        self.assertEqual(d.relaunches, 1)

    def test_no_relaunch_when_already_inside(self):
        d = make_driver()
        d.dump = lambda label=None: (inside_nodes(), "")
        d._start_app = lambda: self.fail("must not relaunch")
        _, ok = d.ensure_in_app("x")
        self.assertTrue(ok)
        self.assertEqual(d.relaunches, 0)

    def test_still_outside_after_relaunches_fails(self):
        d = make_driver()
        d.dump = lambda label=None: (launcher_nodes(), "")
        starts = []
        d._start_app = lambda: starts.append(1)
        d.wait_in_app = lambda timeout=45: (launcher_nodes(), None)
        _, ok = d.ensure_in_app("x", timeout=1)
        self.assertFalse(ok)
        self.assertEqual(len(starts), 3)

    def test_gate_after_being_inside_signs_in_again(self):
        d = make_driver()
        gate = [app_node("Sign in", (80, 920, 1000, 1040)),
                node(text="Email", desc="Email", package=PKG,
                     cls="android.widget.EditText", clickable=True,
                     bounds=(80, 400, 1000, 520))]
        dumps = iter([gate, inside_nodes()])
        d.dump = lambda label=None: (next(dumps), "")
        d.sign_in = lambda: True
        _, ok = d.ensure_in_app("x")
        self.assertTrue(ok)


    def test_fresh_in_app_dump_is_reused_without_redumping(self):
        import time as _time
        d = make_driver()
        d._last_nodes = inside_nodes()
        d._last_dump_at = _time.time()
        d._dirty = False
        d._dump_in_app = True
        d._dump_foreign = ""
        d.dump = lambda label=None: self.fail("must reuse cached dump")
        nodes, ok = d.ensure_in_app("x")
        self.assertTrue(ok)
        self.assertEqual(nodes, d._last_nodes)
        # After a tap/swipe (dirty) the cache must not be reused.
        d._dirty = True
        d.dump = lambda label=None: (inside_nodes(), "")
        _, ok = d.ensure_in_app("x")
        self.assertTrue(ok)


class TestTapGuards(unittest.TestCase):
    def test_tap_node_refuses_foreign_label(self):
        d = make_driver()
        tapped = []
        d.tap = lambda x, y, settle=1.2, allow_foreign=False: \
            tapped.append((x, y)) or True
        self.assertFalse(d.tap_node(settings_nodes()[0]))
        self.assertFalse(d.tap_node(launcher_nodes()[0]))
        self.assertEqual(tapped, [])
        self.assertTrue(d.tap_node(inside_nodes()[0]))
        self.assertEqual(len(tapped), 1)
        # Permission-dialog Allow is the deliberate exception.
        allow = node(text="Allow", clickable=True,
                     package="com.android.permissioncontroller",
                     bounds=(80, 1200, 1000, 1330))
        self.assertTrue(d.tap_node(allow, allow_foreign=True))

    def test_raw_tap_and_swipe_refused_outside_app(self):
        d = make_driver()
        d._dump_in_app, d._dump_foreign = False, LAUNCHER
        d.shell = lambda *a, **kw: self.fail("must not tap/swipe outside")
        d.ensure_in_app = lambda context="", timeout=45: \
            (launcher_nodes(), False)
        self.assertFalse(qa.Driver.tap(d, 100, 100, settle=0))
        self.assertFalse(qa.Driver.swipe_up(d, settle=0))

    def test_back_never_pressed_outside_and_recovers_exit(self):
        d = make_driver()
        keys = []
        d.shell = lambda *a, **kw: keys.append(a) or (0, "")
        # Already outside and relaunch fails: no Back into Settings.
        d.ensure_in_app = lambda context="", timeout=45: \
            (settings_nodes(), False)
        self.assertFalse(qa.Driver.back(d, settle=0))
        self.assertEqual(keys, [])
        # Inside, Back exits, ensure relaunches: back() reports ok.
        states = iter([(inside_nodes(), True), (inside_nodes(), True)])
        d.ensure_in_app = lambda context="", timeout=45: next(states)
        self.assertTrue(qa.Driver.back(d, settle=0))
        self.assertEqual(len(keys), 1)


class TestCascadeSteps(unittest.TestCase):
    def test_bottom_bar_relaunches_instead_of_tapping_launcher(self):
        d = make_driver()
        d.ensure_in_app = lambda context="", timeout=45: \
            (inside_nodes(), True)
        tapped = []
        d.tap = lambda x, y, settle=0.7, allow_foreign=False: \
            tapped.append((x, y)) or True
        d.dump = lambda label=None: (inside_nodes(), "")
        self.assertTrue(qa.Driver.tap_bottom_bar(d, "Home"))
        # Home item bounds (0,2200)-(270,2400): centre-x, label end.
        self.assertEqual(tapped, [(135, 2350)])
        self.assertEqual(d.records[-1][1], "pass")

    def test_bottom_bar_fails_without_tapping_when_outside(self):
        d = make_driver()
        d.ensure_in_app = lambda context="", timeout=45: \
            (launcher_nodes(), False)
        d._capture_nodes = launcher_nodes()
        d.tap_node = lambda *a, **kw: self.fail("must not tap outside")
        self.assertFalse(qa.Driver.tap_bottom_bar(d, "Samples"))
        self.assertEqual(d.records[-1][1], "fail")
        self.assertIn("not tapping", d.records[-1][2])

    def test_tap_label_never_taps_android_settings(self):
        d = make_driver()
        # find_visible_scrolling ensures/relaunches; still outside.
        d.ensure_in_app = lambda context="", timeout=45: \
            (settings_nodes(), False)
        d._capture_nodes = settings_nodes()
        d.tap_node = lambda *a, **kw: self.fail("must not tap outside")
        self.assertFalse(qa.Driver._tap_label(
            d, "Notifications", "Mark all as read",
            "additions: notifications", max_swipes=0))
        self.assertEqual(d.records[-1][1], "fail")

    def test_close_player_taps_close_not_back(self):
        d = make_driver()
        player = inside_nodes() + [
            node(desc="Player: X by Y", package=PKG,
                 bounds=(0, 0, 1080, 2400)),
            node(desc="Pause", package=PKG, clickable=True,
                 bounds=(470, 1900, 610, 2040)),
            node(desc="Close player", package=PKG, clickable=True,
                 bounds=(40, 80, 160, 200)),
        ]
        closed = inside_nodes()
        dumps = iter([closed])
        d.ensure_in_app = lambda context="", timeout=45: \
            (player if context == "close player" else closed, True)
        d.dump = lambda label=None: (next(dumps), "")
        tapped = []
        d.tap_node = lambda n, settle=1.2, allow_foreign=False: \
            tapped.append(n.label) or True
        d.back = lambda settle=1.0: self.fail("Back must not close player")
        qa.Driver.close_player_overlay(d)
        self.assertEqual(tapped, ["Close player"])

    def test_close_player_node_filtered_by_package(self):
        foreign = node(desc="Close player", package=SETTINGS,
                       clickable=True, bounds=(40, 80, 160, 200))
        self.assertIsNone(qa.close_player_node([foreign], package=PKG))

    def test_player_overlay_detected_without_player_desc(self):
        # run12: overlay covered the bar but its 'Player:' container
        # description was not in the hierarchy (title ''). Its leaf
        # controls still prove the player is up.
        for desc in ("Close player", "Playback position"):
            self.assertTrue(qa.has_player_overlay(
                [node(desc=desc, package=PKG, bounds=(0, 0, 100, 100))],
                package=PKG))
        self.assertFalse(qa.has_player_overlay(
            [node(desc="Close player", package=SETTINGS,
                  bounds=(0, 0, 100, 100))], package=PKG))

    def test_mini_title_ignores_now_playing_list_row(self):
        row = node(desc="Now playing: X by Y", package=PKG,
                   bounds=(0, 900, 1080, 1080))
        mini = node(desc="Now playing: X by Y (paused)", package=PKG,
                    bounds=(0, 2050, 1080, 2200))
        self.assertEqual(qa.mini_title([row], 2400, package=PKG), "")
        self.assertEqual(qa.mini_title([row, mini], 2400, package=PKG),
                         "X by Y")

    def test_bottom_bar_tap_point_on_label_end(self):
        item = app_node("Library", (810, 2200, 1080, 2400))
        self.assertEqual(qa.bottom_bar_tap_point(item, 2400), (945, 2350))
        self.assertIsNone(qa.bottom_bar_tap_point(None, 2400))

    def test_bottom_bar_closes_player_overlay_first(self):
        # run12 cascade: song step left the player up, Samples and
        # Library taps landed on it and never selected.
        d = make_driver()
        player = inside_nodes() + [
            node(desc="Close player", package=PKG, clickable=True,
                 bounds=(40, 80, 160, 200)),
            node(desc="Pause", package=PKG, clickable=True,
                 bounds=(470, 1900, 610, 2040)),
        ]
        library = [app_node("Home"),
                   app_node("Library", (810, 2200, 1080, 2400))]
        state = {"closed": False, "bar": False}
        events = []
        selected = [app_node("Home"),
                    app_node("Library", (810, 2200, 1080, 2400),
                             selected=True)]

        def ensure(context="", timeout=45):
            return (library if state["closed"] else player), True

        def tap_node(n, settle=0.7, allow_foreign=False):
            events.append(n.label)
            if n.label == "Close player":
                state["closed"] = True
            return True

        def tap(x, y, settle=0.35, allow_foreign=False):
            events.append(("bar", x, y))
            state["bar"] = True
            return True

        d.ensure_in_app = ensure
        d.tap_node = tap_node
        d.tap = tap
        d.dump = lambda label=None: \
            ((selected if state["bar"] else
              library if state["closed"] else player), "")
        d.back = lambda settle=0.7: self.fail("Back must not close player")
        self.assertTrue(qa.Driver.tap_bottom_bar(d, "Library",
                                                 evidence=False))
        self.assertEqual(events, ["Close player",
                                  ("bar", 945, 2350)])
        self.assertEqual(d.records[-1][1], "pass")

    def test_final_state_must_be_inside_app(self):
        d = make_driver()
        d.ensure_in_app = lambda context="", timeout=45: \
            (launcher_nodes(), False)
        d._capture_nodes = launcher_nodes()
        d.foreground_package = lambda: LAUNCHER
        d.tap_bottom_bar = lambda label, evidence=True, force=False: \
            self.fail("no tap outside")
        d.swipe_up = lambda settle=0.45: self.fail("no swipe outside")
        self.assertFalse(qa.Driver.final_state(d))
        self.assertEqual(d.records[-1], ("final state", "fail",
                                         d.records[-1][2]))
        self.assertIn("not inside the app", d.records[-1][2])

    def test_final_state_recovers_to_home(self):
        d = make_driver()
        d.ensure_in_app = lambda context="", timeout=45: \
            (inside_nodes(), True)
        d.tap_bottom_bar = lambda label, evidence=True, force=False: True
        d.swipe_up = lambda settle=0.45: True
        d._capture_nodes = inside_nodes()
        d.foreground_package = lambda: PKG
        self.assertTrue(qa.Driver.final_state(d))
        self.assertEqual(d.records[-1][1], "pass")


class TestSpeedPaths(unittest.TestCase):
    """The run must stay fast without dropping checks: navigation
    taps verify from a dump (no screenshot), settings rows are
    collected in one pass and jumped to by depth, waits reuse a
    fresh dump, and playback polling does not burn dumpsys/pidof."""

    def test_navigation_bottom_bar_verifies_without_capture(self):
        d = make_driver()
        unselected = [app_node("Home"),
                      app_node("Library", (810, 2200, 1080, 2400))]
        d.ensure_in_app = lambda context="", timeout=45: \
            (unselected, True)
        tapped = []
        d.tap = lambda x, y, settle=0.7, allow_foreign=False: \
            tapped.append(((x, y), settle)) or True
        d.dump = lambda label=None: (
            [app_node("Home", selected=True),
             app_node("Library", (810, 2200, 1080, 2400))], "")
        d.capture = lambda label, nodes=None: \
            self.fail("navigation tap must not capture")
        self.assertTrue(qa.Driver.tap_bottom_bar(d, "Home",
                                                 evidence=False))
        self.assertEqual(tapped, [((135, 2350), 0.35)])
        self.assertEqual(d.records[-1][1], "pass")
        self.assertIn("navigation", d.records[-1][2])

    def test_navigation_to_selected_tab_does_not_tap(self):
        d = make_driver()
        d.close_player_overlay = lambda: None
        d.ensure_in_app = lambda context="", timeout=45: \
            (inside_nodes(), True)  # Home already selected
        d.tap = lambda *a, **kw: self.fail("already on Home: no tap")
        d.dump = lambda label=None: self.fail("no verify dump needed")
        self.assertTrue(qa.Driver.tap_bottom_bar(d, "Home",
                                                 evidence=False))
        self.assertIn("already selected", d.records[-1][2])

    def test_collect_visible_depths_and_page_plan(self):
        depths = {}
        top = [app_node("Equalizer", (0, 400, 1080, 550)),
               app_node("Premium", (0, 2300, 1080, 2450))]  # below fold
        qa.collect_visible_depths(depths, top,
                                  ["Equalizer", "Premium"], 0,
                                  1080, 2400, package=PKG)
        self.assertEqual(depths, {"Equalizer": 0})
        qa.collect_visible_depths(
            depths, [app_node("Premium", (0, 900, 1080, 1050))],
            ["Equalizer", "Premium"], 6, 1080, 2400, package=PKG)
        self.assertEqual(depths, {"Equalizer": 0, "Premium": 6})
        # Blind to depth-2, then checked; absent from a complete
        # scan fails fast; absent from an incomplete scan searches.
        self.assertEqual(qa.page_search_plan(6, True), (4, 4))
        self.assertEqual(qa.page_search_plan(1, True), (0, 4))
        self.assertEqual(qa.page_search_plan(None, True), (0, 0))
        self.assertEqual(qa.page_search_plan(None, False), (0, 14))

    def test_blind_swipes_only_after_foreground_dump(self):
        d = make_driver()
        events = []
        target = [app_node("Premium", (0, 900, 1080, 1050))]
        dumps = iter([inside_nodes(), target])
        def ensure(context="", timeout=45):
            events.append("ensure")
            return next(dumps), True
        d.ensure_in_app = ensure
        d.swipe_up_many = lambda count, settle=0.25: events.append(
            f"swipe-many-{count}") or True
        d.swipe_up = lambda settle=0.25: self.fail(
            "blind jump must batch into one adb call")
        nodes, node = qa.Driver.find_visible_scrolling(
            d, "Premium", max_swipes=4, blind_swipes=5)
        self.assertIsNotNone(node)
        # Foreground verified first, then one batched blind jump
        # with no dumps between swipes, then the checked dump.
        self.assertEqual(events, ["ensure", "swipe-many-5", "ensure"])

    def test_find_scrolls_back_up_when_below_target_row(self):
        # Batched scan leaves Settings deep; a shallow row above the
        # viewport must be reached by blind-scrolling back up, not
        # by downward search (which can never find it).
        d = make_driver()
        deep = [app_node("Premium", (0, 900, 1080, 1050))]
        shallow = [app_node("Equalizer", (0, 900, 1080, 1050))]
        dumps = iter([deep, shallow])
        d.ensure_in_app = lambda context="", timeout=45: \
            (next(dumps), True)
        downs = []
        d.swipe_down_many = lambda count, settle=0.25: \
            downs.append(count) or True
        d.swipe_up_many = lambda count, settle=0.25: self.fail(
            "must scroll up, not down")
        nodes, node = qa.Driver.find_visible_scrolling(
            d, "Equalizer", max_swipes=4,
            depth_map={"Equalizer": 1, "Premium": 6}, target_depth=1)
        self.assertIsNotNone(node)
        self.assertEqual(downs, [7])  # current 6 - target 1 + 2 margin

    def test_wait_for_reuses_fresh_untouched_dump(self):
        import time as _time
        d = make_driver()
        d._last_nodes = inside_nodes()
        d._last_dump_at = _time.time()
        d._dirty = False
        d.dump = lambda label=None: self.fail("must reuse cached dump")
        nodes, value = qa.Driver.wait_for(
            d, lambda ns: qa.is_inside_app(ns, package=PKG),
            timeout=5, label="inside")
        self.assertTrue(value)
        # Dirty (something tapped since): must dump again.
        d._dirty = True
        d.dump = lambda label=None: (inside_nodes(), "")
        _, value = qa.Driver.wait_for(
            d, lambda ns: qa.is_inside_app(ns, package=PKG),
            timeout=5, label="inside")
        self.assertTrue(value)

    def test_verify_playing_polls_without_pid_or_repeated_audio(self):
        # QA47: proof polls the media session, never hierarchy dumps.
        d = make_driver()
        frames = iter([
            {"title": "Song", "state": 3, "position_ms": 0},
            {"title": "Song", "state": 3, "position_ms": 1000},
            {"title": "Song", "state": 3, "position_ms": 2000}])
        d.media_state = lambda: next(frames)
        d.dump = lambda label=None: self.fail("no dump during playback")
        d.app_pid = lambda: self.fail("no pidof per poll")
        audio = []
        d.audio_active = lambda: audio.append(1) or False
        ok, detail, _ = qa.Driver.verify_playing(d, "song", timeout=30,
                                                 poll=0)
        self.assertTrue(ok, detail)
        self.assertIn("advanced", detail)
        self.assertLessEqual(len(audio), 1)

    def test_parse_media_session_our_package_only(self):
        text = """package=com.example.other
      state=PlaybackState {state=3, position=9000, speed=1.0}
        android.media.metadata.TITLE=Other
      package=com.yidmusic.app
      state=PlaybackState {state=2, position=35000, speed=0.0}
        android.media.metadata.TITLE=Heilige Shefelech
"""
        ms = qa.parse_media_session(text, package=PKG)
        self.assertEqual(ms["title"], "Heilige Shefelech")
        self.assertEqual(ms["state"], 2)
        self.assertEqual(ms["position_ms"], 35000)

    def test_final_state_no_dumpsys_when_hierarchy_in_app(self):
        d = make_driver()
        d.ensure_in_app = lambda context="", timeout=45: \
            (inside_nodes(), True)
        d.tap_bottom_bar = lambda label, evidence=True, force=False: True
        d.swipe_up = lambda settle=0.45: True
        d._capture_nodes = inside_nodes()
        d.foreground_package = lambda: \
            self.fail("dumpsys only when hierarchy looks foreign")
        self.assertTrue(qa.Driver.final_state(d))

    def test_report_has_per_step_timing_and_counters(self):
        import json as _json
        import tempfile
        d = make_driver()
        with tempfile.TemporaryDirectory() as tmp:
            d.out = qa.Path(tmp)
            d.report = qa.Report(package=PKG, base_url="https://x")
            d.report.steps = [
                qa.Step(name="fast", status="pass", seconds=1.5),
                qa.Step(name="slow", status="pass", seconds=42.0),
            ]
            d.stats = {"hierarchy dump": {"count": 10, "seconds": 25.0}}
            d.deadline_seconds = 1200
            d.phase_times = [{"name": "song", "seconds": 30.0}]
            d._run_t0 = qa.time.time() - 60
            qa.Driver.write_report(d)
            md = (d.out / "report.md").read_text()
            data = _json.loads((d.out / "report.json").read_text())
        self.assertIn("| Step | Result | Time |", md)
        self.assertIn("42.0s", md)
        self.assertIn("Slowest steps", md)
        self.assertIn("hierarchy dump x10", md)
        self.assertGreaterEqual(data["total_seconds"], 59)
        self.assertEqual(data["timing"]["steps_by_seconds"][0]["name"],
                         "slow")
        self.assertEqual(
            data["timing"]["counters"]["hierarchy dump"]["count"], 10)
        self.assertEqual(data["timing"]["deadline_seconds"], 1200)
        self.assertEqual(data["timing"]["phases"][0]["name"], "song")
        self.assertIn("internal deadline 20 min", md)



class TestDeadlineAndBatching(unittest.TestCase):
    def test_estimate_scroll_depth_from_visible_rows(self):
        depths = {"Equalizer": 1, "Premium": 6, "Send feedback": 9}
        nodes = [app_node("Premium", (0, 900, 1080, 1050)),
                 app_node("Send feedback", (0, 1200, 1080, 1350))]
        self.assertEqual(
            qa.estimate_scroll_depth(nodes, depths, 1080, 2400,
                                     package=PKG), 6)
        # Nothing recorded visible: page rebuilt at the top.
        self.assertEqual(
            qa.estimate_scroll_depth(inside_nodes(), depths, 1080,
                                     2400, package=PKG), 0)

    def test_capture_is_screenshot_free(self):
        import tempfile
        d = make_driver()
        with tempfile.TemporaryDirectory() as tmp:
            d.hiers = qa.Path(tmp)
            d.screenshot = lambda label: self.fail(
                "happy-path capture must not screenshot")
            nodes, shot, hier = qa.Driver.capture(
                d, "tab-home", nodes=inside_nodes())
        self.assertEqual(shot, "")
        self.assertTrue(hier.endswith(".txt"))

    def test_deadline_caps_settles_instead_of_skipping(self):
        import time as _time
        d = make_driver()
        d.deadline_seconds = 1200
        d._run_t0 = _time.time() - 1300  # past the deadline
        self.assertLess(qa.Driver.remaining(d), 0)
        t0 = _time.time()
        qa.Driver._sleep(d, 5.0)
        self.assertLess(_time.time() - t0, 0.5)

    def test_settings_visit_batches_pages_car_feedback(self):
        d = make_driver()
        page_labels = ["Equalizer", "Smart downloads",
                       "Family profiles", "Premium",
                       "Your year in music", "Top Charts",
                       "Mood mixes", "Wedding planner"]
        depths = {label: i for i, label in enumerate(page_labels)}
        depths["Open car mode"] = 8
        depths["Send feedback"] = 9
        settings_nodes = [
            app_node("Check for updates", (0, 400, 1080, 550)),
            app_node("Send feedback", (0, 900, 1080, 1050)),
            node(desc="Write your feedback", package=PKG,
                 bounds=(0, 600, 1080, 800)),
            app_node("Exit car mode", (0, 1500, 1080, 1650)),
        ]
        entries = []
        d._home_entry = lambda label: (entries.append(label)
                                       or (settings_nodes,
                                           app_node("Settings",
                                                    (950, 80, 1080, 210))))
        d.tap_node = lambda n, settle=0.3, allow_foreign=False: True
        d.wait_for = lambda pred, timeout=30, interval=0.1, label="": \
            (settings_nodes, True)
        d._scan_page = lambda collect, wanted, max_depth=28: \
            (set(wanted), depths, True, settings_nodes)
        tapped_pages = []
        def tap_label(label, marker, name, **kw):
            tapped_pages.append(label)
            d.records.append((name, "pass", "tapped"))
            return True
        d._tap_label = tap_label
        d.find_visible_scrolling = lambda label, **kw: \
            (settings_nodes, app_node(label, (0, 900, 1080, 1050)))
        d.ensure_in_app = lambda context="", timeout=45: \
            (settings_nodes, True)
        d.hide_keyboard = lambda: None
        backs = []
        d.back = lambda settle=0.4, verify=True: backs.append(1) or True
        qa.Driver.exercise_settings_additions(d)
        # One Settings entry, shallowest 3 pages tapped, every page
        # recorded, car + feedback from the same visit.
        self.assertEqual(entries, ["Settings"])
        self.assertEqual(tapped_pages, page_labels[:3])
        names = [name for name, status, detail in d.records]
        for expected in ("settings", "additions: settings rows",
                         "additions: equalizer", "additions: premium",
                         "additions: wedding planner page",
                         "additions: car mode", "feedback"):
            self.assertIn(expected, names)
        self.assertTrue(all(status == "pass"
                            for _, status, _ in d.records))
        scan_verified = [detail for name, _, detail in d.records
                         if "verified visible/clickable" in detail]
        self.assertEqual(len(scan_verified), 5)


class TestSongTapRobustness(unittest.TestCase):
    """run11: tapped 'Song: MusicBlitz - Meir Nussenzweig - Ratzon by
    MusicBlitz' once and no player/mini appeared. The tap must land
    on a fully-visible row, retry once, then try the next rows."""

    def song(self, title, bounds):
        return node(desc=f"Song: {title} by Singer", package=PKG,
                    clickable=True, bounds=bounds)

    def home(self, rows):
        return rows + [app_node("Home", selected=True),
                       app_node("Library", (810, 2200, 1080, 2400))]

    def test_row_fully_visible_rejects_partial_rows(self):
        full = self.song("A", (0, 900, 1080, 1080))
        under_bar = self.song("B", (0, 2000, 1080, 2240))
        clipped_top = self.song("C", (0, -60, 1080, 120))
        shelf_clip = self.song("D", (820, 900, 1270, 1350))
        self.assertTrue(qa.row_fully_visible(full, 1080, 2400,
                                             bottom_limit=2200))
        # Centre is on screen, but the bottom is under the bar: the
        # run11 tap landed on the bar, not the row.
        self.assertFalse(qa.row_fully_visible(under_bar, 1080, 2400,
                                              bottom_limit=2200))
        self.assertFalse(qa.row_fully_visible(clipped_top, 1080, 2400,
                                              bottom_limit=2200))
        self.assertFalse(qa.row_fully_visible(shelf_clip, 1080, 2400,
                                              bottom_limit=2200))

    def test_content_bottom_limit_bar_mini_and_list_row(self):
        bar = self.home([])
        self.assertEqual(qa.content_bottom_limit(bar, 2400, package=PKG),
                         2200)
        mini = bar + [node(desc="Now playing: X by Y", package=PKG,
                           bounds=(0, 2020, 1080, 2200))]
        self.assertEqual(qa.content_bottom_limit(mini, 2400, package=PKG),
                         2020)
        # A "Now playing:" row inside the list is not the mini player.
        listed = bar + [node(desc="Now playing: X by Y", package=PKG,
                             clickable=True, bounds=(0, 1500, 1080, 1680))]
        self.assertEqual(
            qa.content_bottom_limit(listed, 2400, package=PKG), 2200)
        self.assertEqual(qa.content_bottom_limit([], 2400), 2112)

    def test_song_tap_point_centre_left_inside_row(self):
        row = self.song("A", (0, 900, 1080, 1080))
        x, y = qa.song_tap_point(row, 1080)
        self.assertEqual((x, y), (378, 990))
        self.assertLess(x, 1080 * 0.55)  # never the trailing More button
        card = self.song("B", (560, 900, 1010, 1350))
        x, y = qa.song_tap_point(card, 1080)
        self.assertTrue(560 < x < 1010)
        self.assertEqual(y, 1125)

    def test_candidates_prefer_fully_visible_rows(self):
        partial = self.song("Partial", (0, 2000, 1080, 2240))
        lower = self.song("Lower", (0, 1500, 1080, 1680))
        upper = self.song("Upper", (0, 900, 1080, 1080))
        rows = qa.song_candidates(self.home([partial, lower, upper]),
                                  1080, 2400, package=PKG)
        self.assertEqual([r.desc for r in rows],
                         [upper.desc, lower.desc, partial.desc])

    def fake_song_driver(self, home_nodes, opens_on_tap):
        d = make_driver()
        state = {"taps": 0, "player": False, "paused": False,
                 "closed": False}
        player = [node(desc="Player: C by Singer", package=PKG,
                       bounds=(0, 0, 1080, 2400)),
                  app_node("Next song", (760, 1900, 900, 2040)),
                  app_node("Pause", (470, 1900, 610, 2040)),
                  app_node("Close player", (20, 80, 160, 220))]
        paused = [node(desc="Player: C by Singer", package=PKG,
                       bounds=(0, 0, 1080, 2400)),
                  app_node("Play", (470, 1900, 610, 2040)),
                  app_node("Close player", (20, 80, 160, 220))]
        mini = [node(desc="Now playing: C by Singer", package=PKG,
                     bounds=(0, 2020, 1080, 2200))] + self.home([])

        def dump(label=None):
            if state["closed"]:
                return mini, ""
            if state["paused"]:
                return paused, ""
            if state["player"]:
                return player, ""
            return home_nodes, ""

        def tap(x, y, settle=0.7, allow_foreign=False):
            state["taps"] += 1
            d.taps.append((x, y))
            if opens_on_tap and state["taps"] >= opens_on_tap:
                state["player"] = True
            return True

        def tap_node(n, settle=0.7, allow_foreign=False):
            if n.label == "Pause":
                state["paused"] = True
            elif n.label == "Close player":
                state["closed"] = True
            return True

        def wait_for(predicate, timeout=30, interval=0.25, label=""):
            nodes, _ = dump()
            return nodes, predicate(nodes) or None

        d.dump = dump
        d.tap = tap
        d.tap_node = tap_node
        d.wait_for = wait_for
        d.tap_bottom_bar = lambda label, evidence=True, force=False: True
        d.wait_catalog = lambda timeout=45: (home_nodes, True)
        d.verify_playing = lambda label, timeout=30, poll=0.1, seed_nodes=None, **kw: \
            (True, "position advanced", player)
        d.ensure_in_app = lambda context="", timeout=45: (dump()[0], True)
        d._capture_nodes = home_nodes
        return d, state

    def test_retry_same_row_then_player(self):
        home = self.home([self.song("A", (0, 900, 1080, 1080))])
        d, state = self.fake_song_driver(home, opens_on_tap=2)
        nodes, tap_at, taps, crashed, _ = \
            qa.Driver.tap_song_until_player(d, "Song: A by Singer", home)
        self.assertEqual(taps, 2)
        self.assertIsNotNone(tap_at)
        self.assertFalse(crashed)
        self.assertEqual(d.taps, [(378, 990), (378, 990)])

    def test_exercise_tries_next_rows_up_to_three(self):
        home = self.home([self.song("A", (0, 900, 1080, 1080)),
                          self.song("B", (0, 1100, 1080, 1280)),
                          self.song("C", (0, 1300, 1080, 1480)),
                          self.song("D", (0, 1500, 1080, 1680))])
        # A x2 and B x2 miss; C opens on its first tap (tap 5).
        d, state = self.fake_song_driver(home, opens_on_tap=5)
        qa.Driver._exercise_song_inner(d)
        self.assertEqual(state["taps"], 5)
        records = {name: (status, detail)
                   for name, status, detail in d.records}
        self.assertEqual(records["play a song"][0], "pass")
        self.assertIn("Song: C by Singer", records["play a song"][1])
        self.assertEqual(records["instant start"][0], "pass")

    def test_exercise_fails_after_three_rows_retried(self):
        home = self.home([self.song(t, (0, 900 + i * 200, 1080,
                                        1080 + i * 200))
                          for i, t in enumerate("ABCD")])
        d, state = self.fake_song_driver(home, opens_on_tap=None)
        backs = []
        d.back = lambda settle=0.4, verify=True: backs.append(1) or True
        qa.Driver._exercise_song_inner(d)
        # 3 rows x (tap + retry), then one Back+Home recovery retry
        # of the whole step (run24: no player from any row).
        self.assertEqual(state["taps"], 12)
        self.assertEqual(len(backs), 1)
        name, status, detail = d.records[-1]
        self.assertEqual((name, status), ("play a song", "fail"))
        self.assertIn("Song: A by Singer", detail)
        self.assertIn("Song: C by Singer", detail)
        self.assertNotIn("'Song: D by Singer'",
                         detail.split("labels seen")[0])

    def test_ensure_visible_scrolls_partial_row_into_view(self):
        partial = self.song("A", (0, 2000, 1080, 2240))
        moved = self.song("A", (0, 1700, 1080, 1940))
        d, _ = self.fake_song_driver(self.home([partial]), None)
        swipes = []
        d.swipe_by = lambda dy, settle=0.5: swipes.append(dy) or True
        d.dump = lambda label=None: (self.home([moved]), "")
        nodes, row = qa.Driver.ensure_song_row_visible(
            d, "Song: A by Singer", self.home([partial]))
        self.assertEqual(swipes, [2240 - 2200 + 24])
        self.assertEqual(row.bounds, moved.bounds)

    def test_ensure_visible_skips_side_clipped_card(self):
        card = self.song("A", (820, 900, 1270, 1350))
        d, _ = self.fake_song_driver(self.home([card]), None)
        d.swipe_by = lambda dy, settle=0.5: self.fail(
            "vertical scroll cannot fix a side-clipped card")
        nodes, row = qa.Driver.ensure_song_row_visible(
            d, "Song: A by Singer", self.home([card]))
        self.assertIsNone(row)



class TestScanAndSwipeRegression(unittest.TestCase):
    """Run 52794158707: fast fling swipes jumped over Settings rows
    between scan dumps, and the scan recorded desc-or-text only."""

    def test_swipe_up_is_gentle_and_matches_blind_jump(self):
        # True slow drag via motionevent steps + hold before UP:
        # `input swipe` flung Settings sections at every duration.
        d = make_driver()
        cmds = []
        d.shell = lambda *a, **kw: cmds.append(a) or (0, "")
        d._sleep = lambda *_: None
        self.assertTrue(qa.Driver.swipe_up(d, settle=0))
        cmd = cmds[-1][0]
        self.assertIn("input motionevent DOWN 540 1728", cmd)
        self.assertIn("input motionevent UP 540 1008", cmd)
        self.assertIn("sleep 0.25; input motionevent UP", cmd)
        cmds.clear()
        self.assertTrue(qa.Driver.swipe_up_many(d, 2, settle=0))
        self.assertEqual(cmds[-1][0].count("motionevent DOWN"), 2)
        self.assertIn("input motionevent UP 540 1008", cmds[-1][0])

    def test_scan_records_text_even_when_desc_differs(self):
        d = make_driver()
        rows = [node(text="New albums", desc="container",
                     package=PKG, bounds=(0, 400, 1080, 520)),
                node(text="x", desc="Sleep timer", package=PKG,
                     bounds=(0, 600, 1080, 720))]
        d.ensure_in_app = lambda context="", timeout=25: (rows, True)
        d.swipe_up = lambda settle=0.25: True
        seen, depths, complete, _ = qa.Driver._scan_page(
            d, [], ["New albums", "Sleep timer"])
        self.assertEqual(seen, {"New albums", "Sleep timer"})
        self.assertTrue(complete)

    def test_scan_same_labels_moved_is_not_bottom(self):
        d = make_driver()
        pages = [
            [node(text="Top Charts", desc="Top Charts", package=PKG,
                  clickable=True, bounds=(0, 1800, 1080, 1920))],
            [node(text="Top Charts", desc="Top Charts", package=PKG,
                  clickable=True, bounds=(0, 900, 1080, 1020)),
             node(text="Premium", desc="Premium", package=PKG,
                  clickable=True, bounds=(0, 1100, 1080, 1220))],
        ]
        state = {"i": 0}
        def ensure(context="", timeout=25):
            return pages[min(state["i"], 1)], True
        d.ensure_in_app = ensure
        def swipe(settle=0.25):
            state["i"] += 1
            return True
        d.swipe_up = swipe
        seen, depths, complete, _ = qa.Driver._scan_page(
            d, ["Top Charts", "Premium"], ["Premium"])
        self.assertIn("Premium", depths)
        self.assertTrue(complete)


    def test_scan_one_unmoved_dump_is_not_bottom(self):
        # Run17: scan declared complete with whole sections unseen.
        # A swipe eaten by mini/toggle leaves one identical dump;
        # the scan must swipe again, not call it bottom.
        d = make_driver()
        top = [node(text="Top Charts", desc="Top Charts", package=PKG,
                    clickable=True, bounds=(0, 900, 1080, 1020))]
        bottom = [node(text="Premium", desc="Premium", package=PKG,
                       clickable=True, bounds=(0, 900, 1080, 1020))]
        pages = [top, top, bottom, bottom, bottom]
        state = {"i": 0}
        d.ensure_in_app = lambda context="", timeout=25: (
            pages[min(state["i"], len(pages) - 1)], True)
        def swipe(settle=0.25):
            state["i"] += 1
            return True
        d.swipe_up = swipe
        seen, depths, complete, _ = qa.Driver._scan_page(
            d, ["Premium"], ["Premium"])
        self.assertIn("Premium", depths)
        self.assertTrue(complete)

    def test_tap_label_scrolls_to_marker_below_fold(self):
        # Top Charts opens with 'Top artists' under the song list.
        d = make_driver()
        row = app_node("Top Charts", (0, 900, 1080, 1050))
        opened = [app_node("Top Charts", (0, 200, 1080, 320))]
        with_marker = opened + [node(text="Top artists", package=PKG,
                                     bounds=(0, 900, 1080, 1000))]
        state = {"scrolled": False}
        d.find_visible_scrolling = lambda label, **kw: ([row], row)
        d.tap_node = lambda n, settle=0.3, allow_foreign=False: True
        def swipe(settle=0.25):
            state["scrolled"] = True
            return True
        d.swipe_up = swipe
        def wait_for(pred, timeout=30, interval=0.1, label=""):
            nodes = with_marker if state["scrolled"] else opened
            return nodes, pred(nodes)
        d.wait_for = wait_for
        d.capture = lambda label, nodes=None: (nodes or [], "", "")
        d.back = lambda settle=0.4, verify=True: True
        ok = qa.Driver._tap_label(d, "Top Charts", "Top artists",
                                  "additions: top charts")
        self.assertTrue(ok)
        self.assertTrue(state["scrolled"])


    def test_create_account_retries_signin_then_fresh_account(self):
        # Run18: signup 200, signin 401 (lost account write). The
        # driver must retry signin, then a fresh account, not fail.
        import tempfile, os
        calls = []
        def fake_post(url, payload, timeout=30):
            calls.append(url.rsplit("/", 1)[-1])
            if url.endswith("/signup"):
                return 200, "{}"
            # First account never verifies; second verifies at once.
            signups = calls.count("signup")
            return (200, "{}") if signups >= 2 else (401, '{"error":"wrong"}')
        orig_post, orig_sleep = qa._post_json, qa.time.sleep
        qa._post_json = fake_post
        qa.time.sleep = lambda *_: None
        try:
            with tempfile.TemporaryDirectory() as td:
                env = os.path.join(td, "env")
                rc = qa.create_account("https://example.invalid", "18", env)
                self.assertEqual(rc, 0)
                self.assertIn("QA_EMAIL=", open(env).read())
        finally:
            qa._post_json, qa.time.sleep = orig_post, orig_sleep
        self.assertEqual(calls.count("signup"), 2)


    def test_sample_candidates_only_on_screen_centre(self):
        above = node(desc="Sample video: A by X", package=PKG,
                     clickable=True, bounds=(0, -1500, 1080, 200))
        current = node(desc="Sample video: B by Y", package=PKG,
                       clickable=True, bounds=(0, 300, 1080, 2000))
        below = node(desc="Sample video: C by Z", package=PKG,
                     clickable=True, bounds=(0, 2100, 1080, 3800))
        out = qa.sample_candidates([above, below, current], 2400,
                                   package=PKG)
        self.assertEqual([n.desc for n in out],
                         ["Sample video: B by Y"])



class TestRun21Failures(unittest.TestCase):
    def test_bottom_sheet_button_needs_full_height_fraction(self):
        # Run21 create-playlist sheet: Create button centre sits
        # below 85% of a 2400px screen; default visible_match
        # filtered it out, max_y_frac=0.98 finds the real button.
        create = node(text="Create playlist", desc="Create playlist",
                      package=PKG, clickable=True,
                      bounds=(52, 2200, 1028, 2331))
        self.assertIsNone(qa.visible_match(
            [create], "Create playlist", 1080, 2400, exact=True,
            clickable_only=True, package=PKG))
        self.assertIs(qa.visible_match(
            [create], "Create playlist", 1080, 2400, exact=True,
            clickable_only=True, max_y_frac=0.98, package=PKG), create)

    def test_post_json_timeout_is_retryable_not_crash(self):
        orig = qa.urllib.request.urlopen
        qa.urllib.request.urlopen = lambda req, timeout=30: \
            (_ for _ in ()).throw(TimeoutError("timed out"))
        try:
            status, body = qa._post_json("https://example.invalid/x", {})
        finally:
            qa.urllib.request.urlopen = orig
        self.assertEqual(status, 0)
        self.assertIn("TimeoutError", body)

    def test_verify_playing_resumes_paused_ready_player(self):
        d = make_driver()
        frame = [node(desc="Player: Clip by Singer", package=PKG,
                      bounds=(0, 0, 1080, 2400)),
                 app_node("Play", (470, 1900, 610, 2040))]
        frames = iter([
            {"title": "Clip", "state": 2, "position_ms": 23000},
            {"title": "Clip", "state": 2, "position_ms": 23000},
            {"title": "Clip", "state": 2, "position_ms": 23000},
            {"title": "Clip", "state": 2, "position_ms": 23000},
            {"title": "Clip", "state": 2, "position_ms": 23000},
            {"title": "Clip", "state": 2, "position_ms": 23000},
            {"title": "Clip", "state": 2, "position_ms": 23000},
            {"title": "Clip", "state": 3, "position_ms": 23000},
            {"title": "Clip", "state": 3, "position_ms": 25000}])
        d.media_state = lambda: next(frames)
        d.dump = lambda label=None: (frame, "")
        taps = []
        d.tap_node = lambda n, settle=0.3, allow_foreign=False: \
            taps.append(n.label) or True
        ok, detail, _ = qa.Driver.verify_playing(
            d, "sample", timeout=30, poll=0, seed_nodes=frame)
        self.assertTrue(ok, detail)
        self.assertEqual(taps, ["Play"])
        self.assertIn("23s -> 25s", detail)


class TestRun23Failures(unittest.TestCase):
    def test_samples_retaps_card_past_old_mini(self):
        # Run23: first card tap missed, old song's mini + Pause button
        # were up, and the guard broke instead of retapping the card.
        d = make_driver()
        card = node(desc="Sample video: Ari Gold by Singer", package=PKG,
                    clickable=True, bounds=(0, 300, 1080, 2000))
        old_mini = [card,
                    node(desc="Now playing: Old Song by Singer",
                         package=PKG, bounds=(0, 2050, 800, 2200)),
                    app_node("Pause", (850, 2050, 1000, 2200))]
        opened = [node(desc="Player: Ari Gold by Singer", package=PKG,
                       bounds=(0, 0, 1080, 2400)),
                  app_node("Close player", (40, 80, 160, 200)),
                  app_node("Pause", (470, 1900, 610, 2040))]
        waits = iter([([card], [card]), (old_mini, None),
                      (opened, True)])
        d.tap_bottom_bar = lambda label, evidence=True, force=False: True
        d.wait_for = lambda pred, timeout=30, interval=0.1, label="": \
            next(waits)
        d.dump = lambda label=None: (old_mini, "")
        taps = []
        d.tap = lambda x, y, settle=0.3: taps.append((x, y)) or True
        d.tap_node = lambda n, settle=0.3, allow_foreign=False: True
        d.verify_playing = lambda label, timeout=30, seed_nodes=None, **kw: \
            (True, "position advanced 0s -> 2s", opened)
        qa.Driver.exercise_samples(d)
        self.assertEqual(len(taps), 2)
        self.assertEqual(d.records[0][0], "samples item")
        self.assertEqual(d.records[0][1], "pass")

    def test_settings_retries_when_page_did_not_open(self):
        # Run23: settings scan ran on a page with none of the rows.
        # The step must confirm Settings opened and retry the entry.
        d = make_driver()
        wrong = [app_node("Home", (0, 2200, 270, 2400))]
        settings_page = [app_node("Check for updates", (0, 400, 1080, 550)),
                         app_node("Send feedback", (0, 900, 1080, 1050)),
                         node(desc="Write your feedback", package=PKG,
                              bounds=(0, 600, 1080, 800)),
                         app_node("Exit car mode", (0, 1500, 1080, 1650))]
        entries = []
        d._home_entry = lambda label: (entries.append(label) or
                                       (wrong, app_node(
                                           "Settings",
                                           (950, 80, 1080, 210))))
        d.tap_node = lambda n, settle=0.3, allow_foreign=False: True
        d.close_player_overlay = lambda: None
        waits = iter([(wrong, None), (settings_page, True),
                      (settings_page, True), (settings_page, True)])
        d.wait_for = lambda pred, timeout=30, interval=0.1, label="": \
            next(waits, (settings_page, True))
        page_labels = ["Equalizer", "Smart downloads", "Family profiles",
                       "Premium", "Your year in music", "Top Charts",
                       "Mood mixes", "Wedding planner"]
        depths = {label: i for i, label in enumerate(page_labels)}
        depths["Open car mode"] = 8
        depths["Send feedback"] = 9
        d._scan_page = lambda collect, wanted, max_depth=40: \
            (set(wanted), depths, True, settings_page)
        d._tap_label = lambda label, marker, name, **kw: \
            d.records.append((name, "pass", "tapped")) or True
        d.find_visible_scrolling = lambda label, **kw: \
            (settings_page, app_node(label, (0, 900, 1080, 1050)))
        d.ensure_in_app = lambda context="", timeout=45: \
            (settings_page, True)
        d.hide_keyboard = lambda: None
        d.back = lambda settle=0.4, verify=True: True
        qa.Driver.exercise_settings_additions(d)
        self.assertEqual(entries, ["Settings", "Settings"])
        rows = [r for r in d.records
                if r[0] == "additions: settings rows"]
        self.assertEqual(rows[0][1], "pass")


class TestRun52967103868(unittest.TestCase):
    """Song frozen at 0:00 (state playing, buffered 72s), Samples
    advancing 21->32 with pause_ui=False, Daily Mix not in Explore."""

    def _frame(self, pos, control):
        return [node(desc="Player: Clip by Singer", package=PKG,
                     bounds=(0, 0, 1080, 2400)),
                app_node(control, (470, 1900, 610, 2040)),
                node(text=f"0:{pos:02d}", desc="Playback position",
                     package=PKG, bounds=(0, 1700, 200, 1800))]

    def test_playback_proof_rules(self):
        # 2s+ advance proves playing even without a Pause node;
        # 1s needs Pause; frozen never proves, Pause or not.
        self.assertIn("21s -> 32s", qa.playback_proof(21, 32, False))
        self.assertIsNone(qa.playback_proof(21, 22, False))
        self.assertIn("21s -> 22s", qa.playback_proof(21, 22, True))
        self.assertIsNone(qa.playback_proof(0, 0, True))
        self.assertIsNone(qa.playback_proof(None, 5, True))

    def test_samples_advancing_without_pause_verifies_no_play_tap(self):
        d = make_driver()
        frames = iter([
            {"title": "Clip", "state": 3, "position_ms": 24000},
            {"title": "Clip", "state": 3, "position_ms": 32000}])
        d.media_state = lambda: next(frames)
        d.dump = lambda label=None: self.fail("no dump during playback")
        d.tap_node = lambda n, settle=0.3, allow_foreign=False: \
            self.fail("must not tap Play while position advances")
        ok, detail, _ = qa.Driver.verify_playing(
            d, "sample", timeout=30, poll=0,
            seed_nodes=self._frame(21, "Play"))
        self.assertTrue(ok, detail)
        self.assertIn("24s -> 32s", detail)

    def test_song_frozen_at_zero_with_pause_still_fails(self):
        d = make_driver()
        d.media_state = lambda: {"title": "Clip", "state": 3,
                                 "position_ms": 0}
        d.audio_active = lambda: False
        ok, detail, _ = qa.Driver.verify_playing(
            d, "song", timeout=1, poll=0,
            seed_nodes=self._frame(0, "Pause"))
        self.assertFalse(ok)
        self.assertIn("position 0->0", detail)

    def test_daily_mix_waits_for_card_and_scrolls_back_up(self):
        d = make_driver()
        card = app_node("Daily Mix", (40, 900, 500, 1250))
        d._home_entry = lambda label: ([], None)  # no bell: recorded
        d.tap_bottom_bar = lambda label, evidence=True, force=False: True
        waits = iter([([card], card), ([card], True)])
        d.wait_for = lambda pred, timeout=30, interval=0.1, label="": \
            next(waits)
        finds = iter([([card], None), ([card], card)])
        d.find_visible_scrolling = lambda label, max_swipes=4, **kw: \
            next(finds)
        downs = []
        d.swipe_down_many = lambda count, settle=0.25: \
            downs.append(count) or True
        d.tap = lambda x, y, settle=0.3: True
        d.verify_playing = lambda label, timeout=30, seed_nodes=None, **kw: \
            (True, "position advanced 0s -> 3s", [card])
        d.close_player_overlay = lambda: None
        qa.Driver.exercise_additions_home_explore(d)
        self.assertEqual(downs, [8])
        daily = [r for r in d.records
                 if r[0] == "additions: daily mix"]
        self.assertEqual(daily[0][1], "pass")



class TestRun53019185087(unittest.TestCase):
    """Instant start 34.2s, pause with no Play, daily mix stuck on a
    preview track, Home/final not selected with Explore stuck."""

    def test_bottom_bar_tap_points_are_distinct(self):
        # Item (clickable) + pill + label leaves, as the app exposes
        # them: retaps must not all land on the same point.
        nodes = [
            app_node("Home", (0, 2200, 270, 2400)),
            node(desc="Home", package=PKG, clickable=False,
                 bounds=(60, 2210, 210, 2290)),
            node(text="Home", desc="Home", package=PKG,
                 clickable=False, bounds=(95, 2300, 175, 2340)),
            app_node("Explore", (540, 2200, 810, 2400), selected=True),
        ]
        points = qa.bottom_bar_tap_points(nodes, "Home", 2400,
                                          package=PKG)
        self.assertEqual(points[0], (135, 2350))   # label end
        self.assertEqual(points[1], (135, 2300))   # item centre
        self.assertIn((135, 2320), points)         # label leaf
        self.assertEqual(len(points), len(set(points)))
        self.assertEqual(
            qa.bottom_bar_tap_points(nodes, "Library", 2400,
                                     package=PKG), [])

    def test_keyboard_in_hierarchy(self):
        ime = [node(desc="q", package="com.google.android.inputmethod.latin",
                    bounds=(0, 1600, 108, 1800))]
        self.assertTrue(qa.keyboard_in_hierarchy(ime))
        self.assertFalse(qa.keyboard_in_hierarchy(inside_nodes()))
        self.assertFalse(qa.keyboard_in_hierarchy([]))

    def test_bottom_bar_hides_keyboard_before_tapping(self):
        d = make_driver()
        d.close_player_overlay = lambda: None
        explore = [app_node("Home"),
                   app_node("Explore", (540, 2200, 810, 2400),
                            selected=True),
                   app_node("Library", (810, 2200, 1080, 2400))]
        with_kb = explore + [node(
            desc="q", package="com.google.android.inputmethod.latin",
            bounds=(0, 1600, 108, 1800))]
        ensures = iter([(with_kb, True), (explore, True)])
        d.ensure_in_app = lambda context="", timeout=45: next(ensures)
        backs = []
        d.back = lambda settle=0.4, verify=True: backs.append(1) or True
        tapped = []
        d.tap = lambda x, y, settle=0.35, allow_foreign=False: \
            tapped.append((x, y)) or True
        d.dump = lambda label=None: (inside_nodes(), "")
        self.assertTrue(qa.Driver.tap_bottom_bar(
            d, "Home", evidence=False, force=True))
        self.assertEqual(backs, [1])
        self.assertEqual(tapped, [(135, 2350)])

    def test_daily_mix_next_track_proves_queue(self):
        d = make_driver()
        card = app_node("Daily Mix", (40, 900, 500, 1250))
        player = [node(desc="Player: Kol Dodi Preview by Singer",
                       package=PKG, bounds=(0, 0, 1080, 2400)),
                  app_node("Next song", (760, 1900, 900, 2040)),
                  app_node("Pause", (470, 1900, 610, 2040))]
        d._home_entry = lambda label: ([], None)
        d.tap_bottom_bar = lambda label, evidence=True, force=False: True
        waits = iter([([card], card), (player, True)])
        d.wait_for = lambda pred, timeout=30, interval=0.1, label="": \
            next(waits)
        d.find_visible_scrolling = lambda label, max_swipes=4, **kw: \
            ([card], card)
        d.tap = lambda x, y, settle=0.4: True
        tapped = []
        d.tap_node = lambda n, settle=0.4, allow_foreign=False: \
            tapped.append(n.label) or True
        verifies = iter([
            (False, "playback not verified in 15s", player),
            (True, "position advanced 0s -> 3s", player)])
        d.verify_playing = lambda label, timeout=30, seed_nodes=None, **kw: \
            next(verifies)
        d.close_player_overlay = lambda: None
        qa.Driver.exercise_additions_home_explore(d)
        daily = [r for r in d.records
                 if r[0] == "additions: daily mix"]
        self.assertEqual(daily[0][1], "pass")
        self.assertIn("Kol Dodi Preview", daily[0][2])
        self.assertIn("after Next", daily[0][2])
        self.assertEqual(tapped, [])  # Next via media key

    def test_final_state_back_recovery_to_home(self):
        d = make_driver()
        explore = [app_node("Home"),
                   app_node("Explore", (540, 2200, 810, 2400),
                            selected=True),
                   app_node("Library", (810, 2200, 1080, 2400))]
        state = {"home": False}
        d.ensure_in_app = lambda context="", timeout=45: \
            ((inside_nodes() if state["home"] else explore), True)
        d.tap_bottom_bar = lambda label, evidence=True, force=False: \
            False  # bar tap failure already recorded there
        backs = []

        def back(settle=0.4, verify=True):
            backs.append(1)
            state["home"] = True
            return True

        d.back = back
        d._capture_nodes = inside_nodes()
        d.foreground_package = lambda: PKG
        self.assertTrue(qa.Driver.final_state(d))
        self.assertEqual(backs, [1])
        self.assertEqual(d.records[-1][0], "final state")
        self.assertEqual(d.records[-1][1], "pass")

class TestVisiblePlayerControls(unittest.TestCase):
    def test_visible_control_rejects_below_fold_pause(self):
        # Player ScrollView: Pause exists in hierarchy but its
        # centre is past the screen bottom -- tapping it is blind.
        nodes = [app_node("Pause", (470, 2350, 610, 2490)),
                 app_node("Player: A by B", (0, 0, 1080, 2400))]
        self.assertIsNone(qa.visible_control(
            nodes, "Pause", 1080, 2400, package=PKG))
        nodes[0] = app_node("Pause", (470, 1900, 610, 2040))
        self.assertIsNotNone(qa.visible_control(
            nodes, "Pause", 1080, 2400, package=PKG))

    def test_find_player_control_scrolls_player_once(self):
        d = make_driver()
        below = [app_node("Player: A by B", (0, 0, 1080, 2400)),
                 app_node("Pause", (470, 2350, 610, 2490))]
        above = [app_node("Player: A by B", (0, 0, 1080, 2400)),
                 app_node("Pause", (470, 1900, 610, 2040))]
        swipes = []
        d.swipe_up = lambda settle=0.25: swipes.append(1) or True
        d.dump = lambda label=None: (above, "")
        nodes, node_ = qa.Driver.find_player_control(d, "Pause", below)
        self.assertEqual(swipes, [1])
        self.assertIsNotNone(node_)
        self.assertEqual(node_.bounds, (470, 1900, 610, 2040))

    def test_visible_control_prefers_player_over_mini_pause(self):
        # Run37: dump exposed BOTH the player's Pause (large, centre)
        # and the occluded mini Pause (bottom strip). Tapping the
        # mini coordinates never paused.
        nodes = [app_node("Player: A by B", (0, 0, 1080, 2400)),
                 app_node("Pause", (818, 2021, 944, 2147)),
                 app_node("Pause", (445, 1830, 634, 2019))]
        got = qa.visible_control(nodes, "Pause", 1080, 2400,
                                 package=PKG)
        self.assertIsNotNone(got)
        self.assertEqual(got.bounds, (445, 1830, 634, 2019))

    def test_card_tap_point_clamps_above_mini(self):
        # Daily Mix card half under the mini player: centre y is
        # under the mini, tap must land in the visible part.
        card = app_node("Daily Mix", (40, 1900, 500, 2300))
        nodes = [card,
                 app_node("Home", (0, 2200, 270, 2400),
                          selected=True),
                 node(text="", desc="Now playing: X by Y (playing)",
                      package=PKG, clickable=True,
                      bounds=(0, 2030, 1080, 2200))]
        point = qa.card_tap_point(card, nodes, 1080, 2400,
                                  package=PKG)
        self.assertIsNotNone(point)
        self.assertLess(point[1], 2030)
        self.assertGreaterEqual(point[1], 1924)

    def test_card_tap_point_none_when_barely_visible(self):
        card = app_node("Daily Mix", (40, 2180, 500, 2580))
        nodes = [card, app_node("Home", (0, 2200, 270, 2400),
                                selected=True)]
        self.assertIsNone(qa.card_tap_point(
            card, nodes, 1080, 2400, package=PKG))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestEmptyDumpRecovery(unittest.TestCase):
    def test_verify_playing_empty_dump_is_transient(self):
        # Media session answers after empty polls; no dump needed.
        d = make_driver()
        frames = iter([None, None,
                       {"title": "Song", "state": 3, "position_ms": 0},
                       {"title": "Song", "state": 3,
                        "position_ms": 2000}])
        d.media_state = lambda: next(frames)
        d.dump = lambda label=None: self.fail("no dump during playback")
        ok, detail, _ = qa.Driver.verify_playing(d, "song", timeout=30,
                                                 poll=0)
        self.assertTrue(ok, detail)

    def test_verify_playing_confirmed_foreign_still_fails(self):
        # No media session and no Pause/audio proof: still fails.
        d = make_driver()
        d.media_state = lambda: None
        d.dump = lambda label=None: ([], "")
        d.audio_active = lambda: False
        ok, detail, _ = qa.Driver.verify_playing(d, "song", timeout=3,
                                                 poll=0)
        self.assertFalse(ok)
        self.assertIn("not verified", detail)

