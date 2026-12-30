# YidMusic Android

Native Android app (Kotlin, Media3), package `com.yidmusic.app`, same catalog and accounts as the YidMusic website.

Build: `./build.sh` locally, or the GitHub Actions workflow (needs `YIDMUSIC_KEYSTORE_B64` and `YIDMUSIC_KEYSTORE_PASSWORD` secrets; the keystore itself is never committed).
Releases publish `YIDMUSIC.apk` + `version.json`; the app checks on open and from Settings > Check for updates.
