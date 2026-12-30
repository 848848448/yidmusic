package com.yidmusic.app

import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMuxer
import android.media.RingtoneManager
import android.media.audiofx.BassBoost
import android.media.audiofx.Equalizer
import android.media.audiofx.Virtualizer
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import android.provider.Settings
import android.widget.RemoteViews
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest

// ---- Additions data (playlists / profiles / wedding planner / stats) ----
// Everything here is local-first: the server copy (when the backend
// endpoints are live) syncs through /api/me/data and the share endpoints,
// and every screen keeps working from the phone copy when they are not.
data class Playlist(
    var id: String, var name: String, val ids: MutableList<String> = mutableListOf(),
    var shared: Boolean = false, var shareId: String? = null, var owner: String? = null,
    var created: Long = System.currentTimeMillis()
) {
    fun toJson() = JSONObject().put("id", id).put("name", name).put("ids", JSONArray(ids))
        .put("shared", shared).put("shareId", shareId ?: JSONObject.NULL)
        .put("owner", owner ?: JSONObject.NULL).put("created", created)
    companion object {
        fun fromJson(o: JSONObject): Playlist {
            val ids = mutableListOf<String>()
            o.optJSONArray("ids")?.let { a -> for (i in 0 until a.length()) a.optString(i).takeIf { it.isNotBlank() }?.let { ids.add(it) } }
            return Playlist(
                o.str("id") ?: ("pl" + System.currentTimeMillis().toString(36) + ids.hashCode().toString(36)),
                o.strOr("name", "Playlist"), ids, o.optBoolean("shared"),
                o.str("shareId"), o.str("owner"), o.optLong("created", System.currentTimeMillis()))
        }
    }
}

data class Profile(var id: String, var name: String, var kind: String) { // parent | kid
    fun toJson() = JSONObject().put("id", id).put("name", name).put("kind", kind)
    companion object { fun fromJson(o: JSONObject) = Profile(o.strOr("id", "main"), o.strOr("name", "Me"), o.strOr("kind", "parent")) }
}

fun sha256(s: String): String =
    MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }

// ---- Equalizer (device-local, graceful no-op when unsupported) ----
object Eq {
    private var eq: Equalizer? = null
    private var bass: BassBoost? = null
    private var virt: Virtualizer? = null
    private var session: Int = 0
    fun apply(ctx: Context, audioSessionId: Int) {
        try {
            val p = ctx.getSharedPreferences("ymdata", Context.MODE_PRIVATE)
            if (audioSessionId == 0) return
            if (eq == null || session != audioSessionId) {
                try { eq?.release() } catch (e: Throwable) {}
                try { bass?.release() } catch (e: Throwable) {}
                try { virt?.release() } catch (e: Throwable) {}
                eq = Equalizer(0, audioSessionId); bass = BassBoost(0, audioSessionId)
                virt = Virtualizer(0, audioSessionId); session = audioSessionId
            }
            val on = p.getBoolean("eqOn", false)
            eq?.enabled = on; bass?.enabled = on && p.getBoolean("eqBassBoost", false)
            virt?.enabled = on && p.getBoolean("eqSurround", false)
            if (!on) return
            val bands = eq!!.numberOfBands.toInt()
            val range = eq!!.bandLevelRange
            for (b in 0 until bands) {
                val v = p.getInt("eqBand$b", 0) // -100..100
                val level = (range[0] + (v + 100) * (range[1] - range[0]) / 200).toShort()
                try { eq!!.setBandLevel(b.toShort(), level) } catch (e: Throwable) {}
            }
            try { bass?.setStrength(600) } catch (e: Throwable) {}
            try { virt?.setStrength(500) } catch (e: Throwable) {}
        } catch (e: Throwable) { /* unsupported device/session: stay silent */ }
    }
    fun bandCount(): Int = try { eq?.numberOfBands?.toInt() ?: 5 } catch (e: Throwable) { 5 }
}

