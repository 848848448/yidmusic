package com.yidmusic.app

import android.content.Context
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

const val BASE = "https://yidmusic.yeshiva315.workers.dev"
const val BASE_HOST = "yidmusic.yeshiva315.workers.dev"
val ADMIN_EMAIL = "avrumy" + "5872877" + "@gmail" + ".com"

// The app only ever talks to YidMusic's own address. The one exception is
// checking for and downloading app updates from GitHub. Anything else —
// including a redirect or an absolute address handed back in catalog data —
// is refused before a connection is made.
fun hostAllowed(host: String): Boolean =
    host == BASE_HOST || host == "github.com" || host.endsWith(".githubusercontent.com")

// Turn a catalog path into a full YidMusic address. An absolute address is
// kept only when it already points at YidMusic itself; anything else is
// dropped (blank), never loaded.
fun ownUrl(raw: String?): String {
    val s = raw?.trim().orEmpty()
    if (s.isBlank()) return ""
    if (s.startsWith("http://") || s.startsWith("https://")) {
        val host = try { java.net.URI(s).host } catch (e: Exception) { null }
        return if (host == BASE_HOST) s else ""
    }
    return BASE + if (s.startsWith("/")) s else "/$s"
}

// org.json optString returns the literal text "null" for JSON null — that
// is how album titles became "null" and album counts exploded. Never use
// optString directly on nullable fields.
fun JSONObject.str(k: String): String? =
    if (isNull(k)) null else optString(k).trim().takeIf { it.isNotEmpty() && it != "null" && it != "undefined" }
fun JSONObject.strOr(k: String, fallback: String): String = str(k) ?: fallback

data class User(val name: String, val email: String, val role: String?, val photo: String?)

