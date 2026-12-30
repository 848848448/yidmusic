package com.yidmusic.app

import android.app.PendingIntent
import android.content.Intent
import android.net.Uri
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.HttpDataSource
import androidx.media3.datasource.TransferListener
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaSession
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import org.json.JSONArray
import java.io.File
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.IOException
import java.io.InputStream
import java.util.concurrent.TimeUnit

// Playback loads media from YidMusic's own address only. This source refuses
// any other address up front and, through the network interceptor below,
// refuses a redirect to any other address as well — it is never followed.
// (Media3's stock HTTP source follows redirects to wherever they point.)
class OwnHttpDataSource(private val client: OkHttpClient, private val cookieProvider: () -> String) : HttpDataSource {
    private val listeners = ArrayList<TransferListener>()
    private val requestProperties = HashMap<String, String>()
    private var response: Response? = null
    private var stream: InputStream? = null
    private var spec: DataSpec? = null
    private var uri: Uri? = null
    private var remaining: Long = 0
    private var opened = false

    override fun addTransferListener(listener: TransferListener) { listeners.add(listener) }
    override fun setRequestProperty(name: String, value: String) { requestProperties[name] = value }
    override fun clearRequestProperty(name: String) { requestProperties.remove(name) }
    override fun clearAllRequestProperties() { requestProperties.clear() }
    override fun getUri(): Uri? = uri
    override fun getResponseCode(): Int = response?.code ?: -1
    override fun getResponseHeaders(): Map<String, List<String>> =
        response?.headers?.toMultimap() ?: emptyMap()

    override fun open(dataSpec: DataSpec): Long {
        closeQuietly()
        spec = dataSpec
        if (dataSpec.uri.host != BASE_HOST) {
            throw HttpDataSource.HttpDataSourceException(
                "Blocked address: ${dataSpec.uri.host}", dataSpec,
                HttpDataSource.HttpDataSourceException.TYPE_OPEN)
        }
        val b = Request.Builder().url(dataSpec.uri.toString())
            .header("User-Agent", "YidMusic Android")
        val cookie = cookieProvider(); if (cookie.isNotBlank()) b.header("Cookie", cookie)
        for ((k, v) in requestProperties) b.header(k, v)
        for ((k, v) in dataSpec.httpRequestHeaders) b.header(k, v)
        if (!dataSpec.isFlagSet(DataSpec.FLAG_ALLOW_GZIP)) b.header("Accept-Encoding", "identity")
        if (dataSpec.position != 0L || dataSpec.length != C.LENGTH_UNSET.toLong()) {
            val end = if (dataSpec.length == C.LENGTH_UNSET.toLong()) ""
                else (dataSpec.position + dataSpec.length - 1).toString()
            b.header("Range", "bytes=${dataSpec.position}-$end")
        }
        for (l in listeners) l.onTransferInitializing(this, dataSpec, false)
        val resp = try {
            client.newCall(b.build()).execute()
        } catch (e: IOException) {
            throw HttpDataSource.HttpDataSourceException.createForIOException(
                e, dataSpec, HttpDataSource.HttpDataSourceException.TYPE_OPEN)
        }
        response = resp
        uri = Uri.parse(resp.request.url.toString())
        if (!resp.isSuccessful) {
            val code = resp.code
            val headers = resp.headers.toMultimap()
            val message = resp.message
            closeQuietly()
            throw HttpDataSource.InvalidResponseCodeException(
                code, message, null, headers, dataSpec, ByteArray(0))
        }
        val body = resp.body ?: throw HttpDataSource.HttpDataSourceException(
            "Empty response", dataSpec, HttpDataSource.HttpDataSourceException.TYPE_OPEN)
        stream = body.byteStream()
        var contentLength = body.contentLength()
        // If the server ignored the Range request and sent the whole file,
        // skip ahead to where playback asked to start.
        if (dataSpec.position != 0L && resp.code == 200) {
            var toSkip = dataSpec.position
            val buf = ByteArray(8192)
            while (toSkip > 0) {
                val n = stream!!.read(buf, 0, minOf(buf.size.toLong(), toSkip).toInt())
                if (n == -1) break
                toSkip -= n
            }
            if (contentLength != -1L) contentLength -= dataSpec.position
        }
        remaining = when {
            dataSpec.length != C.LENGTH_UNSET.toLong() -> dataSpec.length
            contentLength != -1L -> contentLength
            else -> C.LENGTH_UNSET.toLong()
        }
        opened = true
        for (l in listeners) l.onTransferStart(this, dataSpec, false)
        return remaining
    }

    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (length == 0) return 0
        if (remaining == 0L) return C.RESULT_END_OF_INPUT
        val toRead = if (remaining == C.LENGTH_UNSET.toLong()) length
            else minOf(length.toLong(), remaining).toInt()
        val n = try {
            stream!!.read(buffer, offset, toRead)
        } catch (e: IOException) {
            throw HttpDataSource.HttpDataSourceException.createForIOException(
                e, spec!!, HttpDataSource.HttpDataSourceException.TYPE_READ)
        }
        if (n == -1) {
            if (remaining != C.LENGTH_UNSET.toLong()) remaining = 0
            return C.RESULT_END_OF_INPUT
        }
        if (remaining != C.LENGTH_UNSET.toLong()) remaining -= n
        for (l in listeners) l.onBytesTransferred(this, spec!!, false, n)
        return n
    }

    private fun closeQuietly() {
        try { stream?.close() } catch (e: Exception) {}
        try { response?.close() } catch (e: Exception) {}
        stream = null; response = null
    }

    override fun close() {
        val wasOpened = opened
        opened = false
        closeQuietly()
        uri = null
        if (wasOpened) for (l in listeners) l.onTransferEnd(this, spec!!, false)
    }

    class Factory(private val cookieProvider: () -> String) : DataSource.Factory {
        override fun createDataSource(): DataSource = OwnHttpDataSource(sharedClient, cookieProvider)
        companion object {
            // One shared client/pool for every player (local + service), so a
            // song tap reuses a warm TLS connection instead of handshaking.
            // Short read timeout on purpose: a stream that delivers no bytes
            // for 15s is dead -- error out and let the app reopen it (the
            // prefix cache is warm by then) instead of buffering silently
            // for a minute. Normal streaming reads bytes constantly, and a
            // full buffer pauses loading by closing the source, so 15s of
            // true silence never happens on a healthy play.
            val sharedClient: OkHttpClient = OkHttpClient.Builder()
                .addNetworkInterceptor { chain ->
                    val host = chain.request().url.host
                    if (host != BASE_HOST) throw IOException("Blocked address: $host")
                    chain.proceed(chain.request())
                }
                .connectTimeout(10, TimeUnit.SECONDS).readTimeout(15, TimeUnit.SECONDS)
                .pingInterval(10, TimeUnit.SECONDS).build()
        }
    }
}

