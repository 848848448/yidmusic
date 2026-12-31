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
data class Song(
    val id: String, val title: String, val artist: String, val artists: List<String>,
    val kind: String, val date: String?, val added: Long, val album: String?,
    val wedding: Boolean, val grp: String?, val cover: String, val artistImg: String?,
    val artistImgFor: String?, val duration: Long?, val text: String
) {
    val isVideo get() = kind == "video"
    val streamUrl get() = "$BASE/api/stream/${android.net.Uri.encode(id)}"
    val coverUrl get() = ownUrl(cover).ifBlank { ownUrl(artistImg ?: "") }
    val ts: Long get() = try {
        if (date.isNullOrBlank()) added else java.time.Instant.parse(date.replace(" ", "T").let { if (it.endsWith("Z") || it.contains("+")) it else it + "Z" }).toEpochMilli()
    } catch (e: Exception) { added }
}
data class Album(val key: String, val name: String, val artist: String, val year: String?, val real: Boolean, val list: List<Song>, val recent: Long)
data class Wedding(val key: String, val name: String, val artist: String, val day: String, val list: List<Song>)
data class Artist(val name: String, val list: List<Song>, val songs: Int, val videos: Int, val weddings: Int, val cover: String?)

object Catalog {
    // Derived lists are computed once per catalog load and reused by every
    // screen (they used to be rebuilt several times per page, which made
    // scrolling and search stutter).
    var songs: List<Song> = emptyList()
        set(v) { field = v; byIdCache = null; playableCache = null; videosCache = null; singlesCache = null
            songSinglesCache = null; albumsCache = null; weddingsCache = null; artistsCache = null }
    private var byIdCache: Map<String, Song>? = null
    private var playableCache: List<Song>? = null
    private var singlesCache: List<Song>? = null
    private var songSinglesCache: List<Song>? = null
    private var albumsCache: List<Album>? = null
    private var weddingsCache: List<Wedding>? = null
    private var artistsCache: List<Artist>? = null
    val byId: Map<String, Song> get() = byIdCache ?: songs.associateBy { it.id }.also { byIdCache = it }
    // Warm every derived list on the loading thread, so the first
    // Home/Samples/Library/Settings build on the main thread never
    // pays the grouping/sorting cost while a tap is waiting.
    fun precompute() {
        try { byId; playable(); videos(); singles(); songSingles()
            albums(); weddings(); artists() } catch (e: Throwable) {}
    }
    fun realArtist(s: Song) = s.artist.isNotBlank() && s.artist != "YidMusic" && s.artist != "Unknown artist"
    private val promo = Regex("discount|% off|\\bsale\\b|promo|tickets|festival|\\bnews\\b|election|protest|police|gaza|trump|mayor|food for thought|chanukah discount", RegexOption.IGNORE_CASE)
    fun playable(): List<Song> = playableCache ?: songs.filter { !(it.isVideo && !realArtist(it)) && !(it.isVideo && promo.containsMatchIn(it.title)) }.also { playableCache = it }
    private var videosCache: List<Song>? = null
    fun videos(): List<Song> = videosCache ?: songs.filter { it.isVideo }.also { videosCache = it }
    fun singles(): List<Song> = singlesCache ?: playable().filter { !it.wedding }.also { singlesCache = it }
    fun songSingles(): List<Song> = songSinglesCache ?: playable().filter { !it.wedding && !it.isVideo }.also { songSinglesCache = it }
    fun year(s: Song) = s.date?.take(4)?.takeIf { it.all { c -> c.isDigit() } }
    fun albums(): List<Album> { albumsCache?.let { return it }
        val m = LinkedHashMap<String, MutableList<Song>>(); val meta = HashMap<String, Triple<String, String, Boolean>>()
        for (s in songSingles()) {
            if (!realArtist(s)) continue
            val real = !s.album.isNullOrBlank()
            val k = if (real) "${s.artist}|album|${s.album}" else "${s.artist}|${year(s) ?: ""}"
            m.getOrPut(k) { mutableListOf() }.add(s)
            meta[k] = Triple(if (real) s.album!! else s.artist + (year(s)?.let { " • $it" } ?: ""), s.artist, real)
        }
        return m.entries.map { (k, list) ->
            val (name, artist, real) = meta[k]!!
            Album(k, name, artist, year(list.first()), real, list.sortedBy { trackNo(it) }, list.maxOf { maxOf(it.added, it.ts) })
        }.filter { it.real || it.list.size >= 3 }.sortedWith(compareByDescending<Album> { it.recent }.thenByDescending { it.list.size })
            .also { albumsCache = it }
    }
    private val trackNoRe = Regex("^(\\d+)\\b")
    fun trackNo(s: Song) = trackNoRe.find(s.title)?.groupValues?.get(1)?.toIntOrNull() ?: 999
    fun weddings(): List<Wedding> { weddingsCache?.let { return it }
        val m = LinkedHashMap<String, MutableList<Song>>()
        for (s in songs.filter { it.wedding }) {
            val day = (s.date ?: "").take(10)
            val k = if (s.grp != null) "zip|${s.grp}" else "${s.artist}|$day"
            m.getOrPut(k) { mutableListOf() }.add(s)
        }
        return m.entries.map { (k, list) ->
            val first = list.first(); val day = (first.date ?: "").take(10)
            val cap = first.text.lineSequence().firstOrNull()?.take(70) ?: ""
            val base = if (cap.contains("wedding", true) || cap.contains("חתונה")) cap else "${first.artist} Wedding"
            Wedding(k, base.replace(Regex("\\s*[•|–-]\\s*\\d{4}-\\d{2}-\\d{2}.*$"), "").trim().ifBlank { "${first.artist} Wedding" },
                first.artist, day, list.sortedBy { trackNo(it) })
        }.sortedByDescending { it.day }.also { weddingsCache = it }
    }
    fun artists(): List<Artist> { artistsCache?.let { return it }
        val m = LinkedHashMap<String, MutableList<Song>>()
        for (s in songs) for (a in s.artists) {
            if (a == "YidMusic" || a == "Unknown artist" || a.isBlank()) continue
            m.getOrPut(a) { mutableListOf() }.add(s)
        }
        val wedKeys = weddings().associate { it.key to it }
        return m.entries.map { (name, list) ->
            val sorted = list.sortedByDescending { it.ts }
            Artist(name, sorted,
                list.count { !it.wedding && !it.isVideo },
                list.count { !it.wedding && it.isVideo && !promo.containsMatchIn(it.title) },
                list.filter { it.wedding }.map { if (it.grp != null) "zip|${it.grp}" else "${it.artist}|${(it.date ?: "").take(10)}" }.toSet().size,
                (list.firstOrNull { it.artistImg != null && it.artistImgFor == name }?.artistImg?.let { ownUrl(it) }?.ifBlank { null })
                    ?: sorted.firstOrNull { it.coverUrl.isNotBlank() }?.coverUrl)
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
        val (code, txt) = req(path, "POST", body); val d = try { JSONObject(txt) } catch (e: Exception) { JSONObject() }
        if (code != 200) return null to (d.optString("error").ifBlank { "Sign-in failed. Try again." })
        val u = d.optJSONObject("user") ?: return null to "Sign-in failed. Try again."
        return User(u.strOr("name", "Listener"), u.strOr("email", ""), u.str("role"), u.str("photo")) to null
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
        val (code, txt) = req("/api/songs?slim=1"); if (code == 401) throw AuthException(); if (code != 200) throw Exception("Could not load songs ($code)")
        try { File(cacheDir, "catalog.json").writeText(txt) } catch (e: Exception) {}
        return parseSongs(txt)
    }
    private fun parseSongs(txt: String): List<Song> {
        val arr = JSONArray(txt); val out = ArrayList<Song>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val artist = o.strOr("artist", "Unknown artist")
            val artists = o.optJSONArray("artists")?.let { a -> (0 until a.length()).mapNotNull { a.optString(it).trim().takeIf { v -> v.isNotEmpty() && v != "null" } } }
                ?.ifEmpty { listOf(artist) } ?: listOf(artist)
            out.add(Song(o.strOr("id", ""), o.strOr("title", "Song"), artist, artists,
                o.strOr("kind", "song"), o.str("date"), o.optLong("added"),
                o.str("album"), o.optInt("w") == 1, o.str("grp"),
                o.strOr("cover", ""), o.str("artist_img"), o.str("artist_img_for"),
                if (o.isNull("duration")) null else o.optLong("duration").takeIf { it > 0 }, o.strOr("text", "")))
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
        postJson("/api/warm", JSONObject().put("ids", JSONArray(ids.take(20))))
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