// Precompiled once: these ran per song (cls tokens, bpm/tempo) and
// per tag while parsing, and mood matching scans the whole catalog
// six times per mix computation -- recompiling a Regex for every
// song made that computation slow enough to miss the page.
private val CLS_SPLIT_RE = Regex("[^a-z0-9\u0590-\u05ff]+")
private val DIGITS_RE = Regex("\\d+")
private val TAG_DASH_RE = Regex("-+")
private val PREVIEW_RE = Regex("\\b(preview|sample|snippet)\\b")
// Classification: the server sends cls/tags/bpm/tempo per song and those
// fields are authoritative for what kind a song is. The old fields
// (kind / w / album name) are only a fallback for songs the server has
// not classified yet, so a stale w=1 or album name can never put a
// classified single/video/sample in the wrong place.
data class Song(
    val id: String, val title: String, val artist: String, val artists: List<String>,
    val kind: String, val date: String?, val added: Long, val album: String?,
    val weddingFlag: Boolean, val grp: String?, val cover: String, val artistImg: String?,
    val artistImgFor: String?, val duration: Long?, val text: String,
    val cls: String? = null, val tags: List<String> = emptyList(),
    val bpm: Int? = null, val tempo: String? = null
) {
    val clsTokens: Set<String> by lazy {
        (cls ?: "").lowercase().split(CLS_SPLIT_RE).filter { it.isNotBlank() }.toSet()
    }
    val classified get() = clsTokens.isNotEmpty() || tags.isNotEmpty()
    fun hasCls(vararg v: String) = v.any { clsTokens.contains(it) }
    fun hasTag(vararg v: String) = v.any { tags.contains(it) }
    val isSampleClassified get() = hasCls("sample", "samples") || hasTag("sample", "samples")
    // Media type: kind=video is a fact about the file, cls can add to it
    // (a sample is a video) but a generic cls never un-videos a video.
    val isVideo: Boolean by lazy { kind.equals("video", true) || hasCls("video", "clip") || isSampleClassified }
    // A specific non-wedding class beats a stale w=1; a generic cls
    // ("song") or no cls at all falls back to the old w flag.
    val wedding: Boolean by lazy { when {
        hasCls("wedding", "weddings", "chasunah", "\u05d7\u05ea\u05d5\u05e0\u05d4") -> true
        clsTokens.any { it in setOf("single", "singles", "album", "albums", "video",
            "sample", "samples", "kids", "kid", "children") } -> false
        else -> weddingFlag
    } }
    // Samples are their own kind, not "every video": once the server
    // classifies, only cls/tag=sample belongs in Samples. Before that,
    // fallback keeps the old behaviour (non-wedding videos are samples).
    val isSample: Boolean by lazy { isSampleClassified || (!classified && isVideo && !wedding) }
    val isMusicVideo: Boolean by lazy { isVideo && !isSampleClassified }
    val isKidsClassified get() = hasCls("kids", "kid", "children", "child", "kinder") ||
        hasTag("kids", "kid", "children", "child", "kinder", "sing-along")
    val isNewTagged get() = hasCls("new") || hasTag("new", "new-release", "just-added")
    // Cached per song: mood matching reads these for every song in
    // the catalog, six mixes over, on every mix computation.
    val effBpm: Int? by lazy {
        bpm ?: tempo?.let { DIGITS_RE.find(it)?.value?.toIntOrNull() }
            ?.takeIf { it in 30..260 } }
    // "slow" / "mid" / "fast" from the server tempo word, else from bpm.
    val tempoBand: String? by lazy { when (tempo?.lowercase()) {
        "slow", "calm", "relax", "relaxed", "ballad" -> "slow"
        "fast", "upbeat", "dance", "energetic", "freilich" -> "fast"
        "mid", "medium", "moderate" -> "mid"
        else -> effBpm?.let { if (it <= 90) "slow" else if (it >= 120) "fast" else "mid" }
    } }
    // When it became new here (added), not the release date: a 2019 song
    // added today is new, a song released today but added long ago is not.
    val newTs: Long get() = if (added > 0) added else ts
    // A preview/sample clip, whatever its classification says: the
    // title calls it a preview, or it is far too short to be a song.
    // Autoplay mixes exclude these; Samples/browsing keep them.
    val isPreviewLike: Boolean by lazy {
        val t = title.lowercase()
        PREVIEW_RE.containsMatchIn(t) ||
            (duration != null && duration in 1..44)
    }
    val kindLabel: String get() = when {
        wedding -> "Wedding track"
        isSampleClassified -> "Sample"
        isVideo -> "Video"
        hasCls("album", "albums") -> "Album song"
        hasCls("single", "singles") -> "Single"
        else -> "Song"
    }
    val streamUrl get() = "$BASE/api/stream/${android.net.Uri.encode(id)}"
    val coverUrl get() = ownUrl(cover).ifBlank { ownUrl(artistImg ?: "") }
    val ts: Long by lazy { try {
        if (date.isNullOrBlank()) added else java.time.Instant.parse(date.replace(" ", "T").let { if (it.endsWith("Z") || it.contains("+")) it else it + "Z" }).toEpochMilli()
    } catch (e: Exception) { added } }
}
data class Album(val key: String, val name: String, val artist: String, val year: String?, val real: Boolean, val list: List<Song>, val recent: Long)
data class Wedding(val key: String, val name: String, val artist: String, val day: String, val list: List<Song>, val recent: Long = 0)
data class Artist(val name: String, val list: List<Song>, val songs: Int, val videos: Int, val weddings: Int, val cover: String?, val samples: Int = 0)

