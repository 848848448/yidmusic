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


if __name__ == "__main__":
    unittest.main(verbosity=2)
