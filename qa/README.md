# YidMusic Android emulator QA

CI proof for the Android app in `android/` (package `com.yidmusic.app`):
build the debug APK, sign in on an emulator with a throwaway account, walk
the app, and keep screenshots / hierarchy dumps / logcat from every step.
This is emulator proof only — it never replaces checking on a real phone.

## What runs, and when

`.github/workflows/android-qa.yml` runs on:

- push touching `android/**`, `qa/**`, or the workflow file itself
- manual **Run workflow** (Actions tab → "Android QA (emulator)")

It is **not** a release workflow: no signing secrets, no publishing, only
`./gradlew assembleDebug`. It is deliberately not triggered by
`pull_request` — the repo is public and a run creates a real account on the
production catalog, so only pushes to this repo may start it.

Steps:

1. JDK 17, `./gradlew assembleDebug` in `android/`.
2. Locate the debug APK and verify its package really is
   `com.yidmusic.app` (aapt2 badging).
3. Create a throwaway QA account: `qa-<run>-<random>@example.com` with a
   random 20-char password via `POST https://yidmusic.yeshiva315.workers.dev/api/auth/signup`,
   verified via `/api/auth/signin`. Both values are masked in the log and
   written only to the runner's `$GITHUB_ENV` — never committed, never
   printed. (The typed email is visible in the sign-in screenshot; it is a
   random throwaway. The password field is masked by the app.)
4. Emulator (API 34, `google_apis`, x86_64, Pixel 6 profile) via
   `reactivecircus/android-emulator-runner`, then `qa/android_qa.py run`:
   install (data cleared), launch, verify the sign-in gate, type the
   QA email/password into the real fields (coordinates from uiautomator
   hierarchy dumps), submit, then tap bottom bar **Home / Samples /
   Explore / Library**, up to 3 chips on Home, search (default query
   `Avraham`, override with env `QA_SEARCH_QUERY`), a labelled song row (player must appear, position must advance,
   then Next and Pause), a Samples item (same playback proof), then
   Settings via the labelled profile entry with the feedback screen and
   settings additions in the same visit, then the remaining additions
   (new playlist creation, import, wedding planner, notifications,
   Daily Mix playback). Core checks run before additions. Instant start is a hard failure: tap to verified playing must be within 15s. There are no warning steps — any warning is recorded as a failure.
5. `logcat.txt` is collected and scanned. The job **fails** on any hard
   failure (install/launch/sign-in/bottom-bar incl. selected state/
   chips/search/song play+next+pause/samples/settings/feedback/
   crash-dialog/process death) or a `FATAL EXCEPTION` /
   `AndroidRuntime` crash naming `com.yidmusic.app`. Other apps'
   crashes in logcat are ignored. There are no warning steps: a song
   that does not verifiably play fails the run.
6. Artifact `yidmusic-android-qa-<run>` (14 days): `screenshots/`
   (failures only — the happy path is screenshot-free),
   `hierarchy/` (readable `.txt` per step), `logcat.txt`,
   `logcat-crash.txt`, `report.md` / `report.json`, `apk-info.txt`.
   The report also lands in the run's Summary tab.

## Reading a failure

Start with `report.md` in the artifact (or the run Summary): each step
names its screenshot and hierarchy dump. The `.txt` hierarchy summaries
show the real labels the app exposed — if a step says a label was "not
found", fix the label lists at the top of `qa/android_qa.py`
(`BOTTOM_BAR`, `CHIP_CANDIDATES`) to match, rather than guessing.

## Running locally (device or emulator attached)

```bash
cd android && ./gradlew assembleDebug && cd ..
python3 qa/android_qa.py create-account --env-file /tmp/qa.env
set -a; . /tmp/qa.env; set +a
python3 qa/android_qa.py run \
  --apk android/app/build/outputs/apk/debug/app-debug.apk \
  --out qa-output
python3 qa/test_android_qa.py   # unit tests for the driver helpers
```

Add `qa-output/` to `.gitignore`.

## Known limitations

- **Google sign-in is not exercised** (no Google account on the emulator,
  `google_apis` image). The driver only checks the button exists and does
  not tap it.
- **QA accounts accumulate** on the production catalog: there is no
  delete-account API, so each run leaves one `qa-*@example.com` user.
  Signup is rate-limited per IP (30/hour at time of writing) and can be
  closed by the admin (`allowSignup`); if either blocks creation, the
  account step fails, the emulator still screenshots the sign-in gate,
  and the job fails with that reason in the Summary.
- **Labels are contractual**: song rows `Song: <title> by <artist>`,
  sample cards `Sample video: ...`, profile entry `Settings`, player
  `Player: ...`, position node `Playback position`, controls
  `Play`/`Pause`/`Next song`, bottom bar selected state. Renaming
  them in the app must update `qa/android_qa.py` in the same push.
- Playback proof is position advancing + Pause control (+ audio
  session when dumpsys shows it). Audible sound itself cannot be
  heard in CI; the owner's phone is still the final proof.
- API 34 / JDK 17 are assumed. If the app's `minSdk` exceeds 34 or the
  build needs a newer JDK, bump `api-level` / `java-version` in the
  workflow.
- Emulator timing: catalog loading from the live worker can be slow;
  sign-in waits up to 60s for the bottom bar. A red run caused by a
  catalog outage will show the gate/error in the screenshots.

## Driver speed (report timing)

`report.md` / `report.json` carry per-step seconds, per-phase seconds,
total driver time against the internal deadline, the slowest steps, and
counters (hierarchy dumps, screenshots, grepped dumpsys calls,
settle/poll sleep) so a slow run shows where it went. The driver has a
hard internal deadline of 20 minutes (`--deadline-seconds`): core
checks (bottom bar, chips, search, song, Samples, Settings/feedback)
run first, additions after; approaching the deadline caps
settles/waits instead of skipping anything — there are no warning or
skipped steps. It stays fast by:

- screenshot-free happy path (a screenshot is taken only for the first
  few failing steps); every step is verified from a hierarchy dump;
- dump only on state change: a fresh dump is cached and reused by
  foreground checks, waits and the next step; the working
  uiautomator route is cached; navigation to an already-selected tab
  does not tap or re-dump; top-of-Home entries reuse the current dump
  and only force Home when scrolled away;
- one collecting scroll scan per page (Library, Settings) records
  every row's depth; scan/blind/check swipes are one gentle
  36%-of-screen gesture (a fast fling jumps over rows between
  dumps and invalidates recorded depths); later taps blind-jump only the remaining
  distance in one adb call (scrolling back up when below the row),
  staying on the page's Back stack instead of re-navigating the
  bottom bar between additions; Settings is visited once for rows +
  feedback + additions, Library once for playlist/import/wedding;
- settings addition pages: every row label is verified in the scan,
  the shallowest 3 pages are tap-through verified (marker on the
  opened screen), car mode and feedback are tapped in the same visit;
- short settles (the dump that follows is the settle), polling waits
  with capped timeouts, playback seeded from the tap dump, search
  trying configured/fallback queries before any catalog download,
  and pidof/dumpsys only when hierarchy proof is missing.

Checks are unchanged in coverage: every label, marker, selected
state and playback proof is still verified from a hierarchy dump in
`com.yidmusic.app`, and any failure is a hard failure with a
`QA FAIL` annotation.

Rerun note: run 42 was cancelled at the 40-minute workflow timeout with no verdict; this change retriggers QA on the same app code.

QA rerun after launcher ANR infra failure run51.

QA rerun after run53 pause/mini failure.