object Catalog {
    // Derived lists are computed once per catalog load and reused by every
    // screen (they used to be rebuilt several times per page, which made
    // scrolling and search stutter).
    var songs: List<Song> = emptyList()
        set(v) { field = v; byIdCache = null; playableCache = null; videosCache = null; singlesCache = null
            songSinglesCache = null; albumsCache = null; weddingsCache = null; artistsCache = null
            pureSinglesCache = null; samplesCache = null; musicVideosCache = null; albumTrackIdsCache = null }
    private var byIdCache: Map<String, Song>? = null
    private var playableCache: List<Song>? = null
    private var singlesCache: List<Song>? = null
    private var songSinglesCache: List<Song>? = null
    private var albumsCache: List<Album>? = null
    private var weddingsCache: List<Wedding>? = null
    private var artistsCache: List<Artist>? = null
    private var pureSinglesCache: List<Song>? = null
    private var samplesCache: List<Song>? = null
    private var musicVideosCache: List<Song>? = null
    private var albumTrackIdsCache: Set<String>? = null
    val byId: Map<String, Song> @Synchronized get() = byIdCache ?: songs.associateBy { it.id }.also { byIdCache = it }
    // Warm every derived list on the loading thread, so the first
    // Home/Samples/Library/Settings build on the main thread never
    // pays the grouping/sorting cost while a tap is waiting.
    @Synchronized fun precompute() {
        try { byId; playable(); videos(); singles(); songSingles(); pureSingles(); samples()
            albums(); weddings(); artists() } catch (e: Throwable) {}
    }
    fun realArtist(s: Song) = s.artist.isNotBlank() && s.artist != "YidMusic" && s.artist != "Unknown artist"
    private val promo = Regex("discount|% off|\\bsale\\b|promo|tickets|festival|\\bnews\\b|election|protest|police|gaza|trump|mayor|food for thought|chanukah discount", RegexOption.IGNORE_CASE)
    @Synchronized fun playable(): List<Song> = playableCache ?: songs.filter { it.classified || !(it.isVideo && !realArtist(it)) && !(it.isVideo && promo.containsMatchIn(it.title)) }.also { playableCache = it }
    private var videosCache: List<Song>? = null
    @Synchronized fun videos(): List<Song> = videosCache ?: musicVideos().also { videosCache = it }
    @Synchronized fun singles(): List<Song> = singlesCache ?: playable().filter { !it.wedding }.also { singlesCache = it }
    @Synchronized fun songSingles(): List<Song> = songSinglesCache ?: playable().filter { !it.wedding && !it.isVideo }.also { songSinglesCache = it }
    // True singles only: no album tracks, no wedding tracks, no videos/samples.
    @Synchronized fun pureSingles(): List<Song> = pureSinglesCache ?: songSingles().filter { !isAlbumTrack(it) }.also { pureSinglesCache = it }
    @Synchronized fun samples(): List<Song> = samplesCache ?: playable().filter { it.isSample }.also { samplesCache = it }
    @Synchronized fun musicVideos(): List<Song> = musicVideosCache ?: playable().filter { !it.wedding && it.isMusicVideo }.also { musicVideosCache = it }
    // Album track: cls=album decides. Fallback (unclassified): an album
    // name shared by 2+ songs of the same singer. A lone song carrying
    // an album name is a single, not a one-song album, and cls=single
    // beats a stale album name.
    fun isAlbumTrack(s: Song): Boolean {
        if (s.wedding || s.isVideo) return false
        if (s.hasCls("album", "albums")) return true
        if (s.hasCls("single", "singles", "video", "sample", "samples", "kids", "children")) return false
        return albumTrackIds().contains(s.id)
    }
    private fun albumKey(s: Song) = s.artist.trim().lowercase() + "|" + (s.album ?: "").trim().lowercase()
    private fun albumTrackIds(): Set<String> { albumTrackIdsCache?.let { return it }
        val groups = songSingles().filter { !it.album.isNullOrBlank() && realArtist(it) &&
            !it.hasCls("single", "singles", "album", "albums") }.groupBy { albumKey(it) }
        return groups.values.filter { it.size >= 2 }.flatMap { g -> g.map { it.id } }.toSet()
            .also { albumTrackIdsCache = it }
    }
    fun year(s: Song) = s.date?.take(4)?.takeIf { it.all { c -> c.isDigit() } }
    // Real albums only, by classification: cls=album tracks, or (fallback)
    // 2+ songs sharing an album name. An artist+year grouping is NOT an
    // album and a lone album-named song is a single; neither is ever
    // counted or shown as an album. Case/space variants of one album
    // name are one album.
    @Synchronized fun albums(): List<Album> { albumsCache?.let { return it }
        val m = LinkedHashMap<String, MutableList<Song>>()
        for (s in songSingles()) {
            if (!realArtist(s) || !isAlbumTrack(s)) continue
            val k = if (!s.album.isNullOrBlank()) albumKey(s)
                else s.artist.trim().lowercase() + "|album|" + (s.grp ?: (s.date ?: "").take(10))
            m.getOrPut(k) { mutableListOf() }.add(s)
        }
        return m.entries.map { (k, list) ->
            val first = list.first()
            val years = list.mapNotNull { year(it) }
            Album(if (!first.album.isNullOrBlank()) "${first.artist}|album|${first.album}" else k,
                first.album?.trim()?.ifBlank { null } ?: "Album", first.artist,
                years.groupingBy { it }.eachCount().maxByOrNull { it.value }?.key ?: years.minOrNull(),
                true, list.sortedWith(compareBy<Song> { trackNo(it) }.thenBy { it.ts }),
                list.maxOf { it.newTs })
        }.sortedWith(compareByDescending<Album> { it.recent }.thenByDescending { it.list.size })
            .also { albumsCache = it }
    }
    private val trackNoRe = Regex("^(\\d+)\\b")
    fun trackNo(s: Song) = trackNoRe.find(s.title)?.groupValues?.get(1)?.toIntOrNull() ?: 999
    @Synchronized fun weddings(): List<Wedding> { weddingsCache?.let { return it }
        val m = LinkedHashMap<String, MutableList<Song>>()
        for (s in playable().filter { it.wedding }) {
            val day = (s.date ?: "").take(10)
            // One wedding = one group: server group id first, then a
            // shared wedding album name, then singer+day fallback.
            val k = when {
                s.grp != null -> "zip|${s.grp}"
                !s.album.isNullOrBlank() -> "walbum|" + s.artist.trim().lowercase() + "|" + s.album.trim().lowercase()
                else -> "${s.artist}|$day"
            }
            m.getOrPut(k) { mutableListOf() }.add(s)
        }
        return m.entries.map { (k, list) ->
            val first = list.first(); val day = (first.date ?: "").take(10)
            val cap = first.text.lineSequence().firstOrNull()?.take(70) ?: ""
            val base = first.album?.trim()?.ifBlank { null }
                ?: if (cap.contains("wedding", true) || cap.contains("\u05d7\u05ea\u05d5\u05e0\u05d4")) cap
                else "${first.artist} Wedding"
            Wedding(if (first.grp != null) "zip|${first.grp}" else "${first.artist}|$day", base.replace(Regex("\\s*[\u2022|\u2013-]\\s*\\d{4}-\\d{2}-\\d{2}.*$"), "").trim().ifBlank { "${first.artist} Wedding" },
                first.artist, day, list.sortedWith(compareBy<Song> { trackNo(it) }.thenBy { it.ts }),
                list.maxOf { it.newTs })
        }.sortedWith(compareByDescending<Wedding> { it.day }.thenByDescending { it.recent })
            .also { weddingsCache = it }
    }
    @Synchronized fun artists(): List<Artist> { artistsCache?.let { return it }
        val m = LinkedHashMap<String, MutableList<Song>>()
        // Count only what is actually visible/playable, by kind, so the
        // numbers on an artist card match the lists on the artist page:
        // songs = single+album songs, videos = music videos (samples
        // counted apart), weddings = whole weddings.
        for (s in playable()) for (a in s.artists) {
            if (a == "YidMusic" || a == "Unknown artist" || a.isBlank()) continue
            m.getOrPut(a) { mutableListOf() }.add(s)
        }
        val wedCountByArtist = HashMap<String, Int>()
        for (w in weddings()) {
            val names = HashSet<String>()
            for (t in w.list) names.addAll(t.artists)
            for (n in names) wedCountByArtist[n] = (wedCountByArtist[n] ?: 0) + 1
        }
        return m.entries.map { (name, list) ->
            val sorted = list.sortedByDescending { it.ts }
            Artist(name, sorted,
                list.count { !it.wedding && !it.isVideo },
                list.count { !it.wedding && it.isMusicVideo },
                wedCountByArtist[name] ?: 0,
                (list.firstOrNull { it.artistImg != null && it.artistImgFor == name }?.artistImg?.let { ownUrl(it) }?.ifBlank { null })
                    ?: sorted.firstOrNull { it.coverUrl.isNotBlank() }?.coverUrl,
                list.count { it.isSampleClassified })
        }.sortedWith(compareByDescending<Artist> { it.songs }.thenByDescending { it.list.size })
            .also { artistsCache = it }
    }
}