// A song that is not ready on the server answers 409 ("not copied
// yet"). Media3's default policy does not list 409 as final, so it
// retried the same dead stream 3 times with backoff before the app
// ever heard an error -- and every watchdog reopen reset that count,
// stretching one unplayable song to ~50s of silence (QA run12).
// 404/409/410/416 are final here: fail at once and let the app skip
// to the next song. Transient errors retry once, quickly; the app's
// own error handler decides after that.
class FastLoadErrorPolicy : DefaultLoadErrorHandlingPolicy(1) {
    override fun getRetryDelayMsFor(
        loadErrorInfo: LoadErrorHandlingPolicy.LoadErrorInfo
    ): Long {
        var e: Throwable? = loadErrorInfo.exception
        while (e != null) {
            if (e is HttpDataSource.InvalidResponseCodeException &&
                e.responseCode in intArrayOf(404, 409, 410, 416))
                return C.TIME_UNSET
            e = e.cause
        }
        val delay = super.getRetryDelayMsFor(loadErrorInfo)
        return if (delay == C.TIME_UNSET) delay else minOf(delay, 500L)
    }
}

// Guarded MediaLibraryService for Android Auto + notification playback.
// Highest crash risk in the app, so: (1) the in-Activity player stays the
// default and never waits on this service; (2) onCreate is fully guarded —
// any failure stops the service and the app keeps working without it;
// (3) a kill switch (Settings > Android Auto, or the serviceBroken flag
// after a failed controller connect) disables the component entirely.
class PlaybackService : MediaLibraryService() {
    private var session: MediaLibrarySession? = null
    private var catalog: List<Triple<String, String, String>> = emptyList() // id,title,artist
    override fun onCreate() {
        try {
            super.onCreate()
            val prefs = getSharedPreferences("ymdata", MODE_PRIVATE)
            if (prefs.getBoolean("serviceBroken", false) && !prefs.getBoolean("autoService", false)) {
                stopSelf(); return
            }
            val cookieProvider = { getSharedPreferences("ym", MODE_PRIVATE).getStringSet("cookies", emptySet())?.joinToString("; ") ?: "" }
            val dataSourceFactory = DefaultDataSource.Factory(this, OwnHttpDataSource.Factory(cookieProvider))
            val player = ExoPlayer.Builder(this)
                .setMediaSourceFactory(DefaultMediaSourceFactory(dataSourceFactory)
                    .setLoadErrorHandlingPolicy(FastLoadErrorPolicy()))
                .setLoadControl(DefaultLoadControl.Builder()
                    .setBufferDurationsMs(6000, 30000, 250, 600).build())
                .setWakeMode(C.WAKE_MODE_NETWORK)
                .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
                .setHandleAudioBecomingNoisy(true)
                .build()
            val pi = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            loadCatalog()
            session = MediaLibrarySession.Builder(this, player, LibraryCallback())
                .setSessionActivity(pi).build()
        } catch (e: Throwable) {
            try {
                File(filesDir, "last_crash.txt").writeText("YidMusic service start failed\n" + e.stackTraceToString().take(4000))
                getSharedPreferences("ymdata", MODE_PRIVATE).edit().putBoolean("serviceBroken", true).apply()
            } catch (x: Throwable) {}
            try { stopSelf() } catch (x: Throwable) {}
        }
    }
    private fun loadCatalog() {
        try {
            val f = File(cacheDir, "catalog.json"); if (!f.exists()) return
            val arr = JSONArray(f.readText()); val out = ArrayList<Triple<String, String, String>>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.str("id") ?: continue
                out.add(Triple(id, o.strOr("title", "Song"), o.strOr("artist", "")))
            }
            catalog = out
        } catch (e: Throwable) { catalog = emptyList() }
    }
    private fun item(id: String, title: String, artist: String, playable: Boolean, browsable: Boolean): MediaItem {
        val meta = MediaMetadata.Builder().setTitle(title).setArtist(artist)
            .setIsPlayable(playable).setIsBrowsable(browsable).build()
        val b = MediaItem.Builder().setMediaId(id).setMediaMetadata(meta)
        if (playable) b.setUri(Uri.parse("$BASE/api/stream/" + Uri.encode(id)))
        return b.build()
    }
    private inner class LibraryCallback : MediaLibrarySession.Callback {
        override fun onGetLibraryRoot(session: MediaLibrarySession, browser: MediaSession.ControllerInfo,
                                      params: LibraryParams?): ListenableFuture<LibraryResult<MediaItem>> =
            Futures.immediateFuture(LibraryResult.ofItem(
                item("root", "YidMusic", "", playable = false, browsable = true), params))
        override fun onGetChildren(session: MediaLibrarySession, browser: MediaSession.ControllerInfo,
                                   parentId: String, page: Int, pageSize: Int,
                                   params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
            if (catalog.isEmpty()) loadCatalog()
            val signedIn = getSharedPreferences("ym", MODE_PRIVATE)
                .getStringSet("cookies", emptySet())?.isNotEmpty() == true
            val items: List<MediaItem> = when {
                !signedIn -> listOf(item("signin", "Open YidMusic on your phone to sign in", "", false, false))
                parentId == "root" -> listOf(
                    item("new", "New releases", "", false, true),
                    item("songs", "Songs", "", false, true),
                    item("liked", "Liked music", "", false, true),
                    item("downloads", "Downloads", "", false, true))
                parentId == "liked" -> {
                    val liked = getSharedPreferences("ymdata", MODE_PRIVATE).getStringSet("liked", emptySet()) ?: emptySet()
                    catalog.filter { liked.contains(it.first) }.take(100).map { item(it.first, it.second, it.third, true, false) }
                }
                parentId == "downloads" -> {
                    val dl = getSharedPreferences("ymdata", MODE_PRIVATE).getStringSet("downloaded", emptySet()) ?: emptySet()
                    catalog.filter { dl.contains(it.first) }.take(100).map { item(it.first, it.second, it.third, true, false) }
                }
                else -> catalog.take(100).map { item(it.first, it.second, it.third, true, false) }
            }
            return Futures.immediateFuture(LibraryResult.ofItemList(ImmutableList.copyOf(items), params))
        }
        override fun onSearch(session: MediaLibrarySession, browser: MediaSession.ControllerInfo,
                              query: String, params: LibraryParams?): ListenableFuture<LibraryResult<Void>> {
            session.notifySearchResultChanged(browser, query, search(query).size, params)
            return Futures.immediateFuture(LibraryResult.ofVoid())
        }
        override fun onGetSearchResult(session: MediaLibrarySession, browser: MediaSession.ControllerInfo,
                                       query: String, page: Int, pageSize: Int,
                                       params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> =
            Futures.immediateFuture(LibraryResult.ofItemList(ImmutableList.copyOf(search(query)), params))
        private fun search(query: String): List<MediaItem> {
            if (catalog.isEmpty()) loadCatalog()
            val q = query.lowercase()
            return catalog.filter { it.second.lowercase().contains(q) || it.third.lowercase().contains(q) }
                .take(50).map { item(it.first, it.second, it.third, true, false) }
        }
        override fun onAddMediaItems(mediaSession: MediaSession, controller: MediaSession.ControllerInfo,
                                     mediaItems: MutableList<MediaItem>): ListenableFuture<MutableList<MediaItem>> {
            // Auto hands back ids only; attach the real stream address here.
            val resolved = mediaItems.map { mi ->
                if (mi.localConfiguration != null) mi
                else mi.buildUpon().setUri(Uri.parse("$BASE/api/stream/" + Uri.encode(mi.mediaId))).build()
            }.toMutableList()
            return Futures.immediateFuture(resolved)
        }
    }
    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo) = session
    override fun onTaskRemoved(rootIntent: Intent?) {
        val p = session?.player
        if (p == null || !p.playWhenReady || p.mediaItemCount == 0) stopSelf()
    }
    override fun onDestroy() {
        try { session?.run { player.release(); release() } } catch (e: Throwable) {}
        session = null; super.onDestroy()
    }
}
