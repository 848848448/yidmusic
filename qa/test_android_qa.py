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
        chips = [c.label for c in qa.chip_candidates(self.nodes, 2400)]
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