class Api(ctx: Context) {
    private val cacheDir: File = ctx.cacheDir
    private val prefs = ctx.getSharedPreferences("ym", Context.MODE_PRIVATE)
    private val jar = object : CookieJar {
        override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
            if (url.host != BASE_HOST) return
            val cur = prefs.getStringSet("cookies", emptySet())!!.toMutableSet()
            for (c in cookies) { cur.removeAll { it.startsWith(c.name + "=") }; if (c.value.isNotBlank()) cur.add("${c.name}=${c.value}") }
            prefs.edit().putStringSet("cookies", cur).apply()
        }
        // The sign-in cookie goes to YidMusic only, never anywhere else.
        override fun loadForRequest(url: HttpUrl): List<Cookie> =
            if (url.host != BASE_HOST) emptyList()
            else (prefs.getStringSet("cookies", emptySet()) ?: emptySet()).mapNotNull { Cookie.parse(url, it) }
    }
    val client: OkHttpClient = OkHttpClient.Builder().cookieJar(jar)
        .cache(Cache(File(cacheDir, "http"), 64L * 1024 * 1024))
        // Runs on every connection, redirects included, so a redirect away
        // from YidMusic (or GitHub, for updates) is refused, not followed.
        .addNetworkInterceptor { chain ->
            val host = chain.request().url.host
            if (!hostAllowed(host)) throw java.io.IOException("Blocked address: $host")
            chain.proceed(chain.request())
        }
        .connectTimeout(20, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS).build()
    fun cookieHeader(): String = (prefs.getStringSet("cookies", emptySet()) ?: emptySet()).joinToString("; ")

    private fun req(path: String, method: String = "GET", body: JSONObject? = null): Pair<Int, String> {
        val b = Request.Builder().url(BASE + path)
        if (method == "POST") b.post((body?.toString() ?: "{}").toRequestBody("application/json".toMediaType()))
        client.newCall(b.build()).execute().use { return it.code to (it.body?.string() ?: "") }
    }
    fun me(): Triple<User?, JSONObject?, Boolean> {
        val (code, txt) = req("/api/auth/me"); if (code != 200) return Triple(null, null, false)
        val d = JSONObject(txt); val u = d.optJSONObject("user")
        return Triple(u?.let { User(it.strOr("name", "Listener"), it.strOr("email", ""), it.str("role"), it.str("photo")) },
            d.optJSONObject("data"), d.optBoolean("google"))
    }
    fun signIn(email: String, pw: String): Pair<User?, String?> = auth("/api/auth/signin", JSONObject().put("email", email).put("password", pw))
    fun signUp(name: String, email: String, pw: String): Pair<User?, String?> =
        auth("/api/auth/signup", JSONObject().put("name", name).put("email", email).put("password", pw))
    fun googleIdToken(cred: String): Pair<User?, String?> = auth("/api/auth/google-idtoken", JSONObject().put("credential", cred))
    private fun auth(path: String, body: JSONObject): Pair<User?, String?> {
        // One quiet retry when the server is momentarily busy (5xx /
        // dropped connection): a listener who tapped Sign in should
        // not be bounced to a generic failure for a busy second.
        // Signup is not retried (it may have landed).
        var lastErr: Exception? = null
        for (attempt in 0..3) {
            try {
                val (code, txt) = req(path, "POST", body)
                if (code >= 500 && attempt < 3 && !path.contains("signup")) {
                    Thread.sleep(1500L * (1 shl attempt)); continue
                }
                val d = try { JSONObject(txt) } catch (e: Exception) { JSONObject() }
                if (code != 200) return null to (d.str("error") ?: "Sign-in failed. Try again.")
                val u = d.optJSONObject("user") ?: return null to "Sign-in failed. Try again."
                return User(u.strOr("name", "Listener"), u.strOr("email", ""), u.str("role"), u.str("photo")) to null
            } catch (e: Exception) {
                lastErr = e
                if (attempt < 3 && !path.contains("signup")) { Thread.sleep(1500L * (1 shl attempt)); continue }
                throw e
            }
        }
        throw lastErr ?: Exception("Sign-in failed")
    }
    fun signOut() { try { req("/api/auth/signout", "POST") } catch (e: Exception) {}; prefs.edit().remove("cookies").apply() }
    fun presence() { try { req("/api/presence", "POST") } catch (e: Exception) {} }
    fun status(): JSONObject = JSONObject(req("/api/status").second)
    fun adminStats(): JSONObject { val (c, t) = req("/api/admin/stats"); if (c != 200) throw Exception(JSONObject(t).optString("error", "Admin only")); return JSONObject(t) }
    fun loadSongsCached(): List<Song>? = try {
        val f = File(cacheDir, "catalog.json")
        if (!f.exists() || f.length() == 0L) null else parseSongs(f.readText())
    } catch (e: Exception) { null }
    fun loadSongs(): List<Song> {
        // QA39: one busy-server failure left Home empty for the whole
        // session. Retry quietly with backoff; only give up after
        // several attempts (401 is real and never retried).
        var last: Exception? = null
        for (attempt in 0..4) {
            try {
                val (code, txt) = req("/api/songs?slim=1")
                if (code == 401) throw AuthException()
                if (code != 200) throw Exception("Could not load songs ($code)")
                val songs = parseSongs(txt)
                if (songs.isEmpty()) throw Exception("Empty catalog")
                try { File(cacheDir, "catalog.json").writeText(txt) } catch (e: Exception) {}
                return songs
            } catch (e: AuthException) { throw e }
            catch (e: Exception) {
                last = e
                if (attempt < 4) Thread.sleep(1000L * (attempt + 1))
            }
        }
        throw last ?: Exception("Could not load songs")
    }
    private fun parseSongs(txt: String): List<Song> {
        val arr = JSONArray(txt); val out = ArrayList<Song>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val artist = o.strOr("artist", "Unknown artist")
            val artists = o.optJSONArray("artists")?.let { a -> (0 until a.length()).mapNotNull { a.optString(it).trim().takeIf { v -> v.isNotEmpty() && v != "null" } } }
                ?.ifEmpty { listOf(artist) } ?: listOf(artist)
            // Server classification (cls/tags/bpm/tempo). Tolerant on
            // shape: cls may be a string or a list, tags a list or a
            // comma string, bpm/tempo numbers or words. Absent = null/
            // empty and every kind falls back to the old fields.
            fun normTag(v: String) = v.trim().lowercase().replace('_', '-').replace(' ', '-')
                .replace(TAG_DASH_RE, "-").trim('-')
            val clsRaw = o.str("cls") ?: o.str("class") ?: o.str("classification") ?: o.str("category")
                ?: o.optJSONArray("cls")?.let { a -> (0 until a.length()).mapNotNull {
                    a.optString(it).trim().takeIf { v -> v.isNotEmpty() && v != "null" } }.joinToString(" ") }
            val tagsRaw = o.optJSONArray("tags")?.let { a -> (0 until a.length()).mapNotNull {
                    a.optString(it).trim().takeIf { v -> v.isNotEmpty() && v != "null" } } }
                ?: (o.str("tags") ?: o.str("tag"))?.split(',', ';', '|')?.map { it.trim() }
                ?: emptyList()
            val tempoRaw = o.str("tempo")
            val bpmRaw = (if (o.isNull("bpm")) null else o.optDouble("bpm").takeIf { it > 0 }?.toInt())
                ?: o.str("bpm")?.let { DIGITS_RE.find(it)?.value?.toIntOrNull() }
                ?: tempoRaw?.let { Regex("^\\d+$").find(it.trim())?.value?.toIntOrNull() }
            val addedRaw = o.optLong("added")
            out.add(Song(o.strOr("id", ""), o.strOr("title", "Song"), artist, artists,
                o.strOr("kind", "song"), o.str("date"),
                if (addedRaw in 1..9_999_999_999L) addedRaw * 1000 else addedRaw,
                o.str("album"), o.optInt("w") == 1, o.str("grp"),
                o.strOr("cover", ""), o.str("artist_img"), o.str("artist_img_for"),
                if (o.isNull("duration")) null else o.optLong("duration").takeIf { it > 0 }, o.strOr("text", ""),
                clsRaw?.trim()?.lowercase()?.ifBlank { null },
                tagsRaw.map { normTag(it) }.filter { it.isNotBlank() }.distinct(),
                bpmRaw?.takeIf { it in 30..260 },
                tempoRaw?.trim()?.lowercase()?.ifBlank { null }))
        }
        return out.sortedByDescending { it.ts }
    }
    fun syncData(body: JSONObject) { try { req("/api/me/data", "POST", body) } catch (e: Exception) {} }
    fun submitFeedback(text: String): Pair<Boolean, String?> {
        val (c, t) = req("/api/feedback", "POST", JSONObject().put("text", text).put("source", "app")
            .put("device", "phone").put("version", BuildConfig.VERSION_NAME))
        return (c in 200..299) to try { JSONObject(t).optString("error").ifBlank { null } } catch (e: Exception) { null }
    }
    fun adminFeedback(): JSONObject { val (c, t) = req("/api/admin/feedback"); if (c != 200) throw Exception("Admin only"); return JSONObject(t) }
    fun adminFeedbackAction(id: String, action: String): Boolean {
        val (c, _) = req("/api/admin/feedback", "POST", JSONObject().put("id", id).put("action", action)); return c == 200
    }

    // Additions endpoints (plan 2026-12-30). Every one degrades gracefully:
    // a missing/failed endpoint returns null and the app uses its local copy.
    fun getJson(path: String): JSONObject? = try {
        val (c, t) = req(path); if (c == 200) JSONObject(t) else null
    } catch (e: Exception) { null }
    fun postJson(path: String, body: JSONObject): JSONObject? = try {
        val (c, t) = req(path, "POST", body); if (c in 200..299) JSONObject(t) else null
    } catch (e: Exception) { null }
    fun sharePlaylist(name: String, ids: List<String>, playlistId: String): JSONObject? =
        postJson("/api/playlists/share", JSONObject().put("playlistId", playlistId)
            .put("name", name).put("ids", JSONArray(ids.take(500))).put("showName", false))
    fun sharedPlaylist(token: String): JSONObject? =
        getJson("/api/playlists/shared?token=" + android.net.Uri.encode(token))
    fun notifications(): JSONObject? = getJson("/api/notifications?limit=50")
    fun radioIds(seed: String, exclude: List<String>): List<String>? {
        val d = getJson("/api/radio?seed=" + android.net.Uri.encode(seed) + "&limit=50&exclude=" +
            exclude.take(100).joinToString(",") { android.net.Uri.encode(it) }) ?: return null
        val a = d.optJSONArray("items") ?: return null
        return (0 until a.length()).mapNotNull { i ->
            val o = a.optJSONObject(i); if (o != null) o.str("id") else a.optString(i).takeIf { it.isNotBlank() } }
    }
    fun mixIds(id: String): List<String>? {
        val d = getJson("/api/mixes/" + android.net.Uri.encode(id) + "?limit=50") ?: return null
        val a = d.optJSONArray("items") ?: d.optJSONArray("ids") ?: return null
        return (0 until a.length()).mapNotNull { i ->
            val o = a.optJSONObject(i); if (o != null) o.str("id") else a.optString(i).takeIf { it.isNotBlank() } }
    }
    fun comments(songId: String): JSONObject? =
        getJson("/api/comments?song=" + android.net.Uri.encode(songId))
    fun postComment(songId: String, text: String): JSONObject? =
        postJson("/api/comments", JSONObject().put("song", songId).put("text", text))
    // Warm the server's first-megabyte cache for songs about to be tapped,
    // so the tap itself starts from the edge instead of a cold upstream.
    fun warmSongs(ids: List<String>) {
        if (ids.isEmpty()) return
        postJson("/api/warm", JSONObject().put("ids", JSONArray(ids.take(8))))
    }
    // Warm the STREAM client's connection pool (DNS + TLS) before the
    // first tap: playback uses its own OkHttp client, so catalog/API
    // traffic never warmed it and the first song paid the handshake
    // inside its start budget. Throttled; fire-and-forget.
    @Volatile private var lastPreconnectAt = 0L
    fun preconnectStream() {
        val now = System.currentTimeMillis()
        if (now - lastPreconnectAt < 45000) return
        lastPreconnectAt = now
        Thread {
            try {
                OwnHttpDataSource.Factory.sharedClient.newCall(
                    Request.Builder().url("$BASE/api/status").head().build()
                ).execute().use { }
            } catch (e: Exception) {}
        }.start()
    }
    class AuthException : Exception("signed out")
}

object Downloads {
    fun dir(ctx: Context) = File(ctx.filesDir, "downloads").apply { mkdirs() }
    fun file(ctx: Context, id: String) = File(dir(ctx), id.hashCode().toUInt().toString(16) + ".media")
    fun has(ctx: Context, id: String) = file(ctx, id).let { it.exists() && it.length() > 0 }
    fun size(ctx: Context) = dir(ctx).listFiles()?.sumOf { it.length() } ?: 0L
    fun delete(ctx: Context, id: String) { file(ctx, id).delete() }
    fun clear(ctx: Context) { dir(ctx).listFiles()?.forEach { it.delete() } }
}
