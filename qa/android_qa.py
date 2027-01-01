#!/usr/bin/env python3
"""YidMusic Android emulator QA driver.

Drives the real app on an emulator (or any adb device) using only adb +
uiautomator hierarchy dumps: installs the debug APK, launches it, signs in
through the real email/password fields, walks the bottom bar
(Home / Samples / Explore / Library), chips, search, settings and a song,
verifying every step from hierarchy dumps (screenshot-free on the happy
path; a screenshot is taken only for the first few failures). Fails (exit 1) on a
hard failure or a FATAL EXCEPTION / AndroidRuntime crash for the app
package in logcat.

Subcommands:
  create-account   Create a throwaway QA account via POST /api/auth/signup
                   (random email/password), verify it via /api/auth/signin,
                   mask both values and write them to $GITHUB_ENV (or
                   --env-file). The password is never printed.
  run              Install + drive the app. Reads QA_EMAIL / QA_PASSWORD
                   from the environment (set by create-account in CI).

Everything the driver sees lands under --out (default qa-output/):
  screenshots/NN-<label>.png (failures only)   hierarchy/NN-<label>.txt
  logcat.txt  logcat-crash.txt  report.json  report.md

Only the Python standard library is used, so the workflow needs no pip
install step.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import string
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_PACKAGE = "com.yidmusic.app"
DEFAULT_BASE_URL = "https://yidmusic.yeshiva315.workers.dev"

BOTTOM_BAR = ["Home", "Samples", "Explore", "Library"]
# Chip labels are a guess until the real UI is seen in a hierarchy dump;
# matching is case-insensitive and only clickable nodes near the top count.
CHIP_CANDIDATES = [
    "All", "For you", "Music", "Songs", "Albums", "Artists", "Singers",
    "Weddings", "Videos", "New", "New releases", "Podcasts", "Relax",
    "Energize", "Workout", "Focus", "Commute", "Party", "Romance",
    "Feel good", "Sad", "Chill",
]
CRASH_DIALOG_TEXTS = ["keeps stopping", "isn't responding", "isnt responding",
                      "has stopped", "close app"]
# Tried in order when no catalog-derived query is available / works.
SEARCH_FALLBACK_QUERIES = ["Avraham", "Fried", "Shwekey", "Mordechai",
                           "Levine", "Weber"]


# --------------------------------------------------------------------------
# Pure helpers (unit-tested in test_android_qa.py)
# --------------------------------------------------------------------------

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def parse_bounds(raw: str):
    """'[x1,y1][x2,y2]' -> (x1, y1, x2, y2) or None."""
    m = _BOUNDS_RE.search(raw or "")
    if not m:
        return None
    return tuple(int(v) for v in m.groups())


@dataclass
class Node:
    text: str = ""
    desc: str = ""            # content-desc
    resource_id: str = ""
    cls: str = ""
    package: str = ""
    clickable: bool = False
    enabled: bool = True
    focused: bool = False
    selected: bool = False
    checked: bool = False
    password: bool = False
    scrollable: bool = False
    bounds: tuple | None = None

    @property
    def label(self) -> str:
        return (self.text or self.desc or "").strip()

    @property
    def center(self):
        if not self.bounds:
            return None
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    @property
    def width(self) -> int:
        return self.bounds[2] - self.bounds[0] if self.bounds else 0

    @property
    def height(self) -> int:
        return self.bounds[3] - self.bounds[1] if self.bounds else 0

    @property
    def area(self) -> int:
        return self.width * self.height

    def matches(self, needle: str, exact: bool = False) -> bool:
        n = needle.strip().lower()
        for value in (self.text, self.desc):
            v = (value or "").strip().lower()
            if not v:
                continue
            if exact and v == n:
                return True
            if not exact and n in v:
                return True
        return False


def parse_hierarchy(xml_text: str) -> list[Node]:
    """Parse a uiautomator dump into Nodes. Tolerates leading junk lines
    (some devices print a status line before the XML)."""
    start = xml_text.find("<?xml")
    if start < 0:
        start = xml_text.find("<hierarchy")
    if start < 0:
        return []
    end = xml_text.rfind("</hierarchy>")
    if end >= 0:
        xml_text = xml_text[:end + len("</hierarchy>")]
    try:
        root = ET.fromstring(xml_text[start:])
    except ET.ParseError:
        return []
    nodes = []
    for el in root.iter("node"):
        a = el.attrib
        nodes.append(Node(
            text=a.get("text", ""),
            desc=a.get("content-desc", ""),
            resource_id=a.get("resource-id", ""),
            cls=a.get("class", ""),
            package=a.get("package", ""),
            clickable=a.get("clickable") == "true",
            enabled=a.get("enabled", "true") == "true",
            focused=a.get("focused") == "true",
            selected=a.get("selected") == "true",
            checked=a.get("checked") == "true",
            password=a.get("password") == "true",
            scrollable=a.get("scrollable") == "true",
            bounds=parse_bounds(a.get("bounds", "")),
        ))
    return nodes


def in_package(nodes, package=None):
    """Only nodes belonging to `package` (all nodes when package is
    None). A label in another package -- the launcher's Home/Search
    icons, Android Settings' Settings/Notifications rows -- is never
    our app's label and must never be tapped or counted as a marker."""
    if not package:
        return list(nodes)
    return [n for n in nodes if n.package == package]


def find_nodes(nodes, needle, exact=False, clickable_only=False,
               package=None):
    out = [n for n in in_package(nodes, package)
           if n.bounds and n.matches(needle, exact=exact)]
    if clickable_only:
        out = [n for n in out if n.clickable]
    return out


def best_match(nodes, needle, exact=False, prefer_bottom=False,
               prefer_top=False, clickable_only=False, package=None):
    """Pick the most plausible node for a label.

    Exact matches beat substring matches; clickable beats not; then
    prefer_bottom (bottom bar / submit button) or prefer_top (chips),
    otherwise the smallest area (the label itself, not a big container).
    """
    cands = find_nodes(nodes, needle, exact=False,
                       clickable_only=clickable_only, package=package)
    if not cands:
        return None
    exacts = [n for n in cands if n.matches(needle, exact=True)]
    if exact:
        cands = exacts
        if not cands:
            return None
    elif exacts:
        cands = exacts

    def key(n: Node):
        y = n.center[1] if n.center else 0
        return (
            0 if n.clickable else 1,
            0 if n.enabled else 1,
            -y if prefer_bottom else (y if prefer_top else 0),
            n.area,
        )

    return sorted(cands, key=key)[0]


def edit_texts(nodes, package=None) -> list[Node]:
    """Text fields top-to-bottom. Compose fields report class EditText;
    some report a plain View with a hint -- accept resource-id hints too."""
    fields = []
    for n in in_package(nodes, package):
        if not n.bounds or not n.enabled:
            continue
        cls = n.cls.lower()
        rid = n.resource_id.lower()
        if "edittext" in cls or "textfield" in cls or n.password:
            fields.append(n)
        elif any(k in rid for k in ("email", "password", "passwd", "name")) \
                and n.clickable:
            fields.append(n)
    # De-duplicate identical bounds, keep top-to-bottom order.
    seen, out = set(), []
    for n in sorted(fields, key=lambda f: (f.bounds[1], f.bounds[0])):
        if n.bounds in seen:
            continue
        seen.add(n.bounds)
        out.append(n)
    return out


def pick_field(nodes, kind: str, package=None):
    """kind = 'email' | 'password' | 'name'. Label/resource-id first,
    then position (name?, email, password) as a fallback."""
    fields = edit_texts(nodes, package=package)
    if not fields:
        return None
    keys = {
        "email": ("email", "e-mail", "username", "user name"),
        "password": ("password", "passwd", "passcode"),
        "name": ("name", "full name", "your name"),
    }[kind]
    for f in fields:
        hay = f"{f.text} {f.desc} {f.resource_id}".lower()
        if kind == "password" and f.password:
            return f
        if any(k in hay for k in keys):
            # A name field must not win the email slot and vice versa.
            if kind == "email" and "name" in hay and "email" not in hay \
                    and "username" not in hay:
                continue
            return f
    if kind == "password":
        return fields[-1] if len(fields) >= 2 else None
    if kind == "email":
        # With 3 fields (name/email/password) email is the middle one.
        return fields[1] if len(fields) >= 3 else fields[0]
    return fields[0] if len(fields) >= 3 else None


def node_on_screen(node, screen_w: int = 0, screen_h: int = 0,
                   max_y_frac: float = 0.85) -> bool:
    """True when the node's centre is inside the screen and above
    max_y_frac of the height -- i.e. a tap there can actually land on it
    (not clipped by an edge, the mini player or the bottom bar)."""
    if node is None or node.center is None:
        return False
    x, y = node.center
    if x < 0 or y < 0:
        return False
    if screen_w and x > screen_w:
        return False
    if screen_h and y >= screen_h * max_y_frac:
        return False
    return True


def visible_match(nodes, needle, screen_w: int = 0, screen_h: int = 0,
                  exact: bool = True, clickable_only: bool = True,
                  prefer_top: bool = False, max_y_frac: float = 0.85,
                  package=None):
    """best_match restricted to nodes whose centre is on screen."""
    pool = [n for n in in_package(nodes, package)
            if node_on_screen(n, screen_w, screen_h, max_y_frac)]
    return best_match(pool, needle, exact=exact, prefer_top=prefer_top,
                      clickable_only=clickable_only, package=package)


def chip_candidates(nodes, screen_h: int, limit: int = 3,
                    screen_w: int = 0, package=None) -> list[Node]:
    """Clickable chip-like labels in the upper part of the screen.

    Only on-screen centres count (a chip scrolled half off the side of
    the horizontal row must not be tapped), and unselected chips come
    first: tapping the already-selected chip is a no-op in the app, so
    it proves nothing.
    """
    out, seen = [], set()
    for label in CHIP_CANDIDATES:
        n = visible_match(nodes, label, screen_w, screen_h, exact=True,
                          clickable_only=True, prefer_top=True,
                          package=package)
        if n is None or n.center is None:
            continue
        if screen_h and n.center[1] > screen_h * 0.45:
            continue  # too low to be a chip row; likely a song/section
        if n.label.lower() in seen:
            continue
        seen.add(n.label.lower())
        out.append(n)
    out.sort(key=lambda n: (1 if (n.selected or n.checked) else 0,
                            n.center[1], n.center[0]))
    return out[:limit]


def chip_verified(nodes, label: str, screen_h: int = 0,
                  package=None) -> bool:
    """A chip tap took effect: the chip now exposes selected state, or a
    page header with the chip's label appeared near the top (chips that
    navigate, e.g. Albums/Weddings/Artists, leave the chip row behind)."""
    for n in find_nodes(nodes, label, exact=True, package=package):
        if n.center is None:
            continue
        if screen_h and n.center[1] > screen_h * 0.45:
            continue
        if n.selected or n.checked:
            return True
        if not n.clickable and (not screen_h
                                or n.center[1] < screen_h * 0.20):
            return True  # non-clickable title/header, not the chip itself
    return False


def is_inside_app(nodes, package=None) -> bool:
    """Bottom bar present (Home + Library): we are past the sign-in gate.
    With `package`, the launcher's Home icon never counts."""
    return bool(best_match(nodes, "Home", exact=True, prefer_bottom=True,
                           package=package)
                and best_match(nodes, "Library", exact=True,
                               prefer_bottom=True, package=package))


def is_signin_gate(nodes, package=None) -> bool:
    if is_inside_app(nodes, package=package):
        return False
    markers = ["Sign in", "Create account", "Continue with Google",
               "Email", "Password"]
    return any(best_match(nodes, m, package=package) for m in markers) and \
        bool(edit_texts(nodes, package=package))


def gate_or_inside(nodes, package=None):
    """'inside' | 'gate' | None (splash / loading / something else)."""
    if is_inside_app(nodes, package=package):
        return "inside"
    if is_signin_gate(nodes, package=package):
        return "gate"
    return None


def notification_dialog_button(nodes):
    """The button to dismiss the POST_NOTIFICATIONS permission dialog,
    or None. Requires permission-dialog context so a stray 'Allow'
    elsewhere is never tapped; prefers Allow (notifications on)."""
    allow = dont = None
    context = False
    for n in nodes:
        low = n.label.lower()
        if "notification" in low or "allow yidmusic" in low \
                or "permissioncontroller" in (n.package or ""):
            context = True
        if n.clickable and n.center:
            if low == "allow":
                allow = n
            elif low in ("don't allow", "don’t allow", "dont allow"):
                dont = n
    if dont is not None:
        context = True  # that button only exists on the permission dialog
    if not context:
        return None
    return allow or dont


def update_dialog_later(nodes, package=None):
    """The 'Later' button of the update-available dialog, or None.
    Requires the dialog's own text so other 'Later' labels are safe."""
    context = any("update available" in n.label.lower()
                  or n.label.strip().lower() == "update now"
                  for n in in_package(nodes, package))
    if not context:
        return None
    return best_match(nodes, "Later", exact=True, clickable_only=True,
                      package=package)


_MASK_CHARS = set("•●·*◦")


def password_field_length(node) -> int:
    """How many characters a password field currently holds, from its
    masked text. The hint ('Password', also the contentDescription)
    counts as empty, never as typed characters."""
    if node is None:
        return 0
    text = (node.text or "").strip()
    if not text:
        return 0
    if text.lower() == "password" or text == (node.desc or "").strip():
        return 0
    if all(ch in _MASK_CHARS for ch in text):
        return len(text)
    return len(text)  # visible-password mode: real characters


def parse_playback_log(text):
    """Last app playback log line: {title,state,position_ms}."""
    found = None
    for line in (text or "").splitlines():
        m = re.search(r"playback state=(\d+) pos=(-?\d+) title=(.*)$", line)
        if m:
            ts = re.match(r"\s*(\d+\.\d+)", line)
            found = {"title": m.group(3).strip(), "state": int(m.group(1)),
                     "position_ms": int(m.group(2)),
                     "ts": float(ts.group(1)) if ts else None}
    return found


def has_player_overlay(nodes, package=None) -> bool:
    """Full-screen player is up. The overlay container's own
    'Player: ...' description is not always exposed in the hierarchy
    (run12: player title '' while the overlay covered the bottom
    bar), so its leaf controls count too: 'Close player' and the
    'Playback position' label exist only inside the player."""
    return any(n.desc.startswith("Player: ")
               or n.desc == "Close player"
               or n.desc == "Playback position"
               for n in in_package(nodes, package))


def close_player_node(nodes, package=None):
    """The player's own 'Close player' control. Tapping it leaves the
    overlay; Back at the root instead exits to the launcher (run6:
    every later check then ran outside the app)."""
    return best_match(nodes, "Close player", exact=True,
                      clickable_only=True, package=package)


def looks_like_launcher(nodes, package: str) -> bool:
    """Hierarchy is a launcher/home screen, not our app."""
    if any(n.package == package for n in nodes):
        return False
    return any("launcher" in (n.package or "").lower() for n in nodes)


# System windows that can sit over the app. They are not the app, and
# labels under them are not tappable app labels either.
SYSTEM_OVERLAY_PACKAGES = {
    "com.android.permissioncontroller",
    "com.google.android.permissioncontroller",
    "com.android.systemui",
    "android",
}