// ---- Ringtone maker: trim on-device with MediaExtractor + MediaMuxer ----
object RingtoneMaker {
    // Returns a user-facing message. Never throws.
    fun make(ctx: Context, src: File, startSec: Int, endSec: Int, title: String, setAsRingtone: Boolean): String {
        var extractor: MediaExtractor? = null; var muxer: MediaMuxer? = null
        val out = File(ctx.cacheDir, "ringtone-${System.currentTimeMillis()}.m4a")
        try {
            extractor = MediaExtractor(); extractor.setDataSource(src.absolutePath)
            var track = -1; var format: MediaFormat? = null
            for (i in 0 until extractor.trackCount) {
                val f = extractor.getTrackFormat(i)
                if (f.getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true) { track = i; format = f; break }
            }
            if (track < 0 || format == null) return "This song cannot be trimmed on this phone."
            extractor.selectTrack(track)
            muxer = MediaMuxer(out.absolutePath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
            val outTrack = muxer.addTrack(format); muxer.start()
            extractor.seekTo(startSec * 1_000_000L, MediaExtractor.SEEK_TO_CLOSEST_SYNC)
            val buf = java.nio.ByteBuffer.allocate(256 * 1024)
            val info = android.media.MediaCodec.BufferInfo()
            var wrote = 0
            while (true) {
                val size = extractor.readSampleData(buf, 0); if (size < 0) break
                val t = extractor.sampleTime; if (t > endSec * 1_000_000L) break
                info.offset = 0; info.size = size; info.presentationTimeUs = (t - startSec * 1_000_000L).coerceAtLeast(0)
                info.flags = extractor.sampleFlags
                muxer.writeSampleData(outTrack, buf, info); wrote++
                if (!extractor.advance()) break
            }
            muxer.stop(); muxer.release(); muxer = null
            if (wrote == 0 || out.length() == 0L) return "Could not make the ringtone. Try a different part of the song."
            // Save into the phone's Ringtones collection.
            val name = title.replace(Regex("[^\\p{L}\\p{N} -]"), "").trim().ifBlank { "YidMusic" } + " ringtone"
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, "$name.m4a")
                put(MediaStore.MediaColumns.MIME_TYPE, "audio/mp4")
                put(MediaStore.MediaColumns.TITLE, name)
                if (Build.VERSION.SDK_INT >= 29) {
                    put(MediaStore.MediaColumns.RELATIVE_PATH, "Ringtones")
                    put(MediaStore.Audio.Media.IS_RINGTONE, true)
                }
            }
            val uri = ctx.contentResolver.insert(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, values)
                ?: return "Ringtone saved in the app, but the phone would not add it to Ringtones."
            ctx.contentResolver.openOutputStream(uri)?.use { o -> out.inputStream().use { it.copyTo(o) } }
            if (setAsRingtone) {
                if (Build.VERSION.SDK_INT >= 23 && !Settings.System.canWrite(ctx)) {
                    ctx.startActivity(Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                        Uri.parse("package:" + ctx.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    return "Ringtone saved. Allow YidMusic to change settings, then tap Save as ringtone again to set it."
                }
                RingtoneManager.setActualDefaultRingtoneUri(ctx, RingtoneManager.TYPE_RINGTONE, uri)
                return "Ringtone saved and set as your ringtone."
            }
            return "Ringtone saved to your phone's Ringtones."
        } catch (e: Throwable) {
            return "Could not make the ringtone on this phone."
        } finally {
            try { muxer?.release() } catch (e: Throwable) {}
            try { extractor?.release() } catch (e: Throwable) {}
            try { out.delete() } catch (e: Throwable) {}
        }
    }
}

// ---- Home-screen widget: snapshot only, never network ----
class YidWidget : AppWidgetProvider() {
    override fun onUpdate(ctx: Context, mgr: AppWidgetManager, ids: IntArray) {
        for (id in ids) update(ctx, mgr, id)
    }
    companion object {
        fun refresh(ctx: Context) {
            try {
                val mgr = AppWidgetManager.getInstance(ctx)
                val ids = mgr.getAppWidgetIds(ComponentName(ctx, YidWidget::class.java))
                for (id in ids) update(ctx, mgr, id)
            } catch (e: Throwable) {}
        }
        private fun update(ctx: Context, mgr: AppWidgetManager, id: Int) {
            try {
                val p = ctx.getSharedPreferences("ymdata", Context.MODE_PRIVATE)
                val title = p.getString("widgetTitle", null)
                val views = RemoteViews(ctx.packageName, R.layout.widget_yidmusic)
                views.setTextViewText(R.id.widget_title, title ?: "YidMusic")
                views.setTextViewText(R.id.widget_artist, p.getString("widgetArtist", null) ?: "Tap to open")
                views.setTextViewText(R.id.widget_play, if (p.getBoolean("widgetPlaying", false)) "❚❚" else "▶")
                val coverPath = p.getString("widgetCover", null)
                val bmp = coverPath?.let { try { BitmapFactory.decodeFile(it) } catch (e: Throwable) { null } }
                if (bmp != null) views.setImageViewBitmap(R.id.widget_cover, bmp)
                else views.setImageViewResource(R.id.widget_cover, R.drawable.ic_launcher)
                fun pi(action: String, code: Int): PendingIntent {
                    val i = Intent(ctx, MainActivity::class.java).setAction(action)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    return PendingIntent.getActivity(ctx, code, i,
                        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
                }
                views.setOnClickPendingIntent(R.id.widget_root, pi("com.yidmusic.OPEN_PLAYER", 1))
                views.setOnClickPendingIntent(R.id.widget_play, pi("com.yidmusic.PLAY_PAUSE", 2))
                views.setOnClickPendingIntent(R.id.widget_next, pi("com.yidmusic.NEXT", 3))
                mgr.updateAppWidget(id, views)
            } catch (e: Throwable) {}
        }
    }
}

// ---- Smart downloads: manual policy engine on JobScheduler ----
// (No WorkManager dependency in this build; JobScheduler gives the same
// Wi-Fi / charging / idle constraints with zero extra libraries.)
class SmartDownloadJob : JobService() {
    override fun onStartJob(params: JobParameters?): Boolean {
        Thread {
            try { SmartDownloads.runOnce(this) } catch (e: Throwable) {}
            jobFinished(params, false)
        }.start()
        return true
    }
    override fun onStopJob(params: JobParameters?): Boolean = true
}

object SmartDownloads {
    fun schedule(ctx: Context) {
        try {
            val p = ctx.getSharedPreferences("ymdata", Context.MODE_PRIVATE)
            val js = ctx.getSystemService(JobScheduler::class.java) ?: return
            if (!p.getBoolean("smartDl", false)) { js.cancel(4242); return }
            val b = JobInfo.Builder(4242, ComponentName(ctx, SmartDownloadJob::class.java))
                .setPeriodic(6 * 60 * 60 * 1000L)
                .setPersisted(true)
                .setRequiredNetworkType(if (p.getBoolean("smartDlWifi", true))
                    JobInfo.NETWORK_TYPE_UNMETERED else JobInfo.NETWORK_TYPE_ANY)
            if (p.getBoolean("smartDlCharging", false)) b.setRequiresCharging(true)
            js.schedule(b.build())
        } catch (e: Throwable) {}
    }
    // Downloads liked + followed-new + chosen playlist songs up to the cap.
    // Manual downloads are never auto-deleted; only auto ones are evicted.
    fun runOnce(ctx: Context): Int {
        val p = ctx.getSharedPreferences("ymdata", Context.MODE_PRIVATE)
        if (!p.getBoolean("smartDl", false)) return 0
        val capBytes = p.getLong("smartDlCapMb", 2048) * 1024 * 1024
        val api = Api(ctx)
        if (api.cookieHeader().isBlank()) return 0
        val songs = api.loadSongsCached() ?: try { api.loadSongs() } catch (e: Throwable) { return 0 }
        val byId = songs.associateBy { it.id }
        val wanted = LinkedHashSet<String>()
        if (p.getBoolean("smartDlLiked", true))
            (p.getStringSet("liked", emptySet()) ?: emptySet()).forEach { wanted.add(it) }
        if (p.getBoolean("smartDlRecent", true))
            (p.getString("history", "") ?: "").split(",").filter { it.isNotBlank() }.take(30).forEach { wanted.add(it) }
        val followed = p.getStringSet("followed", emptySet()) ?: emptySet()
        if (p.getBoolean("smartDlFollowed", true) && followed.isNotEmpty())
            songs.filter { s -> s.artists.any { followed.contains(it) } }
                .sortedByDescending { it.added }.take(50).forEach { wanted.add(it.id) }
        try {
            val pls = JSONArray(p.getString("playlists", "[]") ?: "[]")
            for (i in 0 until pls.length()) {
                val pl = Playlist.fromJson(pls.getJSONObject(i))
                if (p.getBoolean("smartDlPl_" + pl.id, false)) wanted.addAll(pl.ids)
            }
        } catch (e: Throwable) {}
        val auto = (p.getStringSet("autoDownloaded", emptySet()) ?: emptySet()).toMutableSet()
        val downloaded = (p.getStringSet("downloaded", emptySet()) ?: emptySet()).toMutableSet()
        var done = 0
        for (id in wanted) {
            if (Downloads.size(ctx) >= capBytes) break
            val s = byId[id] ?: continue
            if (Downloads.has(ctx, id)) continue
            try {
                val tmp = File(Downloads.dir(ctx), "tmp-auto-" + System.currentTimeMillis())
                api.client.newCall(okhttp3.Request.Builder().url(s.streamUrl).build()).execute().use { r ->
                    if (!r.isSuccessful) throw Exception("HTTP ${r.code}")
                    tmp.outputStream().use { out -> r.body!!.byteStream().copyTo(out) }
                }
                if (tmp.length() == 0L) { tmp.delete(); continue }
                tmp.renameTo(Downloads.file(ctx, id))
                downloaded.add(id); auto.add(id); done++
            } catch (e: Throwable) { /* one failure never stops the rest */ }
        }
        // Evict oldest auto downloads over the cap; manual ones stay.
        if (Downloads.size(ctx) > capBytes) {
            val autoFiles = auto.map { it to Downloads.file(ctx, it) }
                .filter { it.second.exists() }.sortedBy { it.second.lastModified() }
            for ((id, f) in autoFiles) {
                if (Downloads.size(ctx) <= capBytes) break
                f.delete(); auto.remove(id); downloaded.remove(id)
            }
        }
        p.edit().putStringSet("autoDownloaded", auto).putStringSet("downloaded", downloaded).apply()
        return done
    }
}
