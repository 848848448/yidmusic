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
   install (data cleared), launch, screenshot the sign-in gate, type the
   QA email/password into the real fields (coordinates from uiautomator
   hierarchy dumps), submit, then tap bottom bar **Home / Samples /
   Explore / Library**, up to 3 chips on Home, search (default query
   `Avraham`, override with env `QA_SEARCH_QUERY`), a labelled song row (player must appear, position must advance,
   then Next and Pause), a Samples item (same playback proof), and
   Settings via the labelled profile entry, then the feedback screen, plus additions tap-through (new playlist creation, import, wedding planner, notifications, Daily Mix playback, settings addition rows, equalizer/smart downloads/family/premium/year/top charts/mood mixes/car mode). Instant start is a hard failure: tap to verified playing must be within 15s. There are no warning steps — any warning is recorded as a failure.
5. `logcat.txt` is collected and scanned. The job **fails** on any hard
   failure (install/launch/sign-in/bottom-bar incl. selected state/
   chips/search/song play+next+pause/samples/settings/feedback/
   crash-dialog/process death) or a `FATAL EXCEPTION` /
   `AndroidRuntime` crash naming `com.yidmusic.app`. Other apps'
   crashes in logcat are ignored. There are no warning steps: a song
   that does not verifiably play fails the run.
6. Artifact `yidmusic-android-qa-<run>` (14 days): `screenshots/`,
   `hierarchy/` (`.xml` + readable `.txt`), `logcat.txt`,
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

`report.md` / `report.json` carry per-step seconds, total driver time,
the slowest steps, and counters (hierarchy dumps, screenshots, grepped
dumpsys calls, settle/poll sleep) so a slow run shows where it went.
The driver stays fast by: reusing a fresh hierarchy dump instead of
re-dumping (foreground is judged from the hierarchy package; `dumpsys`
runs only when that looks foreign, and grepped on-device), verifying
navigation bottom-bar taps from a dump without a screenshot (the
bottom-bar check itself still captures), one collecting scroll pass
over Settings that records every row's depth so each additions page /
car mode / feedback blind-swipes to near its row instead of a dump per
swipe, and short settles with polling waits (playback position, search
field, markers) instead of fixed sleeps. Checks are unchanged: every
label, marker, selected state and playback proof is still verified
from a hierarchy dump in `com.yidmusic.app`.