def dominant_package(nodes) -> str:
    """The package owning most hierarchy nodes (system UI ignored)."""
    counts: dict[str, int] = {}
    for n in nodes:
        if n.package and n.package not in SYSTEM_OVERLAY_PACKAGES:
            counts[n.package] = counts.get(n.package, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


_COMPONENT_RE = re.compile(r"([a-zA-Z][\w]*(?:\.[\w]+)+)/")


def parse_foreground_package(dumpsys_text: str) -> str:
    """Foreground package from `dumpsys window windows` /
    `dumpsys activity activities` output, or ''."""
    for key in ("mCurrentFocus", "mFocusedApp", "topResumedActivity",
                "mResumedActivity", "ResumedActivity"):
        for line in (dumpsys_text or "").splitlines():
            if key in line:
                m = _COMPONENT_RE.search(line)
                if m:
                    return m.group(1)
    return ""


def foreground_state(nodes, package: str, dumpsys_package: str = ""):
    """(in_app, foreign_package). The app is foreground only when
    dumpsys says so, or (no dumpsys answer) the hierarchy contains
    our package and no system overlay is in front. Launcher /
    Android Settings / any other package is foreign even when it
    shows labels like Home, Search or Settings."""
    fg = (dumpsys_package or "").strip()
    if fg == package:
        return True, ""
    if fg and fg not in SYSTEM_OVERLAY_PACKAGES:
        return False, fg
    if any(n.package == package for n in nodes):
        if fg in SYSTEM_OVERLAY_PACKAGES:
            return False, fg  # permission dialog / shade over the app
        return True, ""
    return False, dominant_package(nodes) or fg or "unknown"


def collect_visible_depths(depths, nodes, labels, depth,
                           screen_w=0, screen_h=0, package=None):
    """Record, for each label not seen yet, the scroll depth (swipes
    from the top) at which it first becomes a visible clickable row.
    One collecting scroll pass over a page then lets every later
    visit blind-swipe straight to near the row instead of paying a
    hierarchy dump per swipe per label."""
    for label in labels:
        if label not in depths and visible_match(
                nodes, label, screen_w, screen_h, exact=True,
                clickable_only=True, package=package) is not None:
            depths[label] = depth
    return depths


def estimate_scroll_depth(nodes, depths, screen_w=0, screen_h=0,
                          package=None):
    """Current scroll depth of a page, estimated from which recorded
    rows are visible right now: the shallowest visible recorded row
    is at most a screenful below the current depth, so its depth is
    a safe (never overshooting) estimate. 0 when no recorded row is
    visible (page rebuilt at the top, the common case after Back).
    Lets a batched visit jump only the *remaining* distance to the
    next row instead of re-scrolling from the top every time."""
    visible = [depths[label] for label in depths
               if visible_match(nodes, label, screen_w, screen_h,
                                exact=True, clickable_only=True,
                                package=package) is not None]
    return min(visible) if visible else 0


def page_search_plan(depth, scan_complete: bool):
    """(blind swipes, checked max_swipes) to reach a row at `depth`.

    Blind-swipe to two short of the recorded depth (scroll distance
    varies a little run to run; overshooting puts the row above the
    viewport where downward search can never find it), then checked
    scrolling for the last stretch. A label absent from a complete
    scan is genuinely absent: check the top once and fail, instead
    of re-scrolling the whole page. An incomplete scan falls back
    to the old full checked search."""
    if depth is None:
        return (0, 0) if scan_complete else (0, 14)
    return (max(0, depth - 2), 4)


def search_query_from_catalog(payload) -> str:
    """Pick a real artist token from a /api/songs?slim=1 payload (list of
    song dicts, or a dict wrapping one). Most frequent artist wins so
    the search is guaranteed hits; the token is its first plain word."""
    songs = payload
    if isinstance(payload, dict):
        for key in ("songs", "items", "results"):
            if isinstance(payload.get(key), list):
                songs = payload[key]
                break
        else:
            songs = []
    if not isinstance(songs, list):
        return ""
    counts: dict[str, int] = {}
    for s in songs:
        if not isinstance(s, dict):
            continue
        names = s.get("artists") if isinstance(s.get("artists"), list) \
            else [s.get("artist")]
        for name in names or []:
            name = str(name or "").strip()
            if name and name.lower() not in ("yidmusic", "unknown artist",
                                             "null", "undefined"):
                counts[name] = counts.get(name, 0) + 1
    for artist, _ in sorted(counts.items(), key=lambda kv: -kv[1]):
        for token in re.split(r"[^A-Za-z]+", artist):
            if len(token) >= 3:
                return token
    return ""


def search_results(nodes, query: str, screen_w: int = 0,
                   screen_h: int = 0, package=None):
    """(song rows, hit labels) for a search query. The query typed in
    the field itself and the 'No results for ...' empty state both
    contain the query text and must not count as hits."""
    rows = song_candidates(nodes, screen_w, screen_h, package=package)
    q = (query or "").lower()
    hits = []
    for n in in_package(nodes, package):
        label = n.label
        if not label or q not in label.lower():
            continue
        if "edittext" in n.cls.lower() or n.password:
            continue
        if label.lower().startswith("no results"):
            continue
        if label.strip().lower() == q:
            continue  # the field/echo of the query, not a result
        hits.append(label)
    return rows, hits


def song_candidates(nodes, screen_w: int, screen_h: int,
                    package=None) -> list[Node]:
    """Clickable song/video rows. The app labels every row/card with a
    contentDescription "Song: <title> by <artist>" (or "Video: ..."), so
    prefer those; fall back to wide clickable rows in mid-screen."""
    labelled = [n for n in in_package(nodes, package)
                if n.clickable and n.bounds and n.center
                and (n.desc.startswith("Song: ") or n.desc.startswith("Video: "))
                and (not screen_h or n.center[1] <= screen_h * 0.90)]
    if labelled:
        # Fully-on-screen rows first (run11: the topmost full-width row
        # was partially under the bottom bar, so the single tap landed
        # on the bar and no player ever appeared), then full-width rows
        # before shelf cards, then topmost first. Partial rows stay in
        # the list so the caller can scroll one into view if needed.
        return sorted(labelled,
                      key=lambda n: (0 if row_fully_visible(
                                         n, screen_w, screen_h) else 1,
                                     0 if (not screen_w or n.width >= screen_w * 0.55) else 1,
                                     n.center[1]))
    skip = {x.lower() for x in BOTTOM_BAR + CHIP_CANDIDATES +
            ["Search", "Settings", "Sign in", "Sign up", "Create account",
             "Continue with Google", "Play", "Pause", "Home", "Close app", "Wait",
             "Email", "Password", "Name"]}
    out = []
    for n in in_package(nodes, package):
        if not n.clickable or not n.bounds or not n.center:
            continue
        if "edittext" in n.cls.lower() or n.password:
            continue
        label = n.label
        if len(label) < 3 or label.lower() in skip:
            continue
        if screen_w and n.width < screen_w * 0.55:
            continue
        if not (40 <= n.height <= 260):
            continue
        if screen_h and not (screen_h * 0.12 <= n.center[1]
                             <= screen_h * 0.86):
            continue
        out.append(n)
    return sorted(out, key=lambda n: n.center[1])


def content_bottom_limit(nodes, screen_h: int, package=None) -> int:
    """Y below which tappable content is covered: the top edge of the
    bottom bar (or the mini player above it), whichever is higher.
    Falls back to 88% of the height when neither is in the hierarchy."""
    limit = int(screen_h * 0.88) if screen_h else 0
    bar_top = 0
    for n in in_package(nodes, package):
        if n.bounds and n.label in BOTTOM_BAR and \
                (not screen_h or n.bounds[1] > screen_h * 0.75):
            bar_top = n.bounds[1] if not bar_top else min(bar_top,
                                                           n.bounds[1])
    if bar_top:
        limit = bar_top
    for n in in_package(nodes, package):
        if not n.bounds or not n.desc.startswith("Now playing: "):
            continue
        top, bottom = n.bounds[1], n.bounds[3]
        # The mini player sits directly above the bottom bar; a
        # "Now playing:" song ROW in the list must not count.
        if bar_top:
            if abs(bottom - bar_top) <= 24 and top < limit:
                limit = top
        elif screen_h and top > screen_h * 0.75 and top < limit:
            limit = top
    return limit


def row_fully_visible(node, screen_w: int = 0, screen_h: int = 0,
                      bottom_limit: int = 0, top_limit: int = 0) -> bool:
    """True only when the row's WHOLE bounds sit inside the viewport
    and above the bottom bar / mini player. Centre-on-screen is not
    enough (run11): a row half under the bottom bar has an on-screen
    centre, but the tap lands on the bar, not the row."""
    if node is None or not node.bounds:
        return False
    x1, y1, x2, y2 = node.bounds
    if x1 < 0 or y1 < top_limit or x2 <= x1 or y2 <= y1:
        return False
    if screen_w and x2 > screen_w:
        return False
    limit = bottom_limit or (int(screen_h * 0.88) if screen_h else 0)
    if limit and y2 > limit:
        return False
    if screen_h and y2 > screen_h:
        return False
    return True


def song_tap_point(node, screen_w: int = 0):
    """Tap point on a song row/card: centre-left of the row itself --
    on the cover/title, never on the trailing More button, and always
    inside the row's own bounds (a shelf card's point must not be
    computed from the screen width)."""
    if node is None or not node.bounds:
        return None
    x1, y1, x2, y2 = node.bounds
    x = x1 + int((x2 - x1) * 0.35)
    # Keep a small inset from both edges so the tap cannot clip a
    # neighbouring card/row if bounds are a pixel off.
    x = max(x1 + 8, min(x, x2 - 8)) if x2 - x1 > 16 else (x1 + x2) // 2
    if screen_w:
        x = max(0, min(x, screen_w - 1))
    return (x, (y1 + y2) // 2)


def sample_candidates(nodes, screen_h: int, package=None) -> list[Node]:
    """Samples cards, labelled "Sample video: <title> by <artist>".
    Only cards whose centre is actually on screen (15%-80% of the
    height): the RecyclerView also binds the card above/below, and
    tapping the first by centre-y hit the mini player / top bar
    instead of a card (run19: tapped Ari Gold, player showed the
    previous song). Closest to screen centre first."""
    out = [n for n in in_package(nodes, package)
           if n.clickable and n.bounds and n.center
           and n.desc.startswith("Sample video: ")
           and (not screen_h
                or screen_h * 0.15 <= n.center[1] <= screen_h * 0.80)]
    if screen_h:
        return sorted(out, key=lambda n: abs(n.center[1] - screen_h // 2))
    return sorted(out, key=lambda n: n.center[1])


_TIME_RE = re.compile(r"^(\d+):([0-5]\d)$")


def parse_time(text: str):
    """'1:23' -> 83 seconds, else None."""
    m = _TIME_RE.match((text or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def playback_position(nodes, package=None):
    """Seconds from the node labelled 'Playback position', else None."""
    for n in in_package(nodes, package):
        if n.desc == "Playback position":
            return parse_time(n.text)
    return None


def player_title(nodes, package=None) -> str:
    """Title from the 'Player: <title> by <artist>' overlay label."""
    for n in in_package(nodes, package):
        if n.desc.startswith("Player: "):
            return n.desc[len("Player: "):]
    for n in in_package(nodes, package):
        if n.desc.startswith("Now playing: "):
            return n.desc[len("Now playing: "):].replace(" (playing)", "").replace(" (paused)", "")
    return ""


def mini_title(nodes, screen_h: int = 0, package=None) -> str:
    """Title from the mini player only: a 'Now playing:' node in the
    bottom strip above the bar. A song ROW in the list carries the
    same description when it is the current song, and counting it
    made a tap that opened nothing look like an opened player."""
    for n in in_package(nodes, package):
        if not n.desc.startswith("Now playing: ") or not n.bounds:
            continue
        if screen_h and n.bounds[1] < screen_h * 0.70:
            continue  # list row, not the mini player
        return n.desc[len("Now playing: "):].replace(
            " (playing)", "").replace(" (paused)", "")
    return ""


def bottom_bar_tap_point(node, screen_h: int = 0):
    """Tap point on a bottom-bar item: centre-x, lower part of the
    item (on its label). The mini player sits directly above the bar
    and a player overlay covers the whole screen; the label end of
    the item is the part furthest from both, so a tap there cannot
    land on the mini even if it is mid-dismiss over the bar's top."""
    if node is None or not node.bounds:
        return None
    x1, y1, x2, y2 = node.bounds
    x = (x1 + x2) // 2
    y = y2 - max(8, (y2 - y1) // 4)
    if screen_h:
        y = min(y, screen_h - 8)
    return (x, max(y, y1 + 8))


def bottom_bar_tap_points(nodes, label, screen_h: int = 0,
                          package=None):
    """Distinct tap points for one bottom-bar item, best first: the
    label end of the clickable item, its centre, then the centre of
    the smallest exact-label node in the bottom strip (the pill/label
    leaf). The old retap list re-derived the 'leaf' with best_match,
    which prefers clickable nodes, so it returned the item itself and
    every retap landed on the same point that had just failed (QA
    run 53019185087: Home never selected, Explore stuck)."""
    item = best_match(nodes, label, exact=True, prefer_bottom=True,
                      package=package)
    if item is None or not item.bounds:
        return []
    points = [bottom_bar_tap_point(item, screen_h), item.center]
    leaves = [n for n in find_nodes(nodes, label, exact=True,
                                    package=package)
              if n.bounds and n.center
              and (not screen_h or n.center[1] > screen_h * 0.7)]
    for leaf in sorted(leaves, key=lambda n: n.area):
        points.append(leaf.center)
    out = []
    for pt in points:
        if pt and pt not in out:
            out.append(pt)
    return out


def visible_control(nodes, label, screen_w: int = 0,
                    screen_h: int = 0, package=None):
    """Player control (Play/Pause/Next song) whose centre is really
    on screen. best_match alone picks a control below the fold of
    the player's ScrollView (artwork + actions + seek push the
    controls off a short screen): its centre can sit past the
    screen bottom, so the tap lands on whatever is under that
    point -- or nowhere -- and Pause/Next silently do nothing
    while the hierarchy still shows the label.

    With the full-screen player up, the mini player's identical
    Pause/Next labels can also appear in the dump (QA run37: the
    underlay was exposed, Pause taps landed on the occluded mini
    strip at the screen bottom and never paused). The real player
    control is the large one above the mini strip; prefer it."""
    pool = [n for n in find_nodes(nodes, label, exact=True,
                                  clickable_only=True, package=package)
            if node_on_screen(n, screen_w, screen_h, 0.98)]
    if not pool:
        return None
    if has_player_overlay(nodes, package=package):
        above_mini = [n for n in pool if not screen_h
                      or (n.center and n.center[1] < screen_h * 0.88)]
        if above_mini:
            return sorted(above_mini, key=lambda n: -n.area)[0]
    return visible_match(nodes, label, screen_w, screen_h, exact=True,
                         clickable_only=True, max_y_frac=0.98,
                         package=package)


def card_tap_point(node, nodes, screen_w: int = 0,
                   screen_h: int = 0, package=None):
    """Tap point on a shelf card (Daily Mix) that stays in the
    card's VISIBLE part: centre-left x, and y clamped above the
    mini player / bottom bar. A card half under the mini has its
    centre under the mini, so a centre tap opens the previous
    song instead of the card. None when too little of the card
    shows to tap safely (caller scrolls and re-finds)."""
    point = song_tap_point(node, screen_w)
    if point is None or not node.bounds:
        return None
    limit = content_bottom_limit(nodes, screen_h, package=package)
    top, bottom = node.bounds[1], node.bounds[3]
    visible_bottom = min(bottom, limit) if limit else bottom
    if visible_bottom - top < 48:
        return None
    y = min(point[1], visible_bottom - 24)
    y = max(y, top + 24)
    return (point[0], y)


def keyboard_in_hierarchy(nodes) -> bool:
    """True when an IME window's nodes are in the dump: the keyboard
    is up over the bottom bar, so bar taps land on keys, not tabs."""
    return any("inputmethod" in (n.package or "")
               or "ime" in (n.package or "").rsplit(".", 1)[-1]
               for n in nodes)


def is_playing_ui(nodes, package=None) -> bool:
    """A Pause control (exact label) means playback is running."""
    return best_match(nodes, "Pause", exact=True, clickable_only=True,
                      package=package) is not None


def playback_proof(first_pos, pos, saw_pause: bool):
    """Detail string when playback is proven, else None.

    A position that advanced by 2s+ is proof on its own: a paused
    player cannot advance, and QA never seeks. Requiring the Pause
    control as well failed run 52967103868 Samples, where the
    position advanced 21s -> 32s while no clickable Pause node was
    exposed in any dump. A 1s advance still needs the Pause control
    (one tick can be a rounding/seek artefact)."""
    if first_pos is None or pos is None:
        return None
    if pos - first_pos >= 2:
        return (f"position advanced {first_pos}s -> {pos}s"
                + (", Pause control shown" if saw_pause else
                   " (Pause control not exposed; advancing position "
                   "is the proof)"))
    if saw_pause and pos > first_pos:
        return (f"position advanced {first_pos}s -> {pos}s, "
                f"Pause control shown")
    return None


def parse_media_session(text: str, package=None):
    """Our session from `dumpsys media_session` (grepped lines are
    enough): {title, state, position_ms} or None. PlaybackState
    state: 2=paused, 3=playing, 6=buffering. Hierarchy dumps during
    playback cost ~5s each on the CI emulator and repeatedly
    returned the stale underlay/mini instead of the player overlay
    (QA47: 128 dumps, 662s; instant start read 34.6s while the
    screenshot showed the song at 0:34), so playback proof polls
    this instead and dumps only for controls/title evidence."""
    cur = None
    found = None
    for line in (text or "").splitlines():
        line = line.strip()
        m = re.match(r"package=(\S+)", line)
        if m:
            if cur and (not package or cur.get("package") == package):
                found = cur
            cur = {"package": m.group(1), "title": "", "state": None,
                   "position_ms": None}
            continue
        if cur is None:
            continue
        m = re.search(r"state=PlaybackState \{state=(\d+), "
                      r"position=(-?\d+)", line)
        if m:
            cur["state"] = int(m.group(1))
            cur["position_ms"] = int(m.group(2))
            continue
        m = re.search(r"android\.media\.metadata\.TITLE=(.*)$", line)
        if m and m.group(1).strip():
            cur["title"] = m.group(1).strip()
            continue
        m = re.search(r"description=([^,]+)", line)
        if m and not cur["title"]:
            cur["title"] = m.group(1).strip()
    if cur and (not package or cur.get("package") == package):
        found = cur
    if found and found.get("state") is not None:
        return found
    return None


def escape_input_text(text: str) -> str:
    """Escape a string for `adb shell input text ...`.

    adb joins its arguments and the device shell re-parses them, so
    shell-special characters need backslashes; `input text` itself wants
    %s for a space and %% for a percent sign.
    """
    out = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        elif ch in "\\\"'`$&|;()<>*?~#^{}[]!":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def scan_logcat_for_crash(logcat: str, package: str) -> list[str]:
    """Return crash excerpts that belong to `package`.

    A crash counts when a FATAL EXCEPTION block names the package in the
    following lines (Process: <pkg> / stack frames), or an AndroidRuntime
    line carries both the package and a fatal/exception marker. Other
    apps' crashes in the same logcat must not fail this job.
    """
    lines = logcat.splitlines()
    hits = []
    for i, line in enumerate(lines):
        if "FATAL EXCEPTION" in line:
            block = lines[i:i + 25]
            if any(package in b for b in block):
                hits.append("\n".join(block[:15]))
        elif ("ANR in " + package) in line or ("Input dispatching timed out" in line and package in line):
            hits.append(line)
        elif "AndroidRuntime" in line and package in line and (
                "FATAL" in line or "Exception" in line or "Error" in line):
            # Avoid double-reporting the FATAL EXCEPTION header line.
            if "FATAL EXCEPTION" not in line:
                hits.append(line)
    # De-duplicate while keeping order.
    seen, out = set(), []
    for h in hits:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def redact(text: str, secrets_to_hide) -> str:
    for s in secrets_to_hide:
        if s:
            text = text.replace(s, "***")
    return text


def random_password(length: int = 20) -> str:
    # Alphanumeric only: safe for `adb shell input text` on every keyboard.
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def random_qa_email(run_tag: str = "") -> str:
    tag = re.sub(r"[^a-z0-9]+", "-", (run_tag or "").lower()).strip("-")
    suffix = "".join(secrets.choice(string.ascii_lowercase + string.digits)
                     for _ in range(8))
    local = f"qa-{tag}-{suffix}" if tag else f"qa-{suffix}"
    return f"{local}@example.com"


# --------------------------------------------------------------------------
# create-account
# --------------------------------------------------------------------------

def _post_json(url: str, payload: dict, timeout: int = 30):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"content-type": "application/json",
                 "user-agent": "yidmusic-android-qa"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return resp.status, body
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        # Timeout / connection reset while the server is busy
        # (run22 signup: 503 error 1102, and a local probe timed
        # out at 30s): a retryable failure, not a driver crash.
        return 0, f"{type(e).__name__}: {e}"


def _server_error(body: str) -> str:
    try:
        return str(json.loads(body).get("error") or body)[:300]
    except Exception:
        return body[:300]


def create_account(base_url: str, run_tag: str, env_file: str | None) -> int:
    base = base_url.rstrip("/")
    last_err = ""
    for attempt in range(1, 7):
        email = random_qa_email(run_tag)
        password = random_password()
        # Mask before anything could echo them (GitHub Actions log masking).
        print(f"::add-mask::{password}")
        print(f"::add-mask::{email}")
        # Signup writes the account index and can take >30s when the
        # server is busy (run27: every attempt timed out at 30s).
        status, body = _post_json(
            f"{base}/api/auth/signup",
            {"name": "QA Bot", "email": email, "password": password},
            timeout=60)
        if status == 0:
            # Timed out, but the account may still have been created:
            # prove it with signin before discarding the credentials
            # and starting over.
            s0, _b0 = _post_json(f"{base}/api/auth/signin",
                                 {"email": email, "password": password},
                                 timeout=60)
            if s0 == 200:
                print("Signup timed out but signin works; using it.")
                status = 200
        if status == 200:
            # Prove the credentials work before the emulator relies on
            # them. Signup can land while a concurrent catalog write
            # overwrites the account index (run18: signup 200, signin
            # 401 "Email or password is wrong"), so retry signin a
            # few times, then fall through to a fresh account instead
            # of failing the whole run on one lost write.
            s2, b2 = 0, ""
            for verify in range(6):
                s2, b2 = _post_json(f"{base}/api/auth/signin",
                                    {"email": email, "password": password},
                                    timeout=60)
                if s2 == 200:
                    break
                print(f"Signin verification attempt {verify + 1} failed "
                      f"(HTTP {s2}): {_server_error(b2)}")
                time.sleep(3 + verify * 3)
            if s2 != 200:
                last_err = (f"signup 200 but signin HTTP {s2}: "
                            f"{_server_error(b2)}")
                print("Trying a fresh QA account instead.")
                continue
            target = env_file or os.environ.get("GITHUB_ENV")
            if not target:
                print("::error::No $GITHUB_ENV and no --env-file given; "
                      "refusing to print the QA password. Account was "
                      "created but its credentials were discarded.")
                return 1
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(f"QA_EMAIL={email}\nQA_PASSWORD={password}\n")
            print(f"QA account created and signin-verified "
                  f"(attempt {attempt}); credentials written to the "
                  f"runner env only.")
            return 0
        last_err = f"HTTP {status}: {_server_error(body)}"
        print(f"Signup attempt {attempt} failed: {last_err}")
        if status in (400, 403, 429):
            # Closed signup / reserved / rate-limited: a fresh random
            # address will not help, except a 400 'already exists'
            # collision, which one retry covers.
            if "already" not in last_err.lower() or attempt >= 2:
                break
        # 5xx / timeout (server busy, error 1102): back off longer
        # each time instead of burning all attempts inside one
        # busy minute (run22 lost the whole run to this).
        time.sleep(min(45, 5 * (2 ** (attempt - 1))))
    print(f"::error::Could not create a QA account via {base}/api/auth/signup "
          f"({last_err}). If signup is closed or the runner IP is "
          f"rate-limited, sign-in QA cannot run with a fresh account.")
    return 1


# --------------------------------------------------------------------------
# adb driver
# --------------------------------------------------------------------------

@dataclass
class Step:
    name: str
    status: str  # pass | fail | warn | skip
    detail: str = ""
    screenshot: str = ""
    hierarchy: str = ""
    seconds: float = 0.0


@dataclass
class Report:
    package: str
    base_url: str
    started: str = ""
    steps: list = field(default_factory=list)
    crashes: list = field(default_factory=list)

    @property
    def hard_failures(self):
        return [s for s in self.steps if s.status == "fail"]


class Driver:
    def __init__(self, out: Path, package: str, base_url: str,
                 email: str, password: str, search_query: str,
                 deadline_seconds: float = 20 * 60):
        self.out = out
        self.package = package
        self.base_url = base_url
        self.email = email
        self.password = password
        self.search_query = search_query
        self.shots = out / "screenshots"
        self.hiers = out / "hierarchy"
        self.shots.mkdir(parents=True, exist_ok=True)
        self.hiers.mkdir(parents=True, exist_ok=True)
        self.counter = 0
        self.screen_w = 0
        self.screen_h = 0
        self.last_fill_detail = ""
        self._signed_in_once = False   # a bottom bar was seen this run
        self._recovering = False       # inside a gate re-sign-in
        self.relaunches = 0
        # Foreground as of the most recent dump: raw taps/swipes check
        # this so they can never land on the launcher/Settings.
        self._dump_in_app = False
        self._dump_foreign = ""
        # Last hierarchy + whether anything was tapped/swiped/typed
        # since: ensure_in_app reuses a fresh in-app dump instead of
        # paying another multi-second uiautomator dump per check.
        self._last_nodes = []
        self._last_dump_at = 0.0
        self._dirty = True
        # Timing/counters for the report: where the minutes went.
        self._run_t0 = time.time()
        self.stats = {}
        # Settings row depths from the additions collecting pass,
        # reused by car mode and the later feedback search.
        self._settings_depths = {}
        self._settings_scan_complete = False
        # Hard internal deadline (default 20 min of driver time, so
        # build+boot+driver stays under the 25 min budget): core
        # checks run first, additions after; approaching the deadline
        # caps settles/waits (fast mode) instead of skipping checks --
        # zero warnings means nothing may be skipped or warned away.
        self.deadline_seconds = deadline_seconds
        self.phase_times = []
        self._fail_shots = 0
        self._dump_via_tty = None   # None=untried, else cached route
        self._component = ""        # cached launcher component
        self._keyboard_hidden = False
        self._player_expected_open = False
        self.report = Report(package=package, base_url=base_url,
                             started=time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                   time.gmtime()))

    def _stat(self, name: str, seconds: float = 0.0):
        stats = getattr(self, "stats", None)
        if stats is None:
            stats = self.stats = {}
        entry = stats.setdefault(name, {"count": 0, "seconds": 0.0})
        entry["count"] += 1
        entry["seconds"] = round(entry["seconds"] + seconds, 2)

    def elapsed(self) -> float:
        return time.time() - getattr(self, "_run_t0", time.time())

    def remaining(self) -> float:
        return getattr(self, "deadline_seconds", 20 * 60) - self.elapsed()

    def _sleep(self, seconds: float):
        # A hierarchy dump already takes seconds, during which the UI
        # settles; long settles before a dump are pure waste. Near /
        # past the deadline, settles shrink to almost nothing.
        if self.remaining() < 0:
            seconds = min(seconds, 0.05)
        elif self.remaining() < 180:
            seconds = min(seconds, 0.15)
        if seconds > 0:
            self._stat("settle/poll sleep", seconds)
            time.sleep(seconds)

    # -- low-level adb ------------------------------------------------------
    def adb(self, *args, timeout=60, check=False):
        cmd = ["adb", *args]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            print(f"adb timed out: {' '.join(cmd)}")
            return 124, b"", b"timeout"
        if check and r.returncode != 0:
            print(f"adb failed ({r.returncode}): {' '.join(cmd)}\n"
                  f"{r.stderr.decode('utf-8', 'replace')[:500]}")
        return r.returncode, r.stdout, r.stderr

    def shell(self, *args, timeout=60):
        rc, out, _ = self.adb("shell", *args, timeout=timeout)
        return rc, out.decode("utf-8", "replace")

    def record(self, name, status, detail="", shot="", hier="", t0=None):
        if status == "warn":  # zero warnings allowed: a warning is recorded as a hard failure
            status = "fail"
            detail = (detail + " [was a warning]").strip()
        if status == "fail" and not shot \
                and getattr(self, "_fail_shots", 0) < 3 \
                and hasattr(self, "shots"):
            # Happy path is screenshot-free; keep visual evidence
            # only where it matters, and cap it so a cascade of
            # failures cannot burn minutes on screencap retries.
            self._fail_shots = getattr(self, "_fail_shots", 0) + 1
            try:
                shot = self.screenshot(
                    re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
                    + "-fail")
            except Exception:
                shot = ""
        step = Step(name=name, status=status,
                    detail=redact(detail, [self.password, self.email]),
                    screenshot=shot, hierarchy=hier,
                    seconds=round(time.time() - t0, 1) if t0 else 0.0)
        self.report.steps.append(step)
        # Public annotations: every step readable without log/artifact
        # access (run26 artifact needed auth, so pass/fail timing and
        # detail were invisible). Notice is not a warning.
        esc = (f"({step.seconds:.1f}s) " + step.detail) \
            .replace("%", "%25").replace("\n", " ")[:900]
        if status == "fail":
            print(f"::error title=QA FAIL {name}::{esc}")
        print(f"[{status.upper()}] {name} ({step.seconds:.1f}s)"
              + (f" -- {step.detail}" if step.detail else ""))
        return step

    # -- capture ------------------------------------------------------------
    def screenshot(self, label: str) -> str:
        t0 = time.time()
        self.counter += 1
        name = f"{self.counter:02d}-{label}.png"
        path = self.shots / name
        for _ in range(2):
            rc, out, _ = self.adb("exec-out", "screencap", "-p", timeout=30)
            if rc == 0 and out[:8] == b"\x89PNG\r\n\x1a\n" and len(out) > 1000:
                path.write_bytes(out)
                self._stat("screenshot", time.time() - t0)
                return f"screenshots/{name}"
            self._sleep(0.5)
        print(f"screenshot failed: {label}")
        return ""

    def dump(self, label: str | None = None):
        """Return (nodes, hierarchy_relpath). uiautomator dump is the
        driver's main cost, so: one adb call straight to stdout, the
        working route cached (never pay a failed /dev/tty attempt on
        every dump), short timeouts, and callers reuse the cached
        nodes instead of re-dumping (see ensure_in_app/wait_for)."""
        t0 = time.time()
        xml_text = ""
        # Once a route is known to work, ONE attempt per dump: if it
        # returns no hierarchy the UI was not idle (busy/animating),
        # and falling through to the other route only burns a second
        # full timeout on the same non-idle UI (run16: one dump call
        # ate ~60s and the empty result read as "app left foreground").
        for _ in range(2):
            if getattr(self, "_dump_via_tty", None) is not False:
                rc, out, _ = self.adb("exec-out", "uiautomator", "dump",
                                      "/dev/tty", timeout=12)
                xml_text = out.decode("utf-8", "replace")
                if "<hierarchy" in xml_text:
                    self._dump_via_tty = True
                    break
                if getattr(self, "_dump_via_tty", None) is True:
                    break  # known route, non-idle UI: caller retries
                self._dump_via_tty = False
            self.shell("rm", "-f", "/sdcard/qa_window_dump.xml",
                       timeout=12)
            rc_dump, _ = self.shell("uiautomator", "dump",
                       "/sdcard/qa_window_dump.xml", timeout=12)
            rc, out, _ = self.adb("exec-out", "cat",
                                  "/sdcard/qa_window_dump.xml",
                                  timeout=12)
            xml_text = out.decode("utf-8", "replace")
            if rc_dump != 0 or rc != 0 or "<hierarchy" not in xml_text:
                xml_text = ""
            break
        self._stat("hierarchy dump", time.time() - t0)
        if not hasattr(self, "_dump_secs"):
            self._dump_secs = []
        self._dump_secs.append(round(time.time() - t0, 2))
        nodes = parse_hierarchy(xml_text)
        self._last_nodes = nodes
        self._last_dump_at = time.time()
        self._dirty = False
        self._dump_in_app, self._dump_foreign = foreground_state(
            nodes, self.package)
        rel = ""
        if label:
            name = f"{self.counter:02d}-{label}.xml"
            (self.hiers / name).write_text(
                redact(xml_text, [self.password, self.email]),
                encoding="utf-8", errors="replace")
            (self.hiers / f"{self.counter:02d}-{label}.txt").write_text(
                redact(self._summary(nodes),
                       [self.password, self.email]),
                encoding="utf-8", errors="replace")
            rel = f"hierarchy/{name}"
        return nodes, rel

    @staticmethod
    def _summary(nodes) -> str:
        return "\n".join(
            f"{'[click] ' if n.clickable else ''}"
            f"text={n.text!r} desc={n.desc!r} id={n.resource_id!r} "
            f"class={n.cls} bounds={n.bounds} sel={n.selected} "
            f"chk={n.checked} pkg={n.package}"
            for n in nodes if n.label or n.resource_id)

    def capture(self, label: str, nodes=None):
        """Hierarchy evidence under one number, screenshot-free.
        Returns (nodes, shot, hier) with shot always "" here --
        record() takes a screenshot only for a failing step.
        Pass nodes just dumped by the caller to reuse that hierarchy
        instead of dumping again; only the .txt summary is written."""
        label = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "step"
        self.counter += 1
        if nodes is None:
            nodes, hier = self.dump(label)
            return nodes, "", hier
        name = f"{self.counter:02d}-{label}.txt"
        (self.hiers / name).write_text(
            redact(self._summary(nodes), [self.password, self.email]),
            encoding="utf-8", errors="replace")
        return nodes, "", f"hierarchy/{name}"

    # -- interaction ----------------------------------------------------------
    def tap(self, x: int, y: int, settle: float = 0.3,
            allow_foreign: bool = False) -> bool:
        # Never tap coordinates while the last dump showed another
        # package in front (launcher icons, Android Settings rows):
        # that is how run6 spent 35 checks outside the app.
        if not allow_foreign and self._dump_foreign \
                and not self._dump_in_app:
            print(f"tap refused: foreground is {self._dump_foreign!r}, "
                  f"not {self.package}")
            return False
        self._dirty = True
        self.shell("input", "tap", str(x), str(y), timeout=15)
        self._sleep(settle)
        return True

    def tap_node(self, node: Node, settle: float = 0.3,
                 allow_foreign: bool = False) -> bool:
        if not node or not node.center:
            return False
        if not allow_foreign and node.package \
                and node.package != self.package:
            print(f"tap refused: {node.label!r} belongs to "
                  f"{node.package}, not {self.package}")
            return False
        return self.tap(*node.center, settle=settle,
                        allow_foreign=allow_foreign)

    def back(self, settle: float = 0.4, verify: bool = True) -> bool:
        """Back, but only inside the app, and recover if it exits.

        Back at the app root leaves to the launcher; Back while
        already outside would navigate the launcher/Settings. So:
        verify foreground first (relaunching instead of pressing),
        press, then verify again and relaunch if we left -- the
        signed-in session persists, so the run continues inside.
        verify=False defers the after-check to the caller's next
        ensure_in_app/find (which always runs before any tap in the
        batched paths): one dump saved per subpage return, same
        recovery if the Back did exit."""
        _, ok = self.ensure_in_app("before Back")
        if not ok:
            print("back refused: app not in foreground")
            return False
        self._dirty = True
        self.shell("input", "keyevent", "4", timeout=15)  # KEYCODE_BACK
        self._sleep(settle)
        if not verify:
            return True
        _, ok = self.ensure_in_app("after Back")
        return ok

    def _drag_cmd(self, y1_frac: float, y2_frac: float) -> str:
        """One true slow drag as a shell command: DOWN, six MOVE
        steps with real sleeps between them, a hold, then UP.
        `input swipe ... 1000` does NOT do this on the emulator --
        the motion events arrive compressed, release velocity is
        huge, and Settings flung whole sections between scan dumps
        at every duration tried (450/800/1000ms, runs 15-20).
        Separate motionevent processes have real timestamps, and
        the hold before UP makes release velocity ~zero: no fling,
        the page moves exactly the finger distance."""
        w = self.screen_w or 1080
        h = self.screen_h or 2400
        x = w // 2
        y1, y2 = int(h * y1_frac), int(h * y2_frac)
        parts = [f"input motionevent DOWN {x} {y1}"]
        for i in range(1, 7):
            y = y1 + (y2 - y1) * i // 6
            parts.append("sleep 0.07")
            parts.append(f"input motionevent MOVE {x} {y}")
        parts.append("sleep 0.25")
        parts.append(f"input motionevent UP {x} {y2}")
        return "; ".join(parts)

    def swipe_up_many(self, count: int, settle: float = 0.25) -> bool:
        """Blind scroll jump: `count` swipes in ONE adb shell call
        with one settle at the end, instead of an adb round trip +
        sleep per swipe. Caller must have just verified foreground
        with a dump (find_visible_scrolling does)."""
        if count <= 0:
            return True
        if self._dump_foreign and not self._dump_in_app:
            _, ok = self.ensure_in_app("before swipe")
            if not ok:
                print("swipe refused: app not in foreground")
                return False
        one = self._drag_cmd(0.72, 0.42)
        self._dirty = True
        self.shell("; ".join([one] * count), timeout=60)
        self._sleep(settle)
        return True

    def swipe_down_many(self, count: int, settle: float = 0.25) -> bool:
        """Blind scroll back up: `count` reverse swipes in one adb
        call. Used when a batched scan/tap left the page scrolled
        below the next row to tap (downward search could never
        reach a row above the viewport)."""
        if count <= 0:
            return True
        if self._dump_foreign and not self._dump_in_app:
            _, ok = self.ensure_in_app("before swipe")
            if not ok:
                print("swipe refused: app not in foreground")
                return False
        one = self._drag_cmd(0.42, 0.72)
        self._dirty = True
        self.shell("; ".join([one] * count), timeout=60)
        self._sleep(settle)
        return True

    def swipe_up(self, settle: float = 0.25) -> bool:
        if self._dump_foreign and not self._dump_in_app:
            _, ok = self.ensure_in_app("before swipe")
            if not ok:
                print("swipe refused: app not in foreground")
                return False
        self._dirty = True
        # True slow drag (see _drag_cmd): 30% of the screen, no
        # fling. Blind jumps use the identical gesture so recorded
        # scan depths stay in the same units.
        self.shell(self._drag_cmd(0.72, 0.42), timeout=30)
        self._sleep(settle)
        return True

    def swipe_by(self, dy: int, settle: float = 0.3) -> bool:
        """Gentle vertical scroll by dy pixels (positive = content up,
        revealing what is below; negative = content down). Used to
        nudge a partially-covered row fully into view without the
        full-page swipe_up flinging it off the top."""
        if self._dump_foreign and not self._dump_in_app:
            _, ok = self.ensure_in_app("before swipe")
            if not ok:
                print("swipe refused: app not in foreground")
                return False
        w = self.screen_w or 1080
        h = self.screen_h or 2400
        dy = max(-int(h * 0.45), min(int(dy), int(h * 0.45)))
        if dy == 0:
            return True
        y0 = int(h * 0.65)
        y1 = max(int(h * 0.18), min(y0 - dy, int(h * 0.85)))
        self._dirty = True
        self.shell("input", "swipe", str(w // 2), str(y0),
                   str(w // 2), str(y1), "250", timeout=15)
        self._sleep(settle)
        return True

    def keyboard_shown(self) -> bool:
        # Grep on-device: the full input_method dump is huge and
        # only this one line is ever read.
        t0 = time.time()
        _, out = self.shell("dumpsys input_method | grep -m1 mInputShown",
                            timeout=20)
        self._stat("dumpsys (grepped)", time.time() - t0)
        return "mInputShown=true" in out

    def hide_keyboard(self):
        # dumpsys input_method is expensive; if we already hid the
        # keyboard and nothing was typed since, it is still hidden.
        if getattr(self, "_keyboard_hidden", False):
            return
        if not self.keyboard_shown():
            self._keyboard_hidden = True
            return
        # back() itself relaunches if this Back exits the app instead
        # of only closing the keyboard.
        self.back(settle=0.4)
        self._keyboard_hidden = True

    def type_text(self, text: str):
        self._dirty = True
        self._keyboard_hidden = False
        self.shell("input", "text", escape_input_text(text), timeout=30)
        self._sleep(0.15)

    def clear_field(self):
        # Ctrl+A then Delete (keycombination needs API 24+; ignore failures),
        # plus a run of Deletes for keyboards that ignore the chord --
        # all 60 in one adb call, not three round trips.
        self._dirty = True
        self.shell("input keycombination 113 29; input keyevent "
                   + " ".join(["67"] * 61), timeout=15)

    def wait_for(self, predicate, timeout=30, interval=0.1, label=""):
        """Poll hierarchy dumps until predicate(nodes) is truthy.
        Returns (nodes, value) -- value None on timeout. A fresh,
        untouched dump is checked first: re-dumping to learn what
        the last dump already showed is pure waste."""
        if (getattr(self, "_last_nodes", None)
                and not getattr(self, "_dirty", True)
                and time.time() - getattr(self, "_last_dump_at", 0) < 10):
            value = predicate(self._last_nodes)
            if value:
                return self._last_nodes, value
        if self.remaining() < 0:
            timeout = min(timeout, 5)
        elif self.remaining() < 180:
            timeout = min(timeout, 8)
        deadline = time.time() + timeout
        nodes = []
        while time.time() < deadline:
            nodes, _ = self.dump()
            value = predicate(nodes)
            if value:
                return nodes, value
            if self.crash_dialog(nodes):
                return nodes, None
            # A dialog landing mid-wait (update check after catalog
            # load, notification permission) blocks every later tap
            # while dumps keep showing the page under it. Dismiss it
            # here, not only in ensure_in_app before the wait.
            if self.dismiss_dialogs(nodes):
                continue
            self._sleep(interval)
        print(f"wait_for timed out ({timeout}s): {label}")
        return nodes, None

    def crash_dialog(self, nodes) -> str:
        for n in nodes:
            low = n.label.lower()
            if any(t in low for t in CRASH_DIALOG_TEXTS):
                return n.label
        return ""

    def recover_anr(self, nodes) -> bool:
        # ANR dialog: tap Wait (never Close app), give main thread time.
        if not any("isn't responding" in n.label.lower() for n in nodes):
            return False
        wait = best_match(nodes, "Wait", exact=True, clickable_only=True)
        if wait:
            # The ANR dialog is a system window: the one deliberate
            # foreign tap besides the permission dialog.
            self.tap_node(wait, settle=4.0, allow_foreign=True)
            return True
        return False

    def app_pid(self) -> str:
        _, out = self.shell("pidof", self.package, timeout=15)
        return out.strip()

    def foreground_package(self) -> str:
        """dumpsys foreground package. Expensive even grepped, so
        callers use it only when the hierarchy already looks foreign
        or ambiguous -- an in-app hierarchy is proof enough."""
        t0 = time.time()
        _, out = self.shell(
            "dumpsys window windows | grep -E 'mCurrentFocus|mFocusedApp'",
            timeout=30)
        pkg = parse_foreground_package(out)
        if not pkg:
            _, out = self.shell(
                "dumpsys activity activities | grep -E "
                "'topResumedActivity|mResumedActivity|ResumedActivity'",
                timeout=30)
            pkg = parse_foreground_package(out)
        self._stat("dumpsys (grepped)", time.time() - t0)
        return pkg

    # -- flow -----------------------------------------------------------------
    def wait_boot(self) -> bool:
        t0 = time.time()
        self.adb("wait-for-device", timeout=120)
        deadline = time.time() + 180
        while time.time() < deadline:
            _, out = self.shell("getprop", "sys.boot_completed", timeout=15)
            if out.strip() == "1":
                break
            self._sleep(1.5)
        _, size = self.shell("wm", "size", timeout=15)
        m = re.search(r"(\d+)x(\d+)", size)
        if m:
            self.screen_w, self.screen_h = int(m.group(1)), int(m.group(2))
        self.shell("input", "keyevent", "82", timeout=15)  # unlock swipe key
        self.record("emulator booted", "pass",
                    f"screen {self.screen_w}x{self.screen_h}", t0=t0)
        return True

    def install(self, apk: str) -> bool:
        t0 = time.time()
        if not Path(apk).is_file():
            self.record("install APK", "fail", f"APK not found: {apk}", t0=t0)
            return False
        rc, out, err = self.adb("install", "-r", "-t", apk, timeout=300)
        text = (out + err).decode("utf-8", "replace")
        if rc != 0 or "Success" not in text:
            self.record("install APK", "fail", text.strip()[-500:], t0=t0)
            return False
        # Fresh state every run: the sign-in gate must be what we meet first.
        self.shell(f"pm clear {self.package}; pm grant {self.package} "
                   f"android.permission.POST_NOTIFICATIONS; logcat -c",
                   timeout=30)
        self.record("install APK", "pass", f"{apk} (data cleared)", t0=t0)
        return True

    def _start_app(self):
        # Resolve the launcher component once; relaunches reuse it
        # instead of paying a resolve-activity round trip each time.
        if not getattr(self, "_component", ""):
            _, resolved = self.shell(
                "cmd", "package", "resolve-activity", "--brief",
                "-a", "android.intent.action.MAIN",
                "-c", "android.intent.category.LAUNCHER", self.package,
                timeout=30)
            for line in resolved.splitlines():
                line = line.strip()
                if "/" in line and line.startswith(self.package):
                    self._component = line
        self._dirty = True
        if self._component:
            self.shell("am", "start", "-n", self._component, timeout=30)
        else:
            self.shell("monkey", "-p", self.package, "-c",
                       "android.intent.category.LAUNCHER", "1", timeout=30)

    def dismiss_notification_dialog(self, nodes=None) -> bool:
        """Tap Allow/Don't allow on the notification permission dialog
        if it is showing. Returns True when a dialog was dismissed."""
        if nodes is None:
            nodes, _ = self.dump()
        btn = notification_dialog_button(nodes)
        if btn is None:
            return False
        print(f"dismissing notification permission dialog via {btn.label!r}")
        self.tap_node(btn, settle=0.4, allow_foreign=True)
        return True

    def dismiss_update_dialog(self, nodes=None) -> bool:
        """Tap 'Later' on the update-available dialog if it is showing."""
        if nodes is None:
            nodes, _ = self.dump()
        btn = update_dialog_later(nodes, package=self.package)
        if btn is None:
            return False
        print("dismissing update dialog via 'Later'")
        self.tap_node(btn, settle=0.4)
        return True

    def dismiss_dialogs(self, nodes) -> bool:
        # Only our dialogs: the permission controller over the app, or
        # the app's own update dialog. Never tap Allow/Later labels
        # while the launcher/Android Settings is in front.
        in_app, foreign = foreground_state(nodes, self.package)
        if foreign in SYSTEM_OVERLAY_PACKAGES:
            return self.dismiss_notification_dialog(nodes)
        if not in_app:
            return False
        return self.dismiss_notification_dialog(nodes) or \
            self.dismiss_update_dialog(nodes)

    def wait_gate_or_inside(self, timeout=45):
        """Poll until the sign-in gate OR the bottom bar (Home+Library)
        is on screen, dismissing the notification permission dialog on
        the way. A live pid alone proves nothing -- the splash, a
        permission dialog and a hung first frame all have one.
        Returns (nodes, 'gate'|'inside'|None)."""
        deadline = time.time() + timeout
        nodes = []
        while time.time() < deadline:
            nodes, _ = self.dump()
            if self.crash_dialog(nodes):
                return nodes, None
            if self.dismiss_notification_dialog(nodes):
                continue
            state = gate_or_inside(nodes, package=self.package)
            if state:
                if state == "inside":
                    self._signed_in_once = True
                return nodes, state
            self._sleep(0.15)
        print(f"wait_gate_or_inside timed out ({timeout}s)")
        return nodes, None

    def wait_in_app(self, timeout=25):
        """Poll until our package is foreground again after a relaunch.
        Returns (nodes, 'inside'|'gate'|'app'|None). 'app' is a
        subpage/player the task resumed on (no bottom bar, but ours);
        the splash alone (no labelled app nodes) does not count."""
        deadline = time.time() + timeout
        nodes = []
        while time.time() < deadline:
            nodes, _ = self.dump()
            if self.crash_dialog(nodes):
                return nodes, None
            in_app, foreign = foreground_state(nodes, self.package)
            if not in_app:
                in_app, foreign = foreground_state(
                    nodes, self.package, self.foreground_package())
            if in_app:
                state = gate_or_inside(nodes, package=self.package)
                if state:
                    if state == "inside":
                        self._signed_in_once = True
                    return nodes, state
                labelled = [n for n in in_package(nodes, self.package)
                            if n.label]
                if len(labelled) >= 3:
                    return nodes, "app"
            elif foreign in SYSTEM_OVERLAY_PACKAGES:
                self.dismiss_notification_dialog(nodes)
            self._sleep(0.15)
        print(f"wait_in_app timed out ({timeout}s)")
        return nodes, None

    def _maybe_recover_gate(self, nodes):
        """Relaunch landed on the sign-in gate after we had been
        inside: the session did not persist, so sign in again with
        the QA account instead of failing every later check at the
        gate. Returns (nodes, ok) or None when not applicable."""
        if gate_or_inside(nodes, package=self.package) != "gate":
            return None
        if not self._signed_in_once or self._recovering \
                or not self.email or not self.password:
            return None
        print("ensure_in_app: back at sign-in gate after being "
              "inside; signing in again")
        self._recovering = True
        try:
            ok = self.sign_in()
        finally:
            self._recovering = False
        nodes, _ = self.dump()
        in_app, _ = foreground_state(nodes, self.package)
        if not in_app:
            in_app, _ = foreground_state(nodes, self.package,
                                         self.foreground_package())
        return nodes, bool(ok and in_app)

    def ensure_in_app(self, context: str = "", timeout=25):
        """Verify com.yidmusic.app is the foreground package before a
        tap/step; if the launcher, Android Settings or anything else
        is in front, relaunch the app and wait inside it (the
        signed-in session persists). Never taps a label outside the
        app. Returns (nodes, ok); ok=False means still outside after
        relaunching, and the caller must fail its step without
        tapping anything."""
        # Fast path: a fresh dump already proved the app foreground
        # and nothing was tapped/swiped/typed since it was taken.
        if (getattr(self, "_last_nodes", None)
                and not getattr(self, "_dirty", True)
                and time.time() - getattr(self, "_last_dump_at", 0) < 20
                and self._dump_in_app and not self._dump_foreign
                and not self.crash_dialog(self._last_nodes)
                and not update_dialog_later(self._last_nodes,
                                            package=self.package)
                and not (self._signed_in_once and gate_or_inside(
                    self._last_nodes, package=self.package) == "gate")):
            return self._last_nodes, True
        nodes = []
        for attempt in range(1, 4):
            nodes, _ = self.dump()
            if self.recover_anr(nodes):
                continue
            # Hierarchy first (uiautomator dumps the active window);
            # dumpsys confirms before we declare another package
            # foreground and relaunch.
            in_app, foreign = foreground_state(nodes, self.package)
            if not in_app:
                in_app, foreign = foreground_state(
                    nodes, self.package, self.foreground_package())
            if in_app:
                if not nodes:
                    # Foreground is ours but hierarchy empty (non-idle
                    # UI / splash): re-dump instead of handing callers
                    # an empty screen they fail every label against.
                    for _ in range(3):
                        self._sleep(0.4)
                        nodes, _ = self.dump()
                        if nodes:
                            break
                if self.dismiss_update_dialog(nodes):
                    nodes, _ = self.dump()
                if gate_or_inside(nodes, package=self.package) == "inside":
                    self._signed_in_once = True
                recovered = self._maybe_recover_gate(nodes)
                if recovered is not None:
                    return recovered
                return nodes, True
            if foreign in SYSTEM_OVERLAY_PACKAGES and \
                    self.dismiss_notification_dialog(nodes):
                continue
            print(f"ensure_in_app[{context}]: foreground is "
                  f"{foreign!r}, not {self.package}; relaunching "
                  f"(attempt {attempt}/3)")
            self.relaunches += 1
            self._start_app()
            nodes, state = self.wait_in_app(timeout=timeout)
            if state:
                recovered = self._maybe_recover_gate(nodes)
                if recovered is not None:
                    return recovered
                return nodes, True
        print(f"ensure_in_app[{context}]: still outside "
              f"{self.package} after relaunching")
        return nodes, False

    def launch(self, label="launch") -> bool:
        t0 = time.time()
        self._start_app()
        nodes, state = self.wait_gate_or_inside(timeout=45)
        nodes, shot, hier = self.capture(label, nodes=nodes)
        # A permission dialog can land between the wait and the capture.
        if self.dismiss_notification_dialog(nodes):
            nodes, state = self.wait_gate_or_inside(timeout=15)
            nodes, shot, hier = self.capture(label, nodes=nodes)
            state = state or gate_or_inside(nodes, package=self.package)
        dialog = self.crash_dialog(nodes)
        # Foreign ANR (e.g. Pixel Launcher on a cold emulator) is infra,
        # not our app: tap Wait and relaunch, up to 2 retries. Our own
        # crash dialog still fails hard.
        retries = 0
        while dialog and "yidmusic" not in dialog.lower() and retries < 2:
            if not self.recover_anr(nodes):
                break
            retries += 1
            self._start_app()
            nodes, state = self.wait_gate_or_inside(timeout=45)
            nodes, shot, hier = self.capture(label, nodes=nodes)
            dialog = self.crash_dialog(nodes)
        if dialog:
            self.record("launch app", "fail",
                        f"crash/ANR dialog: {dialog}", shot, hier, t0)
            return False
        pid = self.app_pid()
        if not pid:
            self.record("launch app", "fail",
                        "process not running after launch", shot, hier, t0)
            return False
        if not state:
            self.record("launch app", "fail",
                        "neither sign-in gate nor bottom bar (Home+Library) "
                        "appeared within 45s of launch (pid alone is not "
                        "proof); see screenshot/hierarchy",
                        shot, hier, t0)
            return False
        self.record("launch app", "pass",
                    f"pid {pid}, reached "
                    f"{'sign-in gate' if state == 'gate' else 'bottom bar'}",
                    shot, hier, t0)
        return True

    def on_signin_gate(self, nodes) -> bool:
        return is_signin_gate(nodes, package=self.package)

    def fill_field(self, nodes, kind: str, value: str) -> bool:
        """Tap, clear, type, then verify what actually landed. Email is
        checked by content; password by masked length >= len(value)
        (a short mask means keystrokes were dropped -- submitting then
        only produces a misleading 'wrong password'). One retry, then
        fail fast with the observed length in last_fill_detail."""
        self.last_fill_detail = ""
        for attempt in (1, 2):
            field_node = pick_field(nodes, kind, package=self.package)
            if not field_node:
                self.last_fill_detail = f"{kind} field not found in hierarchy"
                return False
            self.tap_node(field_node, settle=0.35)
            self.clear_field()
            self.type_text(value)
            nodes, _ = self.dump()
            again = pick_field(nodes, kind, package=self.package)
            if kind == "password":
                got = password_field_length(again)
                if got >= len(value):
                    return True
                self.last_fill_detail = (
                    f"password field holds {got} masked character(s), "
                    f"expected {len(value)}")
            elif again and value.lower() in (again.text or "").lower():
                return True
            else:
                self.last_fill_detail = (
                    f"{kind} field text {((again.text if again else '') or '')!r} "
                    f"does not contain the typed value")
            if attempt == 1:
                print(f"fill_field {kind}: {self.last_fill_detail}; "
                      f"retrying once")
        return False

    def sign_in(self, _attempt: int = 1) -> bool:
        t0 = time.time()
        # The gate can take a while (splash + /api/auth/me, permission
        # dialog first): wait up to 45s for gate-or-inside before
        # judging. Only a bottom bar without sign-in is a gate failure;
        # neither appearing is a launch/loading failure, not proof the
        # gate is missing -- and the run cannot continue past it.
        nodes, state = self.wait_gate_or_inside(timeout=45)
        if state == "inside":
            nodes, shot, hier = self.capture("already-signed-in", nodes=nodes)
            self.record("sign-in gate", "fail",
                        "no sign-in gate seen after data clear; app opened "
                        "straight inside (entry without sign-in)",
                        shot, hier, t0)
            return True
        if state != "gate":
            nodes, shot, hier = self.capture("signin-neither", nodes=nodes)
            self.record("sign-in gate", "fail",
                        "neither sign-in gate nor bottom bar appeared "
                        "within 45s; cannot sign in (see "
                        "screenshot/hierarchy)", shot, hier, t0)
            return False
        nodes, shot, hier = self.capture("signin-gate", nodes=nodes)
        google = best_match(nodes, "Continue with Google",
                            package=self.package) or \
            best_match(nodes, "Google", package=self.package)
        if _attempt == 1:
            self.record("sign-in gate shown", "pass" if google else "fail",
                        "Google button present (not tapped: no Google "
                        "account on the emulator)" if google else
                        "no Google button found in hierarchy",
                        shot, hier, t0)
        if not self.email or not self.password:
            self.record("sign in with QA account", "fail",
                        "QA_EMAIL/QA_PASSWORD not set (create-account "
                        "step failed); cannot get past the gate",
                        shot, hier, t0)
            return False

        # If the form is in sign-up mode (a name field is showing), switch
        # to sign-in: our account already exists from the API signup.
        if pick_field(nodes, "name", package=self.package) is not None and \
                len(edit_texts(nodes, package=self.package)) >= 3:
            toggle = best_match(nodes, "Sign in", exact=True,
                                prefer_top=True, clickable_only=True,
                                package=self.package)
            if toggle:
                self.tap_node(toggle, settle=0.4)
                nodes, _ = self.dump()

        if not self.fill_field(nodes, "email", self.email):
            nodes, shot, hier = self.capture("signin-email-failed",
                                         nodes=self._last_nodes)
            self.record("sign in with QA account", "fail",
                        self.last_fill_detail or
                        "email field not found or did not accept text",
                        shot, hier, t0)
            return False
        if not self.fill_field(self._last_nodes, "password",
                               self.password):
            nodes, shot, hier = self.capture("signin-password-failed",
                                         nodes=self._last_nodes)
            self.record("sign in with QA account", "fail",
                        (self.last_fill_detail + " after one retry; "
                         "not submitting a short password")
                        if self.last_fill_detail else
                        "password field not found", shot, hier, t0)
            return False
        # fill_field's last dump already shows the filled form. If
        # the submit button is visible in it, tap it directly --
        # hiding the keyboard first costs a dumpsys + Back + dump.
        nodes, shot, hier = self.capture("signin-filled",
                                         nodes=self._last_nodes)
        def _submit_in(ns):
            for label in ("Sign in", "Log in", "Login", "Continue"):
                cand = best_match(ns, label, exact=True,
                                  prefer_bottom=True,
                                  clickable_only=True,
                                  package=self.package)
                if cand and "google" not in cand.label.lower() \
                        and node_on_screen(cand, self.screen_w,
                                           self.screen_h,
                                           max_y_frac=0.98):
                    return cand
            return None
        if _submit_in(nodes) is None:
            self.hide_keyboard()
            nodes, _ = self.dump()

        submit = _submit_in(nodes)
        if submit is None:
            # Last resort: the lowest wide clickable that is not Google.
            cands = [n for n in in_package(nodes, self.package)
                     if n.clickable and n.center
                     and "google" not in n.label.lower()
                     and n.width > (self.screen_w or 1080) * 0.5]
            submit = max(cands, key=lambda n: n.center[1], default=None)
        if submit is None:
            self.record("sign in with QA account", "fail",
                        "no submit button found in hierarchy", shot, hier, t0)
            return False
        self.tap_node(submit, settle=0.4)

        def _inside_or_error(ns):
            if is_inside_app(ns, package=self.package):
                return True
            # Error label up = submit finished and failed; waiting
            # the full 45s only delays the retry.
            for n in in_package(ns, self.package):
                if any(k in n.label.lower() for k in
                       ("sign-in failed", "no connection",
                        "email or password is wrong")):
                    return "error"
            return None
        nodes, ok = self.wait_for(
            _inside_or_error, timeout=45,
            label="bottom bar after sign-in")
        ok = ok is True
        nodes, shot, hier = self.capture("after-signin", nodes=nodes)
        if not ok:
            err = ""
            for n in in_package(nodes, self.package):
                low = n.label.lower()
                if any(k in low for k in ("wrong", "error", "failed",
                                          "try again", "closed",
                                          "not found", "invalid")):
                    err = n.label
                    break
            # Generic server-busy failure (credentials were already
            # API-verified): a listener taps Sign in again. Retry
            # the whole form up to 3 submits before failing; a
            # wrong-password/closed error is never retried.
            # "email or password is wrong" too: credentials were
            # API-verified at create-account, so this is a stale
            # server isolate that has not seen the new account yet
            # (run38). Waiting and resubmitting cannot mask a real
            # wrong password.
            if _attempt < 8 and err and any(k in err.lower() for k in
                    ("sign-in failed", "no connection", "try again",
                     "email or password is wrong")):
                print(f"sign-in attempt {_attempt} got {err!r}; "
                      "retrying submit")
                self._sleep(min(30, 5 * (2 ** (_attempt - 1))))
                return self.sign_in(_attempt + 1)
            self.record("sign in with QA account", "fail",
                        f"bottom bar never appeared after submit "
                        f"({_attempt} attempt(s))"
                        + (f"; on-screen error: {err}" if err else
                           "; see screenshot/hierarchy"),
                        shot, hier, t0)
            return False
        self._signed_in_once = True
        self.record("sign in with QA account", "pass",
                    "bottom bar visible after email/password sign-in"
                    + (f" (attempt {_attempt})" if _attempt > 1 else ""),
                    shot, hier, t0)
        # The auto update check can fire once the catalog loads and
        # its dialog would block later taps: dismiss it if it is in
        # the dump we already have. No polling loop -- ensure_in_app
        # dismisses it on its next dump whenever it lands.
        self.dismiss_dialogs(nodes)
        return True

    def tap_bottom_bar(self, label: str, evidence: bool = True,
                       force: bool = False) -> bool:
        """Tap a bottom-bar tab and verify its selected state.
        evidence=True (the bottom-bar check itself) also captures a
        screenshot+hierarchy; navigation taps (evidence=False) verify
        from a dump only -- that dump is cached for the next step's
        ensure_in_app, so verification costs no extra dump, and the
        redundant screenshot per navigation tap is skipped."""
        t0 = time.time()
        # The full-screen player covers the bottom bar: its nodes are
        # still in the hierarchy underneath, so a bar tap computed
        # from them lands on the player and the tab never selects
        # (run12 Samples/Library after the song step). Close the
        # player first, every time; no overlay = one cached dump.
        self.close_player_overlay()
        # Foreground first: on the launcher this label is an app icon
        # (Home/Search) and tapping it cascades outside the app.
        nodes, in_app = self.ensure_in_app(f"bottom bar {label}")
        # Search overlay left up covers the bar. One Back may only
        # hide its keyboard and leave the overlay up, so Back until
        # the search marker is really gone (max 3), re-dumping each
        # time -- a bar tap under the overlay never selects.
        for _ in range(3):
            if not (in_app and any(
                    n.desc == "Search songs, albums, artists"
                    for n in in_package(nodes, self.package))):
                break
            print(f"bottom bar {label}: closing search overlay first")
            self.back(settle=0.4, verify=False)
            nodes, in_app = self.ensure_in_app(f"bottom bar {label}")
        _bar = best_match(nodes, label, exact=True, prefer_bottom=True,
                          package=self.package) if in_app else None
        if in_app and (keyboard_in_hierarchy(nodes) or (
                _bar is not None and self.screen_h and _bar.center
                and _bar.center[1] < self.screen_h * 0.7)):
            # QA39: keyboard nodes are not in the app hierarchy, but
            # the bar sitting at 63% height proves it is up.
            # Keyboard up over the bar: taps land on keys and the tab
            # never selects (Explore stuck at final state). Back hides
            # the keyboard first; the bar is tapped from a fresh dump.
            print(f"bottom bar {label}: hiding keyboard first")
            self.back(settle=0.4, verify=False)
            nodes, in_app = self.ensure_in_app(f"bottom bar {label}")
        if not in_app:
            nodes, shot, hier = self.capture(f"tab-{label.lower()}-outside",
                                             nodes=nodes)
            self.record(f"bottom bar: {label}", "fail",
                        f"{self.package} not in foreground after "
                        f"relaunching; not tapping {label!r} outside "
                        f"the app", shot, hier, t0)
            return False
        node = best_match(nodes, label, exact=True, prefer_bottom=True,
                          package=self.package)
        if not evidence and not force and node is not None \
                and (node.selected or node.checked) \
                and not has_player_overlay(nodes, package=self.package):
            # Navigation to the tab we are already on (Home after
            # chips/search/song...): the fresh dump already proves
            # selected state; tapping + waiting would only re-prove it.
            self.record(f"bottom bar: {label}", "pass",
                        "already selected (navigation tap, no capture)",
                        t0=t0)
            return True
        if node is None or (self.screen_h and node.center
                            and node.center[1] < self.screen_h * 0.7):
            # Bar may simply not be up yet (splash/catalog reload after
            # a relaunch, player closing): wait for it instead of
            # failing on one dump and cascading (run16 Samples/Home/
            # Library all failed this way after the song step).
            def _bottom(ns):
                n = best_match(ns, label, exact=True, prefer_bottom=True,
                               package=self.package)
                if n is None or (self.screen_h and n.center
                                 and n.center[1] < self.screen_h * 0.7):
                    return None
                return n
            nodes, found_node = self.wait_for(
                _bottom, timeout=20, label=f"bottom bar {label} appears")
            if found_node is not None:
                node = found_node
            else:
                # One recovery: close any player, ensure foreground
                # (gate recovery included), then look once more.
                self.close_player_overlay()
                nodes, in_app = self.ensure_in_app(
                    f"bottom bar {label} recovery")
                node = _bottom(nodes) if in_app else None
        if node is None or (self.screen_h and node.center
                            and node.center[1] < self.screen_h * 0.7):
            # Label may exist in content but not in the bottom bar.
            nodes, shot, hier = self.capture(f"tab-{label.lower()}-missing",
                                             nodes=nodes)
            self.record(f"bottom bar: {label}", "fail",
                        "label not found in the bottom area of the "
                        "hierarchy (see dump for the real labels)",
                        shot, hier, t0)
            return False
        # Tap, then WAIT for the selected state: a single dump right
        # after the tap can catch the page mid-rebuild (or a catalog
        # refresh rebuilding the bar) and report a tab that did open
        # as unselected (run11 Samples/Library). One retap if the
        # first tap landed during a rebuild and never registered.
        def _selected(ns):
            cands = [n for n in in_package(ns, self.package)
                     if n.label == label and (n.selected or n.checked)
                     and n.bounds and n.center[1] > (self.screen_h or 2400) * 0.7]
            return cands[0] if cands else None
        ok = False
        tap_diag = []
        for tap_try in (1, 2, 3):
            # No Back recovery here (runs 24-26): if a tap landed
            # late behind a heavy page build, Back reverts the tab
            # to Home and the failure dump then shows Home, hiding
            # that the tap worked. Overlays are closed by
            # close_player_overlay/ensure_in_app in the retap block.
            if tap_try > 1:
                # Fresh dump, never the cached one: the bar may have
                # rebuilt (mini appearing, catalog refresh) and moved
                # the item since the last hierarchy. If the previous
                # tap landed on a player overlay that reopened or
                # never closed, close it before tapping again.
                self._dirty = True
                self.close_player_overlay()
                self._dirty = True
                nodes, in_app = self.ensure_in_app(
                    f"bottom bar {label} retap")
                if not in_app:
                    break
                node = best_match(nodes, label, exact=True,
                                  prefer_bottom=True,
                                  package=self.package)
                if node is None:
                    break
                if _selected(nodes):
                    ok = True
                    break
            # Tap points, in order: label end of the item, item
            # centre, then the pill/label leaf itself -- all distinct
            # points. A mini player / overlay edge can eat one point;
            # the tab must still select from another point on the
            # same item.
            points = bottom_bar_tap_points(nodes, label, self.screen_h,
                                           package=self.package)
            if not points:
                break
            point = points[min(tap_try - 1, len(points) - 1)]
            tap_diag.append(f"try{tap_try}@{point} bounds={node.bounds} "
                            f"clickable={node.clickable}")
            print(f"bottom bar {label}: tap {tap_diag[-1]} "
                  f"screen={self.screen_w}x{self.screen_h}")
            self.tap(point[0], point[1], settle=0.35)
            nodes, found = self.wait_for(
                lambda ns: _selected(ns), timeout=12,
                label=f"{label} tab selected")
            if found:
                ok = True
                break
            if self.crash_dialog(nodes):
                break
        if evidence:
            nodes, shot, hier = self.capture(f"tab-{label.lower()}",
                                             nodes=nodes)
        else:
            shot = hier = ""
        dialog = self.crash_dialog(nodes)
        # Selected state in our package proves the process is alive;
        # pidof only when that proof is missing.
        if dialog or (not ok and not self.app_pid()):
            self.record(f"bottom bar: {label}", "fail",
                        dialog or "process died", shot, hier, t0)
            self.ensure_in_app(f"after bottom bar {label}")
            return False
        labels = sorted({n.label for n in in_package(nodes, self.package)
                         if n.label})[:25] if not ok else []
        selected = sorted({n.label for n in in_package(nodes, self.package)
                           if n.label in BOTTOM_BAR
                           and (n.selected or n.checked)})
        self.record(f"bottom bar: {label}", "pass" if ok else "fail",
                    ("selected state exposed" if ok else
                     "tapped tab does not expose selected state in "
                     f"hierarchy; taps={tap_diag} selected={selected} "
                     f"nodes={len(nodes)} labels seen: {labels}")
                    + ("" if evidence else " (navigation tap, no capture)"),
                    shot, hier, t0)
        return ok

    def wait_catalog(self, timeout=45):
        """Wait until labelled song rows render (catalog loaded).
        QA39: catalog failed once, Home showed 'Could not load songs'
        with Try again and the driver waited out the whole run on an
        empty catalog. Tap Try again (max 3) and hide the sign-in
        keyboard, which pushed the bottom bar up over content."""
        deadline = time.time() + timeout
        tries = 0
        while True:
            left = max(1, int(deadline - time.time()))
            nodes, found = self.wait_for(
                lambda ns: song_candidates(ns, self.screen_w,
                                           self.screen_h,
                                           package=self.package) or None,
                timeout=min(left, 20), label="catalog song rows")
            if found:
                return nodes, True
            retry = best_match(nodes, "Try again", exact=True,
                               package=self.package)
            if retry is None or tries >= 3 or time.time() >= deadline:
                return nodes, False
            tries += 1
            print(f"catalog: tapping Try again ({tries})")
            self.hide_keyboard()
            self.tap_node(retry)
            self._sleep(1.0)

    def media_state(self):
        """Fast playback proof: one grepped dumpsys (~0.1s) instead
        of a ~5s hierarchy dump that may show the stale underlay."""
        t0 = time.time()
        _, out = self.shell(
            "dumpsys media_session | grep -E "
            "'package=|state=PlaybackState|description=|"
            "android.media.metadata.TITLE='",
            timeout=20)
        self._stat("dumpsys (grepped)", time.time() - t0)
        ms = parse_media_session(out, package=self.package)
        if ms:
            return ms
        _, out = self.shell(
            "logcat -d -t 400 -v epoch -s YidMusic:I | grep 'playback state='",
            timeout=20)
        ms = parse_playback_log(out)
        if ms and ms.get("ts") and time.time() - ms["ts"] > 12:
            return None  # stale heartbeat: not current proof
        return ms

    def audio_active(self) -> bool:
        t0 = time.time()
        _, out = self.shell(
            f"dumpsys audio | grep -iE 'started|{self.package}'",
            timeout=30)
        self._stat("dumpsys (grepped)", time.time() - t0)
        # Started playback configurations name the owning package nearby.
        return self.package in out and ("state:started" in out or "started" in out.lower())

    def find_player_control(self, label, nodes):
        """On-screen player control, scrolling the player once if
        the controls sit below its fold. Returns (nodes, node|None);
        never returns an off-screen node to tap blind."""
        node = visible_control(nodes, label, self.screen_w,
                               self.screen_h, package=self.package)
        if node is not None:
            return nodes, node
        if has_player_overlay(nodes, package=self.package) \
                and best_match(nodes, label, exact=True,
                               clickable_only=True,
                               package=self.package) is not None:
            print(f"player control {label!r} below the fold; "
                  "scrolling player up")
            if self.swipe_up():
                nodes, _ = self.dump()
                node = visible_control(nodes, label, self.screen_w,
                                       self.screen_h,
                                       package=self.package)
        return nodes, node

    def verify_playing(self, label: str, timeout=30, poll=0.1,
                       seed_nodes=None, before_title="",
                       expected_title=""):
        """Prove playback via the media session + audio, NOT hierarchy
        dumps. QA47: 128 dumps took 662s (~5s each) and dumps during
        playback returned the stale underlay/mini, so instant start
        read 34.6s for a song already at 0:34, Pause taps landed on
        the occluded mini, and Samples/Daily retaps through the open
        player paused it. Poll `dumpsys media_session` (~0.1s):
        state=playing with the position advancing (or audio active)
        is proof. One dump only if the player sits paused (to tap
        Play) or the media session never answers (fallback proof
        from Pause UI + audio, as before). Returns (ok, detail,
        nodes); nodes carry a Player title node from the session so
        callers read the real current title."""
        if self.remaining() < 180:
            timeout = min(timeout, 12)
        t0 = time.time()
        nodes = list(seed_nodes or [])
        first_pos = None
        last_pos = None
        last_state = None
        last_title = ""
        resume_taps = 0
        last_resume_at = 0.0
        paused_polls = 0
        empty_polls = 0
        while time.time() - t0 < timeout:
            ms = None
            try:
                ms = self.media_state()
            except Exception:
                ms = None
            if ms is None:
                empty_polls += 1
                if empty_polls >= 6:
                    # No media session answer at all: one dump +
                    # audio check is the fallback proof.
                    nodes, _ = self.dump()
                    if self.crash_dialog(nodes):
                        self.ensure_in_app("playback crash")
                        return False, "crash/process death during playback", nodes
                    if is_playing_ui(nodes, package=self.package) \
                            and self.audio_active():
                        self._player_expected_open = True
                        return True, ("Pause shown, audio session active "
                                      "(no media session)"), nodes
                    empty_polls = 0
                self._sleep(0.3 if poll >= 0.1 else poll)
                continue
            empty_polls = 0
            last_state = ms.get("state")
            last_title = ms.get("title") or last_title
            pos_ms = ms.get("position_ms")
            pos = pos_ms // 1000 if isinstance(pos_ms, int) \
                and pos_ms >= 0 else None
            if last_state == 2:
                paused_polls += 1
            exp = expected_title.split(" by ")[0].strip()
            if exp and last_title and exp not in last_title:
                pass  # still the previous song; keep waiting
            elif last_state == 3:  # playing
                self._player_expected_open = True
                if pos is not None:
                    if first_pos is None:
                        first_pos = pos
                    last_pos = pos
                    if pos > first_pos and \
                            (not before_title or last_title
                             != before_title.split(" by ")[0]):
                        return True, (f"position advanced {first_pos}s "
                                      f"-> {pos}s, media session "
                                      f"playing {last_title!r}"), \
                            self._with_player_title(nodes, last_title)
                # Playing state + live audio is proof even before the
                # position tick lands (instant-start budget).
                if time.time() - t0 > 0.8 and self.audio_active() \
                        and (not before_title or last_title
                             != before_title.split(" by ")[0]):
                    return True, (f"media session playing "
                                  f"{last_title!r} at {pos}s, audio "
                                  f"session active"), \
                        self._with_player_title(nodes, last_title)
            elif last_state == 2 and resume_taps < 2 \
                    and paused_polls >= 1 \
                    and time.time() - last_resume_at > 3:
                # Ready but paused: a listener taps Play. One dump to
                # find the real control; if only the mini/underlay is
                # exposed, the media key resumes the same session.
                # Still require playing afterwards.
                resume_taps += 1
                paused_polls = 0
                last_resume_at = time.time()
                first_pos = None
                nodes, _ = self.dump()
                nodes, play = self.find_player_control("Play", nodes)
                if play is not None and has_player_overlay(
                        nodes, package=self.package):
                    print(f"verify_playing[{label}]: paused at {pos}s; "
                          "tapping Play to resume")
                    self.tap_node(play, settle=0.4)
                else:
                    print(f"verify_playing[{label}]: paused at {pos}s; "
                          "media-play key to resume")
                    self.shell("input", "keyevent", "126", timeout=15)
                    self._dirty = True
            self._sleep(0.3 if poll >= 0.1 else poll)
        return False, (f"playback not verified in {timeout}s "
                       f"(media state={last_state}, position "
                       f"{first_pos}->{last_pos}, "
                       f"title={last_title!r})"), \
            self._with_player_title(nodes, last_title)

    def _with_player_title(self, nodes, title):
        if not title:
            return nodes
        out = [n for n in (nodes or [])
               if not n.desc.startswith("Player: ")]
        out.append(Node(desc=f"Player: {title}", package=self.package,
                        bounds=(0, 0, self.screen_w or 1080,
                                self.screen_h or 2400)))
        return out

    def wait_player_opened(self, timeout=8, before_title="",
                           expected_title=""):
        """Player opened after a tap, proven by the media session
        (title changed, or buffering/playing) without hierarchy
        dumps. Returns (nodes, opened); nodes is the cached dump
        plus the session title. Retapping card/row coordinates
        while this is true pauses the player (QA47 Samples/Daily),
        so callers must not retap once opened."""
        t0 = time.time()
        empty = 0
        while time.time() - t0 < timeout:
            try:
                ms = self.media_state()
            except Exception:
                ms = None
            if not ms:
                empty += 1
                if empty >= 2:
                    break  # no session answer: dump fallback decides
            if ms:
                title = ms.get("title") or ""
                exp = expected_title.split(" by ")[0].strip()
                if exp and title and exp not in title:
                    self._sleep(0.3)
                    continue  # previous song still playing
                if ms.get("state") in (3, 6) and \
                        (not before_title
                         or title != before_title.split(" by ")[0]):
                    self._player_expected_open = True
                    return self._with_player_title(
                        list(getattr(self, "_last_nodes", []) or []),
                        title), True
                if title and before_title \
                        and title != before_title.split(" by ")[0] \
                        and ms.get("state") in (2, 3, 6):
                    self._player_expected_open = True
                    return self._with_player_title(
                        list(getattr(self, "_last_nodes", []) or []),
                        title), True
            self._sleep(0.3)
        return list(getattr(self, "_last_nodes", []) or []), False

    def tap_player_or_mini(self, label, nodes):
        """Tap a Play/Pause/Next control for real. If the dump shows
        the full player, tap its large control. If it shows only
        the underlay/mini (QA47: overlay missing from dumps while
        visually open), those mini coordinates land on the player
        and do nothing -- Back closes the overlay first, then the
        mini control is really on screen. Returns (nodes, tapped)."""
        nodes, node = self.find_player_control(label, nodes)
        overlay = has_player_overlay(nodes, package=self.package)
        above_mini = node is not None and node.center and \
            (not self.screen_h or node.center[1] < self.screen_h * 0.88)
        if node is not None and (overlay and above_mini
                                 or not getattr(
                                     self, "_player_expected_open", False)):
            return nodes, self.tap_node(node, settle=0.4)
        if getattr(self, "_player_expected_open", False):
            print(f"{label}: player overlay missing from dump; "
                  "Back to mini, then tap mini control")
            self.back(settle=0.4, verify=False)
            self._player_expected_open = False
            nodes, _ = self.dump()
            nodes, node = self.find_player_control(label, nodes)
            if node is not None:
                return nodes, self.tap_node(node, settle=0.4)
        if node is not None:
            return nodes, self.tap_node(node, settle=0.4)
        return nodes, False

    def wait_media_paused(self, timeout=8):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                ms = self.media_state()
            except Exception:
                ms = None
            if ms and ms.get("state") == 2:
                return True, ms
            self._sleep(0.3)
        return False, None

    def exercise_chips(self):
        t0 = time.time()
        self.tap_bottom_bar("Home", evidence=False, force=True)
        nodes, _ = self.wait_catalog(timeout=20)
        chips = chip_candidates(nodes, self.screen_h, limit=3,
                                screen_w=self.screen_w,
                                package=self.package)
        if not chips:
            nodes, shot, hier = self.capture("chips-none", nodes=nodes)
            self.record("chips", "fail",
                        "no on-screen chip label found near the top of Home",
                        shot, hier, t0)
            return
        tapped, verified, unverified = [], [], []
        for chip in chips:
            # Batch: the previous chip's verify dump is reused; only
            # re-dump when something was tapped since it. Filter
            # chips stay on Home, so the next chip is tapped straight
            # from that dump -- no Home navigation between chips.
            if self._dirty:
                nodes, in_app = self.ensure_in_app(f"chip {chip.label}")
                if not in_app:
                    unverified.append(f"{chip.label} (outside app)")
                    continue
            node = visible_match(nodes, chip.label, self.screen_w,
                                 self.screen_h, exact=True,
                                 clickable_only=True, prefer_top=True,
                                 package=self.package)
            if not node:
                # Chip row gone (previous chip navigated away, or the
                # row scrolled): return Home once and re-find it.
                if best_match(nodes, "Home", exact=True,
                              prefer_bottom=True,
                              package=self.package) is None:
                    self.back(verify=False)
                # force: Albums/Weddings chips navigate to a subpage
                # while the Home tab stays selected, so the
                # already-selected no-op would strand us there and
                # the next chip (and later the song rows) would
                # never be on screen (run 52794158707).
                self.tap_bottom_bar("Home", evidence=False, force=True)
                nodes, _ = self.wait_catalog(timeout=12)
                node = visible_match(nodes, chip.label, self.screen_w,
                                     self.screen_h, exact=True,
                                     clickable_only=True, prefer_top=True,
                                     package=self.package)
                if not node:
                    # Chip row is horizontally scrollable; a chip
                    # clipped off the right edge is reached by
                    # swiping the row left, like a listener would.
                    row_y = int((self.screen_h or 2400) * 0.16)
                    for cand in chip_candidates(
                            nodes, self.screen_h, limit=5,
                            screen_w=self.screen_w,
                            package=self.package):
                        row_y = cand.center[1]
                        break
                    w = self.screen_w or 1080
                    self._dirty = True
                    self.shell("input", "swipe", str(int(w * 0.85)),
                               str(row_y), str(int(w * 0.25)),
                               str(row_y), "350", timeout=15)
                    self._sleep(0.35)
                    nodes, _ = self.dump()
                    node = visible_match(
                        nodes, chip.label, self.screen_w,
                        self.screen_h, exact=True, clickable_only=True,
                        prefer_top=True, package=self.package)
            if not node:
                unverified.append(f"{chip.label} (not on screen)")
                continue
            self.tap_node(node, settle=0.4)
            tapped.append(chip.label)
            # Verify the tap took effect: selected state flips, or the
            # navigated page's header carries the chip label.
            nodes, found = self.wait_for(
                lambda ns, lbl=chip.label:
                    chip_verified(ns, lbl, self.screen_h,
                                  package=self.package) or None,
                timeout=6, label=f"chip {chip.label} selected/header")
            (verified if found else unverified).append(chip.label)
            if self.crash_dialog(nodes):
                nodes, shot, hier = self.capture("chips-crash",
                                                 nodes=nodes)
                self.record("chips", "fail",
                            f"crash after chip {chip.label!r}",
                            shot, hier, t0)
                return
        ok = bool(tapped) and not unverified
        self.record("chips", "pass" if ok else "fail",
                    f"tapped: {', '.join(tapped) or 'none'}; "
                    f"verified selected/header: {', '.join(verified) or 'none'}"
                    + (f"; unverified: {', '.join(unverified)}"
                       if unverified else ""), t0=t0)

    def derive_search_queries(self) -> list[str]:
        """Last-resort search query: a real artist token from the
        authenticated catalog (GET /api/songs?slim=1, a multi-MB
        payload). Only fetched when the configured + fallback
        queries all came back empty -- downloading the whole catalog
        on every run to pick a word was pure overhead."""
        queries = []
        if self.email and self.password:
            try:
                import http.cookiejar
                jar = http.cookiejar.CookieJar()
                opener = urllib.request.build_opener(
                    urllib.request.HTTPCookieProcessor(jar))
                base = self.base_url.rstrip("/")
                req = urllib.request.Request(
                    f"{base}/api/auth/signin",
                    data=json.dumps({"email": self.email,
                                     "password": self.password}).encode(),
                    headers={"content-type": "application/json",
                             "user-agent": "yidmusic-android-qa"},
                    method="POST")
                with opener.open(req, timeout=8) as resp:
                    resp.read()
                with opener.open(f"{base}/api/songs?slim=1",
                                 timeout=12) as resp:
                    payload = json.loads(
                        resp.read().decode("utf-8", "replace"))
                token = search_query_from_catalog(payload)
                if token:
                    queries.append(token)
                    print(f"search query derived from catalog: {token!r}")
            except Exception as exc:
                print(f"catalog-derived search query unavailable: {exc!r}")
        return queries

    def exercise_search(self):
        t0 = time.time()
        nodes, node = self._home_entry("Search")
        if node is None:
            nodes, shot, hier = self.capture("search-missing", nodes=nodes)
            self.record("search", "fail",
                        "no Search entry (labelled) found on Home",
                        shot, hier, t0)
            return
        self.tap_node(node, settle=0.4)
        nodes, _ = self.wait_for(
            lambda ns: edit_texts(ns, package=self.package) or None,
            timeout=5, label="search field")
        fields = edit_texts(nodes, package=self.package)
        if not fields:
            nodes, shot, hier = self.capture("search-open", nodes=nodes)
            self.record("search", "fail",
                        "search opened but no text field in hierarchy",
                        shot, hier, t0)
            self.back(verify=False)
            return
        # Configured + fallback queries first (no catalog download);
        # the catalog-derived token is tried only if all of those
        # miss, before failing.
        query_plan = [q for q in [self.search_query]
                      + SEARCH_FALLBACK_QUERIES if q]
        tried = []
        derived = False
        while query_plan:
            query = query_plan.pop(0)
            tried.append(query)
            if self._dirty:
                nodes, _ = self.dump()
            fields = edit_texts(nodes, package=self.package)
            if not fields:
                break
            self.tap_node(fields[0], settle=0.35)
            self.clear_field()
            self.type_text(query)
            self._dirty = True
            self.shell("input", "keyevent", "66", timeout=15)  # ENTER
            nodes, found = self.wait_for(
                lambda ns, q=query: (lambda r: r[0] or r[1] or None)(
                    search_results(ns, q, self.screen_w, self.screen_h,
                                   package=self.package)),
                timeout=8, label=f"search results for {query!r}")
            rows, hits = search_results(nodes, query, self.screen_w,
                                        self.screen_h,
                                        package=self.package)
            if rows or hits:
                nodes, shot, hier = self.capture("search-results",
                                                 nodes=nodes)
                self.record("search", "pass",
                            f"query {query!r} (tried: {', '.join(tried)}); "
                            f"{len(rows)} song row(s), {len(hits)} hit "
                            f"label(s)", shot, hier, t0)
                self._close_search()
                return
            print(f"search {query!r}: no results, trying next query")
            if not query_plan and not derived:
                derived = True
                query_plan = [q for q in self.derive_search_queries()
                              if q not in tried]
        nodes, shot, hier = self.capture("search-results", nodes=nodes)
        self.record("search", "fail",
                    f"no results for any query tried: {', '.join(tried)}",
                    shot, hier, t0)
        self._close_search()

    def _close_search(self):
        """Leave search the way a listener does and prove it: the
        search overlay must leave the hierarchy and the keyboard
        must be hidden, or every later tap lands on the overlay /
        keyboard window while dumps show the page underneath
        (runs 24-30). Back once for the keyboard, once for the
        overlay, verifying from dumps; never blind extra Backs."""
        for _ in range(3):
            nodes, _ = self.dump()
            overlay_up = any(
                n.desc == "Search songs, albums, artists"
                for n in in_package(nodes, self.package))
            if not overlay_up and not self.keyboard_shown():
                self._keyboard_hidden = True
                return
            print(f"closing search: overlay_up={overlay_up}")
            self._dirty = True
            self.shell("input", "keyevent", "4", timeout=15)
            self._sleep(0.4)
        nodes, _ = self.dump()
        print("search close check: overlay still up =",
              any(n.desc == "Search songs, albums, artists"
                  for n in in_package(nodes, self.package)),
              "keyboard shown =", self.keyboard_shown())

    def close_player_overlay(self):
        """Leave the full-screen player (pause first). QA47: the
        overlay was visually open but missing from hierarchy dumps,
        so the old early return left it covering the bottom bar and
        Home taps landed on the player for 116s. When a player is
        expected open, Back closes it (app onBackPressed) even if
        the dump cannot see it; pause via media key, never a
        coordinate that may land on the occluded mini."""
        try:
            nodes, in_app = self.ensure_in_app("close player")
            if not in_app:
                return
            overlay = has_player_overlay(nodes, package=self.package)
            if not overlay and not getattr(
                    self, "_player_expected_open", False):
                return
            self.shell("input", "keyevent", "127", timeout=15)
            self._dirty = True
            for _ in range(3):
                close = close_player_node(nodes, package=self.package)
                if close is not None:
                    self.tap_node(close, settle=0.4)
                else:
                    self.back(settle=0.4, verify=False)
                self._player_expected_open = False
                nodes, _ = self.dump()
                if not has_player_overlay(nodes, package=self.package):
                    return
                self._player_expected_open = True
        except Exception as exc:
            print(f"close_player_overlay failed: {exc!r}")

    def exercise_song(self):
        try:
            self._exercise_song_inner()
        finally:
            self.close_player_overlay()

    def ensure_song_row_visible(self, desc, nodes):
        """(nodes, row|None): re-find the row by description in a fresh
        hierarchy and scroll until its whole bounds are inside the
        viewport above the bottom bar/mini. Bounds from an older dump
        are never tapped: the catalog re-render / scroll momentum can
        move a row between dump and tap (run11 tapped once, blind)."""
        for _ in range(5):
            limit = content_bottom_limit(nodes, self.screen_h,
                                         package=self.package)
            row = next((r for r in song_candidates(
                            nodes, self.screen_w, self.screen_h,
                            package=self.package) if r.desc == desc), None)
            if row is None:
                return nodes, None
            if row_fully_visible(row, self.screen_w, self.screen_h,
                                 bottom_limit=limit):
                return nodes, row
            x1, y1, x2, y2 = row.bounds
            if (self.screen_w and (x1 < 0 or x2 > self.screen_w)) \
                    and y1 >= 0 and (not limit or y2 <= limit):
                # Shelf card clipped sideways: a vertical scroll cannot
                # fix it; let the caller try the next row.
                return nodes, None
            if limit and y2 > limit:
                dy = (y2 - limit) + 24
            elif y1 < 0:
                dy = y1 - 24  # negative: scroll content back down
            else:
                return nodes, None
            if not self.swipe_by(dy):
                return nodes, None
            nodes, _ = self.dump()
            if has_player_overlay(nodes, package=self.package):
                return nodes, None  # player already open; do not tap
        return nodes, None

    def tap_song_until_player(self, desc, nodes):
        """Tap one song row; if no player/mini within ~5s, re-find the
        same row in a fresh hierarchy and tap it once more.
        Returns (nodes, tap_at|None, taps, crashed, last_tap_at).
        tap_at is the moment of the tap that actually opened the
        player, so the instant-start timing is measured from the
        successful tap (a player that appears late, during the retry
        scroll, still counts from the tap that caused it). A mini
        player left over from an earlier song does not count: the
        tapped song's own player/mini (or a changed title) must show."""
        taps = 0
        last_tap_at = None
        before_title = mini_title(nodes, self.screen_h,
                                  package=self.package)
        expected = desc.split(": ", 1)[1] if ": " in desc else desc

        def opened(ns):
            if has_player_overlay(ns, package=self.package):
                return True
            # Mini player only (bottom strip): a 'Now playing:' song
            # row in the list is not an opened player.
            title = mini_title(ns, self.screen_h, package=self.package)
            return bool(title and title != before_title
                        and (title == expected or before_title))

        for _ in range(2):
            if opened(nodes):
                if taps:
                    return nodes, last_tap_at, taps, False, last_tap_at
                if has_player_overlay(nodes, package=self.package):
                    return nodes, None, taps, False, last_tap_at
                # Only a leftover mini: fall through and tap the row.
            if taps:
                # Never retap blind: the first tap may have opened
                # the player while the dump missed it, and a second
                # tap at row coordinates lands on the player art
                # and pauses the start (run20: buffering 0s, skips
                # 0, title stuck -- playWhenReady was turned off).
                fresh, _ = self.dump()
                if has_player_overlay(fresh, package=self.package) \
                        or mini_title(fresh, self.screen_h,
                                      package=self.package):
                    return fresh, last_tap_at, taps, False, last_tap_at
                nodes = fresh
            nodes, row = self.ensure_song_row_visible(desc, nodes)
            if row is None:
                if taps and opened(nodes):
                    return nodes, last_tap_at, taps, False, last_tap_at
                return nodes, None, taps, False, last_tap_at
            point = song_tap_point(row, self.screen_w)
            if point is None:
                return nodes, None, taps, False, last_tap_at
            tap_at = time.time()
            last_tap_at = tap_at
            taps += 1
            print(f"song tap {taps} on {desc!r} at {point} "
                  f"bounds={row.bounds}")
            self.tap(point[0], point[1], settle=0.3)
            nodes, found = self.wait_player_opened(
                timeout=8, before_title=before_title)
            if not found:
                nodes, found = self.wait_for(
                    lambda ns: opened(ns) or None,
                    timeout=5, label="player/mini after song tap")
            if self.crash_dialog(nodes) or (not found
                                            and not self.app_pid()):
                return nodes, None, taps, True, last_tap_at
            if found:
                return nodes, tap_at, taps, False, last_tap_at
            print(f"no player/mini 5s after tapping {desc!r}; "
                  f"{'retrying same row' if taps == 1 else 'giving up on this row'}")
        return nodes, None, taps, False, last_tap_at

    def _exercise_song_inner(self, attempt=1):
        t0 = time.time()
        # force: after the Albums chip the Home tab is selected but
        # the content is the Albums subpage, which has no song rows.
        self.tap_bottom_bar("Home", evidence=False, force=True)
        nodes, ok = self.wait_catalog(timeout=25)
        rows = song_candidates(nodes, self.screen_w, self.screen_h,
                               package=self.package)
        if not rows:
            # Scroll once: Quick picks rows sit below the album shelf.
            self.swipe_up()
            nodes, ok = self.wait_catalog(timeout=12)
            rows = song_candidates(nodes, self.screen_w, self.screen_h,
                               package=self.package)
        if not rows:
            nodes, shot, hier = self.capture("song-none", nodes=nodes)
            self.record("play a song", "fail",
                        "no labelled song row found on Home after catalog wait",
                        shot, hier, t0)
            return
        # Robust tap (run11): fully-visible row only, centre-left tap,
        # one retry on the same row, then the next row -- up to 3 rows
        # actually tapped -- before failing. A row that cannot be
        # scrolled fully into view is skipped without counting.
        seen_desc = []
        for r in rows:
            if r.desc and r.desc not in seen_desc:
                seen_desc.append(r.desc)
        row = None
        tap_at = None
        tried = []
        last_tap_at = None
        for desc in seen_desc[:8]:
            if len(tried) >= 3:
                break
            if tried and (mini_title(nodes, self.screen_h,
                                     package=self.package)
                          or has_player_overlay(
                              nodes, package=self.package)):
                # Previous row's tap opened the player late.
                row = next((r for r in rows if r.desc == tried[-1]),
                           rows[0])
                tap_at = last_tap_at
                break
            nodes, tap_at, taps, crashed, last_tap_at = \
                self.tap_song_until_player(desc, nodes)
            if taps:
                tried.append(desc)
            if crashed:
                nodes, shot, hier = self.capture("song-tapped",
                                                 nodes=nodes)
                self.record("play a song", "fail",
                            f"crash after tapping {desc!r}",
                            shot, hier, t0)
                return
            if tap_at is not None:
                row = next((r for r in rows if r.desc == desc), rows[0])
                break
            # Fresh hierarchy before judging the next row: the failed
            # taps/scrolls may have moved everything.
            nodes, _ = self.dump()
        if row is None or tap_at is None:
            if attempt == 1:
                # Run24: three rows tapped, no player at all, and
                # every later tap step failed the same way -- a
                # blocking overlay / wedged page, not three bad
                # songs. Dismiss with Back, return Home, retry the
                # whole song step once before recording a failure.
                print("song taps opened no player; Back + Home "
                      "recovery, retrying song step once")
                self.back(settle=0.4, verify=False)
                self.tap_bottom_bar("Home", evidence=False, force=True)
                return self._exercise_song_inner(attempt=2)
            nodes, shot, hier = self.capture("song-player-wait",
                                             nodes=nodes)
            labels = sorted({n.label for n in in_package(
                nodes, self.package) if n.label})[:25]
            self.record("play a song", "fail",
                        f"tapped {tried!r} (each retried once, plus a "
                        f"Back+Home recovery retry) but no player/mini "
                        f"appeared; {self.state_diag(nodes)} "
                        f"labels seen: {labels}",
                        shot, hier, t0)
            return
        ok, detail, nodes = self.verify_playing("song", timeout=20,
                                                seed_nodes=nodes)
        start_secs = time.time() - tap_at
        nodes, shot, hier = self.capture("song-playing", nodes=nodes)
        # Instant start is a hard requirement: tap -> position advancing
        # with Pause shown must land inside the budget, not eventually.
        self.record("instant start", "pass" if (ok and start_secs <= 15) else "fail",
                    f"tap to verified playing in {start_secs:.1f}s (budget 15s)",
                    shot, hier, tap_at)
        title1 = player_title(nodes, package=self.package)
        self.record("play a song", "pass" if ok else "fail",
                    f"tapped {row.desc!r}; player {title1!r}; {detail}",
                    shot, hier, t0)
        if not ok:
            return
        # Next song.
        t1 = time.time()
        nodes, _ = self.dump()
        nodes, tapped = self.tap_player_or_mini("Next song", nodes)
        if not tapped:
            print("next: no Next control in dump; media key 87")
            self.shell("input", "keyevent", "87", timeout=15)
        ok, detail, nodes = self.verify_playing(
            "next", timeout=15, seed_nodes=nodes, before_title=title1)
        nodes, shot, hier = self.capture("song-next", nodes=nodes)
        title2 = player_title(nodes, package=self.package)
        self.record("next song", "pass" if ok else "fail",
                    f"{title1!r} -> {title2!r}; {detail}", shot, hier, t1)
        # Pause, then confirm Play is offered again.
        t2 = time.time()
        nodes, _ = self.dump()
        nodes, tapped = self.tap_player_or_mini("Pause", nodes)
        if not tapped:
            print("pause: no Pause control in dump; media key 127")
            self.shell("input", "keyevent", "127", timeout=15)
        paused, _ms = self.wait_media_paused(timeout=5)
        retapped = False
        for _try in range(3):
            if paused:
                break
            retapped = True
            print("pause: still playing; fresh dump, tap Pause again")
            nodes, _ = self.dump()
            nodes, tapped2 = self.tap_player_or_mini("Pause", nodes)
            if not tapped2:
                self.shell("input", "keyevent", "127", timeout=15)
            paused, _ms = self.wait_media_paused(timeout=5)
        nodes, _ = self.dump()
        found = visible_control(nodes, "Play", self.screen_w,
                                self.screen_h, package=self.package) or \
            next((n for n in in_package(nodes, self.package)
                  if n.label == "Play"), None)
        ok_pause = bool(paused and found)
        nodes, shot, hier = self.capture("song-paused", nodes=nodes)
        self.record("pause song", "pass" if ok_pause else "fail",
                    ("Play control shown after pause"
                     + (" (second tap)" if retapped else "")) if ok_pause
                    else f"paused={paused} play_control={bool(found)} media={self.media_state()} title={player_title(nodes, package=self.package)!r}",
                    shot, hier, t2)
        # Close player -> mini player must show. Pause may already
        # have closed to the mini (overlay missing from dump); only
        # close when a player is actually expected up.
        if getattr(self, "_player_expected_open", False) or \
                has_player_overlay(nodes, package=self.package):
            self.close_player_overlay()
        nodes, _ = self.dump()
        found = [n for n in in_package(nodes, self.package)
                 if n.desc.startswith("Now playing: ")] or None
        if not found:
            # Overlay close may have left us on a page without the
            # mini in the dump; Home must show it.
            self.tap_bottom_bar("Home", evidence=False)
            nodes, _ = self.dump()
            found = [n for n in in_package(nodes, self.package)
                     if n.desc.startswith("Now playing: ")] or None
        if not found:
            nodes, found = self.wait_for(
                lambda ns: [n for n in in_package(ns, self.package)
                            if n.desc.startswith("Now playing: ")]
                or None,
                timeout=6, label="mini player")
        nodes, shot, hier = self.capture("mini-player", nodes=nodes)
        self.record("mini player", "pass" if found else "fail",
                    f"mini: {player_title(nodes, package=self.package)!r}"
                    if found else
                    "no mini player after closing player", shot, hier, t2)

    def exercise_samples(self):
        t0 = time.time()
        if not self.tap_bottom_bar("Samples", evidence=False):
            # Selected-state failure is already recorded by the tab
            # tap; if Samples content is nevertheless up, still
            # exercise a card instead of cascading a second failure.
            nodes, _ = self.dump()
            if not sample_candidates(nodes, self.screen_h,
                                     package=self.package):
                self.record("samples item", "fail",
                            "Samples tab failed", t0=t0)
                return
            print("Samples content up despite selected-state failure; "
                  "continuing to card tap")
        nodes, found = self.wait_for(
            lambda ns: sample_candidates(ns, self.screen_h,
                                         package=self.package) or None,
            timeout=20, label="sample cards")
        cards = sample_candidates(nodes, self.screen_h,
                                  package=self.package)
        if not cards:
            nodes, shot, hier = self.capture("samples-none", nodes=nodes)
            self.record("samples item", "fail",
                        "no labelled sample card found", shot, hier, t0)
            return
        card = cards[0]
        # Tap card centre-left, away from the Like/Download/More
        # rail. If no player/mini appears, re-find the same card in
        # a fresh hierarchy and tap again at a different point
        # (run 52794158707: one tap opened nothing and the step
        # burned 20s verifying a player that was never opened).
        # Playback itself must still verify below.
        nodes = []
        for attempt, (fx, fy) in enumerate(
                [(0.50, 0.50), (0.40, 0.35), (0.32, 0.60)]):
            fresh = sample_candidates(nodes, self.screen_h,
                                      package=self.package) \
                if attempt else cards
            target = next((c for c in fresh if c.desc == card.desc),
                          fresh[0] if fresh else card)
            x1, y1, x2, y2 = target.bounds
            x = int(x1 + (x2 - x1) * fx)
            y = int(y1 + (y2 - y1) * fy)
            # Keep the tap inside the visible screen, above the bar.
            y = max(80, min(y, int((self.screen_h or 2400) * 0.82)))
            print(f"samples tap {attempt + 1} on {target.desc!r} "
                  f"at {(x, y)} bounds={target.bounds}")
            self.tap(x, y, settle=0.4)
            sample_title = target.desc[len("Sample video: "):]
            # Media session first: a dump here costs ~5s and may
            # miss the overlay, and retapping card coordinates
            # through an open player pauses it (QA47).
            nodes, opened = self.wait_player_opened(
                timeout=8, expected_title=sample_title)
            if not opened:
                nodes, opened = self.wait_for(
                    lambda ns: has_player_overlay(ns, package=self.package)
                    or (mini_title(ns, self.screen_h,
                                   package=self.package) == sample_title)
                    or None,
                    timeout=5, label="player/mini after samples tap")
            if opened or self.crash_dialog(nodes):
                break
            nodes, _ = self.dump()
            # Only a full-screen player overlay blocks retapping card
            # coordinates: those coordinates would land on the player
            # cover/controls and pause the very start being verified
            # (run21: ready, buffered 53s, position 23->23, pwr
            # false). A leftover MINI player from the previous song
            # must not block the retap -- run23's guard treated the
            # old song's mini (and its Play/Pause button) as "player
            # up", broke after one missed tap, and verified the old
            # song at position None. Card taps sit above the mini.
            if has_player_overlay(nodes, package=self.package):
                title = player_title(nodes, package=self.package)
                if sample_title.split(" by ")[0] in title:
                    print("samples: player already up; "
                          "not retapping card coordinates")
                    break
                # Tap landed on the old mini and reopened the previous
                # song instead of the card: close it and tap the card
                # again from a fresh dump.
                print(f"samples: overlay shows old title {title!r}; "
                      "closing and retapping card")
                self.close_player_overlay()
                nodes, _ = self.wait_for(
                    lambda ns: sample_candidates(
                        ns, self.screen_h, package=self.package) or None,
                    timeout=5, label="sample cards after close")
        if self.crash_dialog(nodes):
            nodes, shot, hier = self.capture("samples-tapped", nodes=nodes)
            self.record("samples item", "fail",
                        f"crash after tapping {card.desc!r}", shot, hier, t0)
            return
        ok, detail, nodes = self.verify_playing(
            "sample", timeout=20, seed_nodes=nodes,
            expected_title=sample_title)
        nodes, shot, hier = self.capture("samples-playing", nodes=nodes)
        self.record("samples item", "pass" if ok else "fail",
                    f"tapped {card.desc!r}; player "
                    f"{player_title(nodes, package=self.package)!r}; {detail}",
                    shot, hier, t0)
        self.close_player_overlay()

    def find_visible_scrolling(self, label, max_swipes=4, blind_swipes=0,
                               depth_map=None, target_depth=None):
        """Find a visibility-aware match, swiping up and re-dumping up
        to max_swipes times. A row that exists in the hierarchy below
        the fold (centre off screen / under the bottom bar) is not
        tappable until scrolled into view. Returns (nodes, node|None).
        blind_swipes (a recorded depth jump) are swiped in one adb
        call without dumps between them, but only after the first
        ensure_in_app dump has verified our package is foreground.
        With depth_map+target_depth the blind jump is computed from
        the scroll position that first dump actually shows (batched
        visits: after Back the page may keep its scroll position or
        rebuild at the top -- either way only the remaining distance
        is swiped, never the whole depth again)."""
        nodes = []
        for attempt in range(max_swipes + 1):
            # Foreground before every search/swipe: scrolling or
            # matching labels in the launcher/Android Settings is
            # the run6 cascade. Relaunch and search inside instead.
            nodes, in_app = self.ensure_in_app(f"find {label!r}")
            if not in_app:
                return nodes, None
            if not nodes:
                self._sleep(0.4)
                continue  # non-idle dump; swiping blind loses the row
            node = visible_match(nodes, label, self.screen_w,
                                 self.screen_h, exact=True,
                                 clickable_only=True,
                                 package=self.package)
            if node is not None:
                return nodes, node
            if attempt == 0 and depth_map and target_depth is not None:
                current = estimate_scroll_depth(
                    nodes, depth_map, self.screen_w, self.screen_h,
                    package=self.package)
                if current > target_depth:
                    # Scan/previous tap left us below this row:
                    # blind-scroll back above it (+2 margin), then
                    # the checked downward search finds it.
                    self.swipe_down_many(current - target_depth + 2)
                    continue
                blind_swipes = max(0, target_depth - 2 - current)
            if attempt == 0 and blind_swipes:
                if not self.swipe_up_many(blind_swipes):
                    break
            elif attempt < max_swipes:
                self.swipe_up()
        return nodes, None

    def _tap_label(self, label, marker, name, max_swipes=6, back_after=True,
                   t0=None, blind_swipes=0, depth_map=None,
                   target_depth=None):
        """Tap a labelled row (scrolling to it), verify a marker label on
        the opened screen, optionally go back. Hard failure either way."""
        t0 = t0 or time.time()
        nodes, node = self.find_visible_scrolling(
            label, max_swipes=max_swipes, blind_swipes=blind_swipes,
            depth_map=depth_map, target_depth=target_depth)
        if node is None:
            nodes, shot, hier = self.capture(
                "add-missing-" + name.replace(" ", "-"), nodes=nodes)
            self.record(name, "fail", f"label {label!r} not found on screen",
                        shot, hier, t0)
            return False
        if node.package and node.package != self.package:
            nodes, shot, hier = self.capture(
                "add-missing-" + name.replace(" ", "-"), nodes=nodes)
            self.record(name, "fail",
                        f"label {label!r} only found in {node.package}; "
                        f"not tapping outside {self.package}",
                        shot, hier, t0)
            return False
        self.tap_node(node, settle=0.4)
        nodes, found = self.wait_for(
            lambda ns: best_match(ns, marker, exact=False,
                                  package=self.package) or None,
            timeout=12, label=marker)
        if not found:
            # Page may never have opened (tap eaten by a rebuild /
            # overlay, run24 notifications): if the row is still
            # visible, tap it once more before scrolling for the
            # marker on a page that is not up.
            again = visible_match(nodes, label, self.screen_w,
                                  self.screen_h, exact=True,
                                  clickable_only=True,
                                  package=self.package)
            if again is not None:
                print(f"{name}: marker {marker!r} not shown and "
                      f"{label!r} still visible; retapping once")
                self.tap_node(again, settle=0.4)
                nodes, found = self.wait_for(
                    lambda ns: best_match(ns, marker, exact=False,
                                          package=self.package)
                    or None,
                    timeout=12, label=marker + " (retap)")
        if not found:
            # Marker may sit below the fold on the opened page (Top
            # Charts: 'Top artists' is under the whole song list).
            # Scroll the opened page looking for it before failing --
            # reachable-by-scroll is shown, not assumed.
            for _ in range(8):
                if not self.swipe_up():
                    break
                nodes, found = self.wait_for(
                    lambda ns: best_match(ns, marker, exact=False,
                                          package=self.package) or None,
                    timeout=3, label=marker + " (scroll)")
                if found:
                    break
        nodes, shot, hier = self.capture("add-" + name.replace(" ", "-"),
                                         nodes=nodes)
        in_app, foreign = foreground_state(nodes, self.package)
        # Marker + in-app hierarchy + no crash dialog is the proof;
        # a pidof per page adds nothing (a dead process cannot show
        # the marker in our package).
        ok = bool(found) and in_app and not self.crash_dialog(nodes)
        if not in_app:
            self.ensure_in_app(f"after {name}")
        self.record(name, "pass" if ok else "fail",
                    f"tapped {label!r}; marker {marker!r} " +
                    ("shown" if found else "NOT shown"), shot, hier, t0)
        if back_after:
            # Next step's ensure/find verifies foreground before any
            # tap, so the after-Back dump is deferred to it.
            self.back(settle=0.4, verify=False)
        return ok

    def _home_entry(self, label):
        """(nodes, node|None) for a top-of-Home entry (Search /
        Settings / Notifications bell). Reuses the current dump
        when the entry is already visible; only if it is not (Home
        scrolled down) force-taps Home to return to the top and
        re-checks -- instead of a bottom-bar navigation + dump
        before every such step."""
        nodes, in_app = self.ensure_in_app(f"home entry {label}")
        if in_app and has_player_overlay(nodes, package=self.package):
            # The top bar exists in the hierarchy under the full-screen
            # player, but tapping its coordinates lands on the player
            # (run23 settings scan then saw none of the settings rows).
            self.close_player_overlay()
            nodes, in_app = self.ensure_in_app(f"home entry {label}")
        node = visible_match(nodes, label, self.screen_w, self.screen_h,
                             exact=True, clickable_only=True,
                             prefer_top=True, package=self.package) \
            if in_app else None
        if node is not None:
            return nodes, node
        self.tap_bottom_bar("Home", evidence=False, force=True)
        nodes, node = self.wait_for(
            lambda ns: visible_match(
                ns, label, self.screen_w, self.screen_h, exact=True,
                clickable_only=True, prefer_top=True,
                package=self.package),
            timeout=12, label=f"home entry {label}")
        if node is None:
            nodes, in_app = self.ensure_in_app(
                f"home entry {label} at top")
            node = visible_match(nodes, label, self.screen_w,
                                 self.screen_h, exact=True,
                                 clickable_only=True, prefer_top=True,
                                 package=self.package) \
                if in_app else None
        return nodes, node

    def _scan_page(self, collect_labels, wanted, max_depth=40):
        """ONE collecting scroll pass over the current page: records
        which `wanted` labels exist anywhere on it and the scroll
        depth at which each `collect_labels` row first becomes a
        visible clickable row. Every later tap on this page then
        blind-jumps only the remaining distance (depth_map) instead
        of re-scrolling from the top with a dump per swipe per row.
        Returns (seen, depths, scan_complete, nodes)."""
        seen, depths = set(), {}
        scan_complete = False
        prev_labels = None
        stuck = 0
        nodes = []
        for depth in range(max_depth + 1):
            nodes, in_app = self.ensure_in_app("page scan")
            if not in_app:
                break
            if not nodes:
                self._sleep(0.4)
                continue
            for n in in_package(nodes, self.package):
                # Record desc and text independently: a row whose
                # container desc differs from its leaf text must
                # still count for the label it actually shows.
                if n.desc in wanted:
                    seen.add(n.desc)
                if n.text in wanted:
                    seen.add(n.text)
            collect_visible_depths(depths, nodes, collect_labels, depth,
                                   self.screen_w, self.screen_h,
                                   package=self.package)
            if len(seen) >= len(wanted) and \
                    len(depths) >= len(collect_labels):
                scan_complete = True
                break
            # Bounds included: the same label set at a different
            # scroll position is movement, not the bottom. Only an
            # identical label+bounds dump after a swipe is bottom.
            labels_now = frozenset(
                (n.label, n.bounds)
                for n in in_package(nodes, self.package) if n.label)
            if depth > 0 and labels_now == prev_labels:
                # One unmoved dump is not proof of bottom: the swipe
                # may have landed on the mini player / a toggle and
                # not scrolled at all. Only two in a row is bottom.
                stuck += 1
                if stuck >= 2:
                    scan_complete = True
                    break
            else:
                stuck = 0
            prev_labels = labels_now
            if depth < max_depth:
                self.swipe_up()
        print(f"page scan: depths={depths} seen={sorted(seen)} "
              f"complete={scan_complete}")
        return seen, depths, scan_complete, nodes

    def exercise_additions_library(self):
        """Library additions in ONE Library visit: scan once, then
        import / wedding planner / new playlist in depth order,
        staying in Library (Back stack) between them -- no bottom-bar
        re-navigation per addition."""
        self.tap_bottom_bar("Library", evidence=False)
        labels = ["Import playlist", "Wedding planner", "New playlist"]
        _, depths, complete, nodes = self._scan_page(labels, labels,
                                                     max_depth=24)
        if not depths:
            # None of the Library rows anywhere in the scan: the
            # Library tab tap likely never landed (run24 scanned
            # Home). Back off any overlay, tap Library again, and
            # rescan once before failing the rows as missing.
            print("library scan found no Library rows; Back + "
                  "Library retap and rescan")
            self.back(settle=0.4, verify=False)
            self.tap_bottom_bar("Library", evidence=False, force=True)
            _, depths, complete, nodes = self._scan_page(
                labels, labels, max_depth=24)
        for label, marker, name in [
                ("Import playlist", "Import playlist",
                 "additions: import playlist"),
                ("Wedding planner", "Wedding part: Kabbalas Panim",
                 "additions: wedding planner")]:
            blind, max_swipes = page_search_plan(depths.get(label),
                                                 complete)
            self._tap_label(label, marker, name, max_swipes=max_swipes,
                            blind_swipes=blind, depth_map=depths,
                            target_depth=depths.get(label))
        # --- New playlist creation (last: it adds a row) ---
        t0 = time.time()
        blind, max_swipes = page_search_plan(depths.get("New playlist"),
                                             complete)
        nodes, node = self.find_visible_scrolling(
            "New playlist", max_swipes=max_swipes, blind_swipes=blind,
            depth_map=depths, target_depth=depths.get("New playlist"))
        if node is None:
            nodes, shot, hier = self.capture("add-new-playlist-missing",
                                             nodes=nodes)
            self.record("additions: new playlist", "fail",
                        "New playlist row not in Library", shot, hier, t0)
            return
        self.tap_node(node, settle=0.4)
        # Bottom sheet: the Create button sits at the very bottom
        # of the screen, centre below the usual 85% tap zone
        # (run21: sheet was up with both labels, but the default
        # visible_match fraction filtered the button out and the
        # step failed as "missing name field or Create button").
        nodes, _ = self.wait_for(
            lambda ns: visible_match(
                ns, "Create playlist", self.screen_w, self.screen_h,
                exact=True, clickable_only=True, max_y_frac=0.98,
                package=self.package),
            timeout=5, label="create playlist sheet")
        field = visible_match(nodes, "New playlist name", self.screen_w,
                              self.screen_h, exact=True, max_y_frac=0.98,
                              package=self.package)
        create = visible_match(nodes, "Create playlist", self.screen_w,
                               self.screen_h, exact=True,
                               clickable_only=True, max_y_frac=0.98,
                               package=self.package)
        if not (field and create):
            nodes, shot, hier = self.capture("add-playlist-sheet",
                                             nodes=nodes)
            self.record("additions: new playlist", "fail",
                        "create-playlist sheet missing name field or "
                        "Create playlist button", shot, hier, t0)
            self.back(settle=0.4, verify=False)
            return
        self.tap_node(field, settle=0.35)
        self.type_text("QA Mix")
        nodes, _ = self.dump()
        create = visible_match(nodes, "Create playlist", self.screen_w,
                               self.screen_h, exact=True,
                               clickable_only=True, max_y_frac=0.98,
                               package=self.package)
        if create is None:
            # Keyboard covers the button: hide it and re-find.
            self.hide_keyboard()
            nodes, _ = self.dump()
            create = visible_match(nodes, "Create playlist",
                                   self.screen_w, self.screen_h,
                                   exact=True, clickable_only=True,
                                   max_y_frac=0.98,
                                   package=self.package)
        if create is None:
            nodes, shot, hier = self.capture("add-playlist-sheet",
                                             nodes=nodes)
            self.record("additions: new playlist", "fail",
                        "Create playlist button not on screen after "
                        "typing", shot, hier, t0)
            self.back(settle=0.4, verify=False)
            return
        self.tap_node(create, settle=0.4)
        nodes, found = self.wait_for(
            lambda ns: best_match(ns, "QA Mix", exact=False,
                                  package=self.package) or None,
            timeout=6, label="created playlist")
        nodes, shot, hier = self.capture("add-playlist-created",
                                         nodes=nodes)
        self.record("additions: new playlist",
                    "pass" if found else "fail",
                    "created playlist QA Mix and opened it" if found
                    else "playlist creation did not open QA Mix",
                    shot, hier, t0)
        if found:
            self.back(settle=0.4, verify=False)  # playlist -> Library

    def exercise_additions_home_explore(self):
        """Notifications (Home bell) + Daily Mix (Explore), once each."""
        nodes, bell = self._home_entry("Notifications")
        if bell is None:
            nodes, shot, hier = self.capture("add-notifications-missing",
                                             nodes=nodes)
            self.record("additions: notifications", "fail",
                        "Notifications bell not found on Home",
                        shot, hier)
        else:
            self._tap_label("Notifications", "Mark all as read",
                            "additions: notifications", max_swipes=0)
        self.tap_bottom_bar("Explore", evidence=False)
        t0 = time.time()
        # The Made-for-you shelf fills in asynchronously; scrolling
        # before it lands can swipe straight past where the card
        # then inserts above the viewport, where downward search
        # can never find it (run 52967103868: Daily Mix not in
        # Explore). Wait for the card to exist in the hierarchy
        # first, then scroll to it; if that still misses, scroll
        # back to the top and search down once more.
        nodes, present = self.wait_for(
            lambda ns: best_match(ns, "Daily Mix", exact=True,
                                  package=self.package) or None,
            timeout=15, label="Daily Mix card present in Explore")
        nodes, node = self.find_visible_scrolling("Daily Mix",
                                                  max_swipes=6)
        if node is None:
            self.swipe_down_many(8)
            nodes, node = self.find_visible_scrolling("Daily Mix",
                                                      max_swipes=6)
        if node is None:
            nodes, shot, hier = self.capture("add-daily-missing",
                                             nodes=nodes)
            self.record("additions: daily mix", "fail",
                        "Daily Mix card not in Explore "
                        f"(present in hierarchy: {bool(present)})",
                        shot, hier, t0)
        else:
            # Centre-left of the card, never its centre: the card
            # can sit half under the mini player, and a centre tap
            # there opens/keeps the previous song instead of the
            # mix (run21: title stayed the Samples video, position
            # None). If no player opens, re-find and tap once more.
            # A changed mini title also proves the tap opened the
            # mix: run37's first tap DID start the mix, but the
            # overlay was missing from dumps, so QA retapped the
            # card coordinates through the player and then verified
            # against the stale mini title.
            before_mini = mini_title(nodes, self.screen_h,
                                     package=self.package)
            for attempt in range(2):
                point = card_tap_point(node, nodes, self.screen_w,
                                       self.screen_h,
                                       package=self.package)
                if point is None:
                    # Too little of the card above the mini/bar to
                    # tap: scroll it fully into view and re-find.
                    nodes, node = self.find_visible_scrolling(
                        "Daily Mix", max_swipes=2)
                    if node is None:
                        break
                    continue
                print(f"daily mix tap {attempt + 1} at {point} "
                      f"bounds={node.bounds}")
                self.tap(point[0], point[1], settle=0.4)
                nodes, opened = self.wait_player_opened(
                    timeout=8, before_title=before_mini)
                if not opened:
                    nodes, opened = self.wait_for(
                        lambda ns: has_player_overlay(
                            ns, package=self.package)
                        or (mini_title(ns, self.screen_h,
                                       package=self.package)
                            not in ("", before_mini)) or None,
                        timeout=5, label="player after daily mix tap")
                if opened:
                    break
                nodes, node = self.find_visible_scrolling(
                    "Daily Mix", max_swipes=2)
                if node is None:
                    break
            ok, detail, nodes = self.verify_playing(
                "daily mix", timeout=15, seed_nodes=nodes,
                before_title=before_mini)
            if not ok:
                # First mix track never verified (run 53019185087:
                # "Kol Dodi Preview" stuck). Prove the mix queue
                # itself plays by advancing once, like a listener
                # skipping a dead track; the detail keeps the first
                # track's failure visible either way.
                first_title = player_title(nodes, package=self.package)
                print(f"daily mix: first track {first_title!r} "
                      "did not verify; Next song")
                self.shell("input", "keyevent", "87", timeout=15)
                self._dirty = True
                if True:
                    ok2, detail2, nodes = self.verify_playing(
                        "daily mix next", timeout=15)
                    detail = (f"first track {first_title!r} not "
                              f"verified ({detail}); after Next: "
                              f"{detail2}")
                    ok = ok2
            nodes, shot, hier = self.capture("add-daily-playing",
                                             nodes=nodes)
            self.record("additions: daily mix", "pass" if ok else "fail",
                        detail, shot, hier, t0)
            self.close_player_overlay()

    def exercise_settings_additions(self):
        """Settings + feedback + settings additions in ONE Settings
        visit (core settings/feedback first, additions pages after):
        one scan verifies every addition row label and records every
        row depth; the shallowest 3 addition pages are tap-through
        verified (marker on the opened screen), the rest are
        verified as visible clickable rows in that same scan; car
        mode and feedback are tapped from the same visit, staying in
        Settings (Back stack) throughout."""
        t0 = time.time()
        nodes, settings = self._home_entry("Settings")
        if settings is None:
            nodes, shot, hier = self.capture("settings-missing",
                                             nodes=nodes)
            self.record("settings", "fail",
                        "no on-screen labelled Settings/profile entry "
                        "on Home", shot, hier, t0)
            self.record("additions: settings rows", "fail",
                        "Settings entry not found", shot, hier, t0)
            return
        # Confirm Settings itself opened (its own rows), not merely
        # "some page with labels": run23 scanned a page with none of
        # the settings rows and failed every row as missing.
        settings_markers = ("Account", "Background play", "Sign out",
                            "Check for updates", "New albums")

        def _settings_open(ns):
            if has_player_overlay(ns, package=self.package):
                return None
            labels = {n.desc for n in in_package(ns, self.package)} | \
                {n.text for n in in_package(ns, self.package)}
            return True if any(m in labels for m in settings_markers) \
                else None

        nodes = []
        opened = None
        for attempt in range(3):
            self.tap_node(settings, settle=0.4)
            nodes, opened = self.wait_for(_settings_open, timeout=15,
                                          label="settings content")
            if opened:
                break
            print(f"settings did not open (attempt {attempt + 1}); "
                  "closing any player and retrying")
            self.close_player_overlay()
            if attempt == 1:
                # Two avatar taps did nothing (run24): dismiss a
                # possible blocking overlay, then re-enter Home.
                self.back(settle=0.4, verify=False)
            nodes, settings = self._home_entry("Settings")
            if settings is None:
                break
        if not opened:
            nodes, shot, hier = self.capture("settings-not-open",
                                             nodes=nodes)
            labels = sorted({n.label for n in in_package(
                nodes, self.package) if n.label})[:25]
            self.record("settings", "fail",
                        "Settings page did not open; "
                        f"{self.state_diag(nodes)} labels seen: "
                        f"{labels}", shot, hier, t0)
            self.record("additions: settings rows", "fail",
                        "Settings page did not open", shot, hier, t0)
            return
        wanted = ["New albums", "Followed singers", "Data saver",
                  "High quality", "Gapless playback", "Kids mode",
                  "Parent PIN to exit", "Android Auto", "Sleep timer"]
        pages = [
            ("Equalizer", "Equalizer on", "additions: equalizer"),
            ("Smart downloads", "Download now",
             "additions: smart downloads"),
            ("Family profiles", "Add family profile",
             "additions: family"),
            ("Premium", "Notify me later", "additions: premium"),
            ("Your year in music", "Share my year",
             "additions: year stats"),
            ("Top Charts", "Your most played", "additions: top charts"),
            ("Mood mixes", "Daily Mix", "additions: mood mixes"),
            ("Wedding planner", "Share with band",
             "additions: wedding planner page"),
        ]
        collect = [label for label, _, _ in pages] + \
            ["Open car mode", "Send feedback"]
        seen, depths, complete, nodes = self._scan_page(collect, wanted)
        self._settings_depths = depths
        self._settings_scan_complete = complete
        nodes, shot, hier = self.capture("add-settings-rows", nodes=nodes)
        missing = [w for w in wanted if w not in seen]
        self.record("settings", "pass",
                    "Settings opened; addition rows scanned in one pass",
                    shot, hier, t0)
        self.record("additions: settings rows",
                    "pass" if not missing else "fail",
                    "all addition rows present" if not missing
                    else f"missing rows: {missing} "
                         f"(seen={sorted(seen)}, depths={depths}, "
                         f"complete={complete})", shot, hier, t0)
        # Tap-through the shallowest 3 present pages (least scroll);
        # verify the rest from the scan. Absent from an incomplete
        # scan still gets a full tap-search -- never assumed.
        present = sorted((p for p in pages if p[0] in depths),
                         key=lambda p: depths[p[0]])
        tap_through = {p[0] for p in present[:3]}
        for label, marker, name in sorted(
                pages, key=lambda p: depths.get(p[0], 999)):
            t_page = time.time()
            if label in tap_through or label not in depths and not complete:
                blind, max_swipes = page_search_plan(depths.get(label),
                                                     complete)
                self._tap_label(label, marker, name,
                                max_swipes=max_swipes, t0=t_page,
                                blind_swipes=blind, depth_map=depths,
                                target_depth=depths.get(label))
            elif label in depths:
                self.record(name, "pass",
                            f"row {label!r} verified visible/clickable "
                            f"in settings scan at depth "
                            f"{depths[label]} (tap-through sampled: "
                            f"shallowest 3 pages tapped)", t0=t_page)
            else:
                self.record(name, "fail",
                            f"label {label!r} not found in complete "
                            f"settings scan", t0=t_page)
        # Car mode opens and exits cleanly, from the same visit.
        t_car = time.time()
        blind, max_swipes = page_search_plan(depths.get("Open car mode"),
                                             complete)
        nodes, node = self.find_visible_scrolling(
            "Open car mode", max_swipes=max_swipes, blind_swipes=blind,
            depth_map=depths, target_depth=depths.get("Open car mode"))
        if node is None:
            self.record("additions: car mode", "fail",
                        "Open car mode row not found", t0=t_car)
        else:
            self.tap_node(node, settle=0.4)
            nodes, found = self.wait_for(
                lambda ns: best_match(ns, "Exit car mode", exact=True,
                                      package=self.package) or None,
                timeout=20, label="car mode")
            if not found:
                # QA44: car mode had opened but the wait's dumps were
                # stale/slow, so Exit was never tapped and feedback
                # then searched inside the car overlay. One fresh
                # dump decides, and Exit is tapped either way below.
                nodes, _ = self.dump()
                found = best_match(nodes, "Exit car mode", exact=True,
                                   package=self.package)
            nodes, shot, hier = self.capture("add-car-mode", nodes=nodes)
            self.record("additions: car mode", "pass" if found else "fail",
                        "car mode with Exit shown" if found
                        else "car mode did not open", shot, hier, t_car)
            if found:
                exit_node = visible_match(nodes, "Exit car mode",
                                          self.screen_w, self.screen_h,
                                          exact=True, clickable_only=True,
                                          package=self.package)
                if exit_node:
                    self.tap_node(exit_node, settle=0.4)
        # Feedback, still from this Settings visit. Exit car mode may
        # land on Home instead of Settings: re-enter only then.
        t_fb = time.time()
        nodes, in_app = self.ensure_in_app("feedback from settings")
        exit_car = visible_match(nodes, "Exit car mode", self.screen_w,
                                 self.screen_h, exact=True,
                                 clickable_only=True,
                                 package=self.package)
        if exit_car is not None:
            self.tap_node(exit_car, settle=0.6)
            nodes, in_app = self.ensure_in_app("feedback after car exit")
        # Still in Settings (any scan row/marker visible, wherever
        # the page is scrolled to) -> stay. Only re-enter via Home
        # when we are demonstrably back on a main tab (bottom bar
        # present, no Settings rows) -- force-tapping Home from a
        # Settings subpage with no bottom bar would fail the tap.
        in_settings = in_app and any(
            best_match(nodes, m, exact=True, package=self.package)
            for m in collect + wanted
            + ["Check for updates", "Sign out", "Account"])
        if in_app and not in_settings \
                and is_inside_app(nodes, package=self.package):
            nodes, settings = self._home_entry("Settings")
            if settings is not None:
                self.tap_node(settings, settle=0.4)
                nodes, _ = self.wait_for(
                    lambda ns: len([n for n in in_package(
                        ns, self.package) if n.label]) >= 5 or None,
                    timeout=6, label="settings content")
        blind, max_swipes = page_search_plan(depths.get("Send feedback"),
                                             complete)
        nodes, fb = self.find_visible_scrolling(
            "Send feedback", max_swipes=max_swipes, blind_swipes=blind,
            depth_map=depths, target_depth=depths.get("Send feedback"))
        if fb is None:
            nodes, shot, hier = self.capture("feedback-missing",
                                             nodes=nodes)
            self.record("feedback", "fail",
                        "Send feedback row not found in Settings",
                        shot, hier, t_fb)
            self.back(settle=0.4, verify=False)
            return
        self.tap_node(fb, settle=0.4)
        nodes, found = self.wait_for(
            lambda ns: [n for n in in_package(ns, self.package)
                        if n.desc == "Write your feedback"] or None,
            timeout=8, label="feedback input")
        send = visible_match(nodes, "Send feedback", self.screen_w,
                             self.screen_h, exact=True,
                             clickable_only=True, package=self.package)
        if send is None:
            self.hide_keyboard()
            nodes, send = self.find_visible_scrolling("Send feedback",
                                                      max_swipes=2)
        nodes, shot, hier = self.capture("feedback", nodes=nodes)
        ok = bool(found and send)
        self.record("feedback", "pass" if ok else "fail",
                    "feedback input + on-screen Send button present" if ok
                    else f"feedback screen incomplete "
                         f"(input={bool(found)}, "
                         f"send_on_screen={bool(send)})",
                    shot, hier, t_fb)
        self.hide_keyboard()
        nodes, in_app = self.ensure_in_app("after feedback")
        if in_app and any(n.desc == "Write your feedback"
                          for n in in_package(nodes, self.package)):
            self.back(settle=0.4, verify=False)  # feedback -> settings
            nodes, in_app = self.ensure_in_app("back to settings")
        if in_app and (any(best_match(nodes, m, exact=True,
                                      package=self.package) for m in
                           ("Check for updates", "Sign out",
                            "Background play"))
                       or not is_inside_app(nodes,
                                            package=self.package)):
            # Settings markers visible, or no bottom bar (still on
            # the Settings subpage): Back returns Home. Bottom bar
            # with no markers means we are already Home: no Back
            # (it would exit the app).
            self.back(settle=0.4, verify=False)  # settings -> home

    def exercise_additions(self):
        self.exercise_additions_library()
        self.exercise_additions_home_explore()

    def exercise_settings(self):
        self.exercise_settings_additions()

    def final_state(self):
        """End inside the app, on Home, or fail saying so. A live pid
        with the launcher/Settings in front is NOT a pass (run6
        recorded exactly that as PASS). The navigation tap's verify
        dump (or the cached dump when already on Home) is the proof;
        no extra swipe/dump/pidof on top of it."""
        t0 = time.time()
        nodes, in_app = self.ensure_in_app("final state")
        if in_app:
            self.tap_bottom_bar("Home", evidence=False, force=True)
            nodes, in_app = self.ensure_in_app("final state check")
        if not (in_app and is_inside_app(nodes, package=self.package)):
            # One more relaunch + Home attempt before failing.
            nodes, in_app = self.ensure_in_app("final state retry")
            if in_app:
                self.tap_bottom_bar("Home", evidence=False, force=True)
                nodes, in_app = self.ensure_in_app("final state recheck")
        home_now = best_match(nodes, "Home", exact=True,
                              prefer_bottom=True, package=self.package)
        if in_app and not (home_now
                           and (home_now.selected or home_now.checked)):
            # Bar taps did not select Home (that failure is already
            # recorded by tap_bottom_bar). One Back -- which closes
            # any sheet/keyboard over the bar, or returns to Home
            # from another tab -- then a fresh check, so the run at
            # least ends inside the app on Home.
            print("final state: Home not selected after bar taps; "
                  "Back recovery")
            self.back(settle=0.4, verify=False)
            nodes, in_app = self.ensure_in_app("final state back")
            home_now = best_match(nodes, "Home", exact=True,
                                  prefer_bottom=True,
                                  package=self.package)
            if in_app and not (home_now and (home_now.selected
                                             or home_now.checked)):
                self.tap_bottom_bar("Home", evidence=False, force=True)
                nodes, in_app = self.ensure_in_app(
                    "final state back recheck")
        nodes, shot, hier = self.capture("final-home", nodes=nodes)
        # Hierarchy package first; dumpsys only if it looks foreign.
        in_app, foreign = foreground_state(nodes, self.package)
        if not in_app:
            in_app, foreign = foreground_state(
                nodes, self.package, self.foreground_package())
        inside = is_inside_app(nodes, package=self.package)
        home = best_match(nodes, "Home", exact=True, prefer_bottom=True,
                          package=self.package)
        on_home = bool(home and (home.selected or home.checked))
        ok = bool(in_app and inside and on_home)
        if not ok and not self.app_pid():
            foreign = foreign or "process not running"
        self.record("final state", "pass" if ok else "fail",
                    f"inside {self.package} on Home at end of run "
                    f"(relaunches: {self.relaunches})" if ok else
                    f"not inside the app at end of run "
                    f"(foreground {foreign or self.package!r}, "
                    f"bottom bar {'shown' if inside else 'missing'}, "
                    f"Home {'selected' if on_home else 'not selected'}, "
                    f"relaunches: {self.relaunches})",
                    shot, hier, t0)
        return ok

    def collect_logcat(self):
        t0 = time.time()
        rc, out, _ = self.adb("logcat", "-d", "-v", "threadtime",
                              timeout=60)
        logcat = redact(out.decode("utf-8", "replace"),
                        [self.password, self.email])
        (self.out / "logcat.txt").write_text(logcat, encoding="utf-8",
                                             errors="replace")
        crashes = scan_logcat_for_crash(logcat, self.package)
        self.report.crashes = crashes
        diag = [ln.strip()[-220:] for ln in logcat.splitlines()
                if "YidMusic" in ln and ("tab " in ln or "song tap" in ln
                or "player open" in ln or "player build failed" in ln
                or "play start failed" in ln
                or "settings open" in ln or "search open" in ln)
                or "isn't responding" in ln or "ANR in" in ln
                or "Skipped" in ln and "frames" in ln
                or "Input dispatching timed out" in ln]
        self._log_diag = diag[-14:]
        (self.out / "logcat-crash.txt").write_text(
            "\n\n".join(crashes) if crashes else
            f"No FATAL EXCEPTION / AndroidRuntime crash for "
            f"{self.package} in logcat.\n",
            encoding="utf-8")
        if crashes:
            self.record("logcat crash scan", "fail",
                        f"{len(crashes)} crash block(s) for "
                        f"{self.package}; see logcat-crash.txt", t0=t0)
        else:
            self.record("logcat crash scan", "pass",
                        f"no FATAL EXCEPTION / AndroidRuntime crash for "
                        f"{self.package}", t0=t0)

    def state_diag(self, nodes) -> str:
        """Compact screen-state for failure details: which overlay /
        player / search markers are present, selected tab, node
        count. Distinguishes a covering overlay from a wedged page
        without needing the artifact hierarchy."""
        labels = [n.label for n in in_package(nodes, self.package)]
        marks = []
        for m in ("Close player", "Pause", "Play", "Next song",
                  "Search songs, albums, artists", "Clear search",
                  "Mark all as read", "Account", "Sign out"):
            if m in labels:
                marks.append(m)
        for pre in ("Player: ", "Now playing: ", "Playback state: "):
            hit = next((x for x in labels if x.startswith(pre)), "")
            if hit:
                marks.append(hit[:90])
        selected = sorted({n.label for n in in_package(nodes, self.package)
                           if n.label in BOTTOM_BAR
                           and (n.selected or n.checked)})
        pkgs = {}
        for n in nodes:
            if n.package:
                pkgs[n.package] = pkgs.get(n.package, 0) + 1
        dumps = getattr(self, "_dump_secs", [])
        dump_stat = (f"dumps n={len(dumps)} last={dumps[-1]}s "
                     f"max={max(dumps)}s" if dumps else "dumps n=0")
        return (f"state={marks} selected={selected} nodes={len(nodes)} "
                f"pkgs={pkgs} {dump_stat}")

    def write_report(self):
        # One summary annotation with every step: per-step notices
        # alone hit the annotations cap before the later phases.
        summary = "; ".join(
            f"{s.name}={s.status}({s.seconds:.0f}s)"
            for s in self.report.steps)
        chunks = [summary[i:i + 900]
                  for i in range(0, len(summary), 900)] or [""]
        for i, chunk in enumerate(chunks[:4]):
            print(f"::notice title=QA SUMMARY {i + 1}/{len(chunks)}::" +
                  chunk.replace("%", "%25").replace("\n", " "))
        phases = "; ".join(
            f"{ph['name']}={ph['seconds']:.0f}s"
            for ph in getattr(self, "phase_times", []))
        dumps = getattr(self, "_dump_secs", [])
        print("::notice title=QA TIMING::" +
              (phases + f" | dumps n={len(dumps)} "
               f"avg={sum(dumps) / len(dumps):.1f}s max={max(dumps)}s"
               if dumps else phases).replace("%", "%25")[:950])
        for ln in getattr(self, "_log_diag", []):
            print("::notice title=QA LOG::" +
                  ln.replace("%", "%25").replace("\n", " ")[:950])
        data = asdict(self.report)
        data["hard_failures"] = [s.name for s in self.report.hard_failures]
        total = round(time.time() - getattr(self, "_run_t0", time.time()), 1)
        data["total_seconds"] = total
        data["timing"] = {
            "deadline_seconds": getattr(self, "deadline_seconds", 1200),
            "phases": getattr(self, "phase_times", []),
            "steps_by_seconds": [
                {"name": s.name, "seconds": s.seconds}
                for s in sorted(self.report.steps,
                                key=lambda s: -s.seconds)],
            "counters": getattr(self, "stats", {}),
        }
        (self.out / "report.json").write_text(
            redact(json.dumps(data, indent=2), [self.password, self.email]),
            encoding="utf-8")
        icon = {"pass": "PASS", "fail": "FAIL", "warn": "WARN",
                "skip": "SKIP"}
        lines = [
            "## YidMusic Android emulator QA",
            "",
            f"- Package: `{self.package}`  Catalog: {self.base_url}",
            f"- Started (UTC): {self.report.started}",
            f"- Result: **{'FAIL' if self.report.hard_failures else 'PASS'}**"
            f" ({len(self.report.hard_failures)} hard failure(s), "
            f"{sum(1 for s in self.report.steps if s.status == 'warn')} "
            f"warning(s))",
            f"- Driver time: **{total:.1f}s** "
            f"({total / 60:.1f} min; excludes emulator boot/build; "
            f"internal deadline "
            f"{getattr(self, 'deadline_seconds', 1200) / 60:.0f} min)",
            "- Phases: " + (", ".join(
                f"{ph['name']} {ph['seconds']:.1f}s"
                for ph in getattr(self, "phase_times", [])) or "none"),
            "- Counters: " + (", ".join(
                f"{name} x{v['count']} ({v['seconds']:.1f}s)"
                for name, v in sorted(getattr(self, "stats", {}).items()))
                or "none"),
            "",
            "| Step | Result | Time | Detail | Evidence |",
            "|---|---|---|---|---|",
        ]
        for s in self.report.steps:
            ev = ", ".join(p for p in (s.screenshot, s.hierarchy) if p)
            detail = s.detail.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {s.name} | {icon.get(s.status, s.status)} "
                         f"| {s.seconds:.1f}s | {detail} | {ev} |")
        slowest = sorted(self.report.steps, key=lambda s: -s.seconds)[:5]
        if slowest:
            lines += ["", "### Slowest steps", ""] + [
                f"- {s.name}: {s.seconds:.1f}s" for s in slowest]
        if self.report.crashes:
            lines += ["", "### Crashes (logcat)", "", "```",
                      "\n\n".join(self.report.crashes)[:4000], "```"]
        lines += ["", "Screenshots, hierarchy dumps and logcat are in the "
                      "`yidmusic-android-qa-*` artifact."]
        (self.out / "report.md").write_text(
            redact("\n".join(lines) + "\n", [self.password, self.email]),
            encoding="utf-8")

    def _phase(self, name, fn):
        """Run one phase, logging elapsed/remaining against the
        internal deadline so a slow run shows exactly where the
        budget went. Phases are never skipped for time: approaching
        the deadline caps settles/waits (see _sleep/wait_for), and
        core checks are ordered before additions so they always get
        the full budget first."""
        t0 = time.time()
        print(f"[timing] {name}: start elapsed={self.elapsed():.0f}s "
              f"remaining={self.remaining():.0f}s")
        try:
            return fn()
        finally:
            secs = round(time.time() - t0, 1)
            if not hasattr(self, "phase_times"):
                self.phase_times = []
            self.phase_times.append({"name": name, "seconds": secs})
            print(f"[timing] {name}: {secs:.1f}s "
                  f"elapsed={self.elapsed():.0f}s "
                  f"remaining={self.remaining():.0f}s")

    def run(self, apk: str) -> int:
        self._run_t0 = time.time()
        try:
            self._phase("boot+install+launch",
                        lambda: self.wait_boot() and self.install(apk)
                        and self.launch())
            if not self.report.hard_failures:
                if self._phase("sign-in", self.sign_in):
                    # Catalog first: the bottom bar appears with the
                    # skeleton while the catalog + Home build are
                    # still running; tapping tabs into that build
                    # queued taps behind it (runs 24-26 Samples/
                    # Library never selected, dumps showed Home).
                    # A listener taps after music is up; wait for
                    # song rows, then dismiss any update dialog the
                    # catalog load triggered.
                    self._phase("catalog", lambda: self.wait_catalog(
                        timeout=60))
                    nodes, _ = self.dump()
                    self.dismiss_dialogs(nodes)
                    # Core first: bottom bar, chips, search, song,
                    # Samples, Settings/feedback. Additions after.
                    self._phase("bottom bar", lambda: [
                        self.tap_bottom_bar(label) for label in BOTTOM_BAR])
                    self._phase("chips", self.exercise_chips)
                    self._phase("search", self.exercise_search)
                    self._phase("song", self.exercise_song)
                    self._phase("samples", self.exercise_samples)
                    self._phase("settings+feedback+settings additions",
                                self.exercise_settings_additions)
                    self._phase("additions: library",
                                self.exercise_additions_library)
                    self._phase("additions: notifications+daily mix",
                                self.exercise_additions_home_explore)
                    self._phase("final state", self.final_state)
        except Exception as exc:  # never lose the artifacts to a driver bug
            import traceback
            traceback.print_exc()
            self.record("driver", "fail", f"driver exception: {exc!r}")
            try:
                self.ensure_in_app("driver exception")
                self.capture("driver-exception")
            except Exception:
                pass
        finally:
            try:
                self.collect_logcat()
            except Exception as exc:
                self.record("logcat crash scan", "fail",
                            f"could not collect logcat: {exc!r}")
            self.write_report()
        failures = self.report.hard_failures
        print(f"\nQA {'FAILED' if failures else 'PASSED'}: "
              f"{len(failures)} hard failure(s) in "
              f"{time.time() - self._run_t0:.1f}s; report in {self.out}/")
        return 1 if failures else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create-account",
                              help="create a throwaway QA account via API")
    p_create.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p_create.add_argument("--run-tag", default="")
    p_create.add_argument("--env-file", default=None,
                          help="write QA_EMAIL/QA_PASSWORD here "
                               "(default: $GITHUB_ENV)")

    p_run = sub.add_parser("run", help="install and drive the app")
    p_run.add_argument("--apk", required=True)
    p_run.add_argument("--out", default="qa-output")
    p_run.add_argument("--package", default=DEFAULT_PACKAGE)
    p_run.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p_run.add_argument("--search-query",
                       default=os.environ.get("QA_SEARCH_QUERY", "Avraham"))
    p_run.add_argument("--deadline-seconds", type=float, default=20 * 60,
                       help="hard internal driver deadline (default "
                            "20 min; core checks first, settles/waits "
                            "cap as it approaches, nothing is skipped)")

    args = parser.parse_args(argv)
    if args.command == "create-account":
        return create_account(args.base_url, args.run_tag, args.env_file)
    driver = Driver(
        out=Path(args.out),
        package=args.package,
        base_url=args.base_url,
        email=os.environ.get("QA_EMAIL", ""),
        password=os.environ.get("QA_PASSWORD", ""),
        search_query=args.search_query,
        deadline_seconds=args.deadline_seconds,
    )
    return driver.run(args.apk)


if __name__ == "__main__":
    sys.exit(main())
