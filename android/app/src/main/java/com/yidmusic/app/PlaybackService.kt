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
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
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
        private val client: OkHttpClient = OkHttpClient.Builder()
            .addNetworkInterceptor { chain ->
                val host = chain.request().url.host
                if (host != BASE_HOST) throw IOException("Blocked address: $host")
                chain.proceed(chain.request())
            }
            .connectTimeout(20, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS).build()
        override fun createDataSource(): DataSource = OwnHttpDataSource(client, cookieProvider)
    }
}

class PlaybackService : MediaSessionService() {
    private var session: MediaSession? = null
    override fun onCreate() {
        super.onCreate()
        // Read the sign-in cookie fresh on every stream open: the service
        // starts before sign-in, so a cookie captured here would be empty
        // or stale and every song would fail/skip.
        val cookieProvider = { getSharedPreferences("ym", MODE_PRIVATE).getStringSet("cookies", emptySet())?.joinToString("; ") ?: "" }
        // Downloaded songs play from the phone itself; everything online goes
        // through the YidMusic-only source above.
        val dataSourceFactory = DefaultDataSource.Factory(this, OwnHttpDataSource.Factory(cookieProvider))
        val player = ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(dataSourceFactory))
            // Start as soon as a little audio is buffered; keep a healthy
            // buffer behind it so songs do not stall.
            .setLoadControl(DefaultLoadControl.Builder()
                .setBufferDurationsMs(10000, 30000, 500, 1000).build())
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
            .setHandleAudioBecomingNoisy(true)
            .build()
        val pi = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        session = MediaSession.Builder(this, player).setSessionActivity(pi).build()
    }
    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo) = session
    override fun onTaskRemoved(rootIntent: Intent?) {
        val p = session?.player
        if (p == null || !p.playWhenReady || p.mediaItemCount == 0) stopSelf()
    }
    override fun onDestroy() { session?.run { player.release(); release() }; session = null; super.onDestroy() }
}
