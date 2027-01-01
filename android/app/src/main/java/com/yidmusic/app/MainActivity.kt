package com.yidmusic.app

import android.Manifest
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.*
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.*
import android.text.InputType
import android.util.Log
import android.view.*
import android.widget.*
import androidx.activity.ComponentActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.credentials.*
import androidx.credentials.exceptions.GetCredentialException
import androidx.media3.common.*
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.ui.PlayerView
import androidx.media3.session.MediaController
import androidx.media3.session.MediaSession
import androidx.media3.session.SessionToken
import android.content.ComponentName
import androidx.recyclerview.widget.GridLayoutManager
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.PagerSnapHelper
import androidx.recyclerview.widget.RecyclerView
import com.google.android.libraries.identity.googleid.*
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import kotlin.math.abs

val BG = DS.BG; val CARD = DS.SURFACE; val CHIP = DS.SURFACE2
val MUT = DS.MUTED; val RED = DS.RED
const val FEEDBACK_UI = true // owner approved feedback pictures 2026-12-29; email notify NOT enabled

class MainActivity : ComponentActivity() {
    private lateinit var api: Api
    private val exec = Executors.newCachedThreadPool()
    private val imgExec = Executors.newFixedThreadPool(2) { r ->
        Thread(r, "ym-img").apply { priority = Thread.MIN_PRIORITY + 1 } }
    private val ui = Handler(Looper.getMainLooper())
    private var user: User? = null
    // Bumped on every sign-in/out: a slow startup /api/auth/me answer
    // from before the user signed in must never throw them back to
    // the sign-in gate (QA run11: gate kept reappearing mid-run).
    @Volatile private var authGen = 0
    private lateinit var root: FrameLayout
    private lateinit var content: FrameLayout
    private lateinit var mini: LinearLayout
    private lateinit var bottomBar: LinearLayout
    private lateinit var topBar: LinearLayout
    private var tab = "home"
    private var controller: Player? = null
    private var mediaSession: MediaSession? = null
    private var lastPlaybackLogAt = 0L
    // Cheap true playback state for QA/headset debugging: one log
    // line on every change plus a 2s heartbeat while playing.
    // Hierarchy dumps during playback cost ~5s and showed the stale
    // underlay (QA47-49); this line is the real player state.
    private fun logPlayback(force: Boolean = false) {
        val c = controller ?: return
        val now = System.currentTimeMillis()
        if (!force && now - lastPlaybackLogAt < 2000) return
        lastPlaybackLogAt = now
        val st = when {
            userPaused -> 2
            c.isPlaying -> 3
            c.playbackState == Player.STATE_BUFFERING -> 6
            c.playbackState == Player.STATE_READY -> 2
            else -> 0 }
        val title = currentSong()?.title ?: ""
        Log.i("YidMusic", "playback state=$st pos=${c.currentPosition} title=$title")
    }
    private var queue: List<Song> = emptyList()
    private var queueIndex = -1
    private var shuffleOn = false; private var repeatMode = Player.REPEAT_MODE_OFF
    private var playerOverlay: FrameLayout? = null
    private var videoMode = false
    private val prefs by lazy { getSharedPreferences("ymdata", MODE_PRIVATE) }
    private fun setOf(k: String) = (prefs.getStringSet(k, emptySet()) ?: emptySet()).toMutableSet()
    private fun saveSet(k: String, v: Set<String>) = prefs.edit().putStringSet(k, v).apply()
    private var liked = mutableSetOf<String>(); private var disliked = mutableSetOf<String>()
    private var saved = mutableSetOf<String>(); private var downloaded = mutableSetOf<String>()
    private var history = mutableListOf<String>()
    private val imgCache = object : android.util.LruCache<String, Bitmap>(12 * 1024 * 1024) {
        override fun sizeOf(k: String, v: Bitmap) = v.byteCount
    }
    private var presenceTimer: Runnable? = null
    // True only when the listener deliberately paused (play/pause
    // control, cover tap, sleep/clip end, remote). A fresh tap /
    // Samples card clears it, so openPlayer can re-assert play
    // if attaching the video surface or a focus blip paused the
    // start the listener just asked for (QA run21 Samples:
    // ready, buffered 53s, position stuck, pwr false).
    private var userPaused = false
    private var retriedId: String? = null
    // Consecutive unplayable songs skipped without one starting; capped
    // so a run of not-yet-copied songs cannot cascade through the
    // whole queue. Reset by a user tap and by any song actually playing.
    private var consecutiveSkips = 0
    // Shared start-stall state. The Handler watchdog, player tick and
    // mini ticker all drive checkStartStall(), so one ticker dying or
    // being starved cannot leave a fresh song buffering forever
    // (run23: buffering, buffered 0s, skips 0 for the full verify).
    private var stallGen = -1
    private var stallId: String? = null
    private var stallStartedAt = 0L
    private var stallReopened = false
    private var stallChecks = 0
    // Last position seen by the start watchdog and when it last
    // increased. isPlaying alone must never disarm the watchdog:
    // QA run 52967103868 sat at position 0:00 for the full 20s
    // verify with state "playing", buffered 72s and Pause shown,
    // because the old disarm trusted isPlaying and nothing ever
    // recovered a ready-but-frozen start.
    private var stallLastPos = -1L
    private var stallPosChangedAt = 0L
    private var miniProgress: View? = null
    private var miniTicker: Runnable? = null
    private var lastMiniKey: String? = null
    private val backStack = mutableListOf<() -> Unit>()
    private var currentPage: (() -> Unit)? = null
    private var pageGen = 0
    private var searchDebounce: Runnable? = null
    private var searchGen = 0
    private val normCache = java.util.concurrent.ConcurrentHashMap<String,String>()

    fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
    fun bg(c: Int, r: Int = 0) = GradientDrawable().apply { setColor(c); cornerRadius = dp(r).toFloat() }
    fun tv(t: String, size: Float = DS.T_BODY, color: Int = DS.TEXT, bold: Boolean = false, lines: Int = 1) = TextView(this).apply {
        text = t; textSize = size; setTextColor(color)
        typeface = if (bold) Typeface.create("sans-serif-medium", Typeface.NORMAL) else Typeface.create("sans-serif", Typeface.NORMAL)
        maxLines = lines; ellipsize = android.text.TextUtils.TruncateAt.END
        // Rows stay left-to-right like normal apps, even for Hebrew titles:
        // title and subtitle sit together on the left, never split apart.
        layoutDirection = View.LAYOUT_DIRECTION_LTR
        textDirection = View.TEXT_DIRECTION_LTR
        textAlignment = View.TEXT_ALIGNMENT_VIEW_START
        gravity = Gravity.LEFT or Gravity.CENTER_VERTICAL
        includeFontPadding = false
        setLineSpacing(0f, 1.12f)
    }
    fun toast(m: String) = ui.post { Toast.makeText(this, m, Toast.LENGTH_SHORT).show() }
    fun screenDp() = (resources.displayMetrics.widthPixels / resources.displayMetrics.density).toInt()
    fun screenHDp() = (resources.displayMetrics.heightPixels / resources.displayMetrics.density).toInt()
    // Text blocks sized in dp must grow with the system font size, or large
    // fonts get clipped inside fixed-height card titles.
    fun fontScale() = resources.configuration.fontScale.coerceIn(0.85f, 1.6f)
    fun textH(base: Int) = (base * fontScale()).toInt()
    fun shelfCardW() = minOf(164, (screenDp() - DS.PAGE * 2 - DS.GAP) / 2)
    fun shelfWideW() = minOf(248, screenDp() - 64)
    // Side padding that keeps reading content at a sane width on large
    // phones and in landscape instead of stretching edge to edge.
    fun contentSide(maxContent: Int = 560) = maxOf(DS.PAGE, (screenDp() - maxContent) / 2)
    fun ripple(borderless: Boolean = false): android.graphics.drawable.Drawable? {
        val attr = if (borderless) android.R.attr.selectableItemBackgroundBorderless
                   else android.R.attr.selectableItemBackground
        val ta = obtainStyledAttributes(intArrayOf(attr))
        val d = ta.getDrawable(0); ta.recycle(); return d
    }
    fun View.tappable() { isClickable = true; foreground = ripple() }
    // No tap may ever throw the listener out of the app: every click in
    // the app goes through here, and a failure is saved + shown, not fatal.
    fun View.safeClick(block: () -> Unit) {
        isClickable = true; isFocusable = true
        setOnClickListener {
            try { block() } catch (e: Throwable) {
                try {
                    val sw = java.io.StringWriter(); e.printStackTrace(java.io.PrintWriter(sw))
                    File(filesDir, "last_crash.txt").writeText(
                        "YidMusic " + BuildConfig.VERSION_NAME + " tap error " +
                        java.util.Date().toString() + "\n" + sw.toString().take(6000))
                } catch (x: Throwable) {}
                toast("Something went wrong. Try again.")
            }
        }
    }
    fun divider(): View = View(this).apply {
        setBackgroundColor(DS.DIVIDER)
        layoutParams = LinearLayout.LayoutParams(-1, 1)
    }
    // Covers: neutral dark tile with a quiet music/person symbol until the
    // real cover fades in — never a saturated initials tile, never another
    // item's cover. Memory + disk cache, downsampled to the exact size shown.
    fun img(url: String?, w: Int, h: Int, radius: Int = DS.R_CARD, label: String = "",
            placeholder: Icon = Icon.MUSIC, fit: Boolean = false): FrameLayout {
        val frame = FrameLayout(this)
        frame.layoutParams = LinearLayout.LayoutParams(dp(w), dp(h))
        frame.background = GradientDrawable(GradientDrawable.Orientation.TL_BR,
            intArrayOf(Color.parseColor("#2B2B2B"), Color.parseColor("#191919"))).apply {
            cornerRadius = dp(radius).toFloat() }
        frame.clipToOutline = true; frame.outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(v: View, o: Outline) = o.setRoundRect(0, 0, v.width, v.height, dp(radius).toFloat())
        }
        val ph = IconView(this, placeholder, DS.FAINT, (minOf(w, h) * 0.36f).toInt().coerceIn(18, 56))
        frame.addView(ph, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        val iv = ImageView(this); iv.scaleType = if (fit) ImageView.ScaleType.FIT_CENTER else ImageView.ScaleType.CENTER_CROP
        frame.addView(iv, FrameLayout.LayoutParams(-1, -1))
        if (!url.isNullOrBlank()) {
            // Load only once on screen: covers built for a page that
            // is replaced before attaching never burn network/decode
            // ahead of the visible page or a song start.
            if (frame.isAttachedToWindow) loadImg(url, iv, dp(w), dp(h))
            else frame.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
                override fun onViewAttachedToWindow(v: View) {
                    v.removeOnAttachStateChangeListener(this)
                    loadImg(url, iv, dp(w), dp(h))
                }
                override fun onViewDetachedFromWindow(v: View) {}
            })
        }
        return frame
    }
    // In-flight cover loads by key: every page rebuild used to enqueue
    // a fresh download+decode for every cover not yet in the memory
    // cache, so after a few tab/chip/search visits hundreds of stale
    // decodes queued on 4 threads and starved taps (QA runs 24-30:
    // bottom tour fine, then every tap dead). One load per key;
    // later views for the same cover join it, detached views drop.
    private val imgInFlight = HashMap<String, MutableList<java.lang.ref.WeakReference<ImageView>>>()
    fun loadImg(url: String, iv: ImageView, targetW: Int = 400, targetH: Int = 400) {
        val key = "$url@$targetW"
        imgCache.get(key)?.let { iv.setImageBitmap(it); return }
        iv.tag = key
        synchronized(imgInFlight) {
            val waiting = imgInFlight[key]
            if (waiting != null) { waiting.add(java.lang.ref.WeakReference(iv)); return }
            // Cap in-flight covers: a page with 60 covers must not
            // queue 60 downloads/decodes that flood the main thread
            // with bitmap uploads and starve taps/dumps (run33).
            if (imgInFlight.size >= 10) return
            imgInFlight[key] = mutableListOf(java.lang.ref.WeakReference(iv))
        }
        imgExec.execute {
            try {
                val dir = File(cacheDir, "img").apply { mkdirs() }
                val disk = File(dir, Integer.toHexString(url.hashCode()) + ".jpg")
                val bytes = if (disk.exists() && disk.length() > 0) disk.readBytes() else {
                    val b = api.client.newCall(Request.Builder().url(url).build()).execute().use { r ->
                        if (!r.isSuccessful) null else r.body?.bytes() } ?: run {
                        synchronized(imgInFlight) { imgInFlight.remove(key) }; return@execute }
                    try {
                        disk.writeBytes(b)
                        val files = dir.listFiles()
                        if (files != null && files.size > 600)
                            files.sortedBy { it.lastModified() }.take(150).forEach { it.delete() }
                    } catch (e: Exception) {}
                    b
                }
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
                // Cap decoded size: full-screen Samples covers must not
                // allocate multi-megabyte bitmaps on small phones.
                val capW = minOf(targetW, 720); val capH = minOf(targetH, 720)
                var sample = 1
                while (bounds.outWidth / (sample * 2) >= capW && bounds.outHeight / (sample * 2) >= capH) sample *= 2
                while (bounds.outWidth / sample > 1440 || bounds.outHeight / sample > 1440) sample *= 2
                val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size,
                    BitmapFactory.Options().apply { inSampleSize = sample }) ?: run {
                        synchronized(imgInFlight) { imgInFlight.remove(key) }; return@execute }
                imgCache.put(key, bmp)
                val targets = synchronized(imgInFlight) { imgInFlight.remove(key) } ?: emptyList()
                ui.post {
                    // No per-cover fade: dozens of concurrent alpha
                    // animators keep the UI non-idle and starve taps
                    // and accessibility dumps on slow phones.
                    for (ref in targets) ref.get()?.let { if (it.tag == key) it.setImageBitmap(bmp) }
                }
            } catch (e: Exception) {
                synchronized(imgInFlight) { imgInFlight.remove(key) }
            }
        }
    }
    fun circleImg(url: String?, size: Int, label: String = ""): FrameLayout =
        img(url, size, size, size / 2, label, Icon.PERSON)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        installCrashCapture()
        api = Api(this)
        liked = setOf("liked"); disliked = setOf("disliked"); saved = setOf("saved"); downloaded = setOf("downloaded")
        history = (prefs.getString("history", "") ?: "").split(",").filter { it.isNotBlank() }.toMutableList()
        loadAdditions()
        root = FrameLayout(this); root.setBackgroundColor(BG)
        root.layoutDirection = View.LAYOUT_DIRECTION_LTR
        root.isFocusable = true; root.isFocusableInTouchMode = true
        // Keep every screen clear of the status bar, gesture/nav bar and
        // display cutout on every phone shape.
        root.setOnApplyWindowInsetsListener { v, insets ->
            val bars = if (Build.VERSION.SDK_INT >= 30)
                insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
            else @Suppress("DEPRECATION") android.graphics.Insets.of(
                insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        setContentView(root)
        handleIntent(intent)
        root.requestApplyInsets()
        val cachedName = prefs.getString("userName", null)
        val cachedEmail = prefs.getString("userEmail", null)
        if (cachedName != null && cachedEmail != null && api.cookieHeader().isNotBlank()) {
            user = User(cachedName, cachedEmail, null, null)
            enterApp()
        } else showSplash()
        initPlayer()
        val genAtStart = authGen
        exec.execute {
            try {
                var (u, data, _) = api.me()
                if (u == null && api.cookieHeader().isNotBlank()) { Thread.sleep(1500); val r = api.me(); u = r.first; data = r.second }
                ui.post {
                    if (genAtStart != authGen) { /* signed in/out since: stale answer */ }
                    else if (u == null) { if (user != null || cachedName == null) {
                        user = null; controller?.stop(); controller?.clearMediaItems(); queue = emptyList()
                        prefs.edit().remove("userName").remove("userEmail").apply(); showSignIn() } }
                    else {
                        val first = user == null
                        user = u; rememberUser(u); applyData(data)
                        if (first) enterApp() else refreshMini()
                    }
                }
            } catch (e: Exception) {
                if (user == null) ui.post { showSignIn("No connection. Check your internet and try again.") }
            }
        }
    }
    override fun onDestroy() { try { mediaSession?.release() } catch (e: Throwable) {}; mediaSession = null; try { controller?.release() } catch (e: Throwable) {}; controller = null; super.onDestroy() }
    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) {
        super.onConfigurationChanged(newConfig)
        // Rotation, split-screen, font-size or display-size change: rebuild
        // the visible screen at the new size instead of keeping stale widths.
        root.post {
            root.requestApplyInsets()
            if (::bottomBar.isInitialized && user != null) {
                buildBottomBar(); refreshMini()
                if (playerOverlay != null) openPlayer(false)
                else currentPage?.invoke() ?: showTab(tab)
            } else if (user == null) showSignIn()
        }
    }
    private fun rememberUser(u: User) {
        prefs.edit().putString("userName", u.name).putString("userEmail", u.email).apply()
    }
    private fun applyData(data: JSONObject?) {
        if (data == null) return
        fun arr(k: String) = data.optJSONArray(k)?.let { a -> (0 until a.length()).map { a.optString(it) }.toMutableSet() }
        arr("liked")?.let { liked = it }; arr("disliked")?.let { disliked = it }
        arr("savedLib")?.let { saved = it }
        data.optJSONArray("history")?.let { a -> history = (0 until a.length()).map { a.optString(it) }.toMutableList() }
        data.optJSONArray("followed")?.let { a -> followed = (0 until a.length()).map { a.optString(it) }.toMutableSet(); saveSet("followed", followed) }
        data.optJSONArray("playlists")?.let { a ->
            val remote = (0 until a.length()).mapNotNull { i -> a.optJSONObject(i)?.let { Playlist.fromJson(it) } }
            if (remote.isNotEmpty()) {
                val localIds = playlists.map { it.id }.toSet()
                playlists = (playlists + remote.filter { !localIds.contains(it.id) }).toMutableList()
                savePlaylists()
            }
        }
    }
    private fun sync() {
        saveSet("liked", liked); saveSet("disliked", disliked); saveSet("saved", saved); saveSet("downloaded", downloaded)
        saveSet("followed", followed); savePlaylists()
        prefs.edit().putString("history", history.take(200).joinToString(",")).apply()
        val now = System.currentTimeMillis()
        if (now - lastSyncAt < 15000) return // server write is a full index pin; batch it
        lastSyncAt = now
        val pls = JSONArray(); playlists.forEach { pls.put(it.toJson()) }
        exec.execute { api.syncData(JSONObject()
            .put("liked", JSONArray(liked)).put("disliked", JSONArray(disliked))
            .put("history", JSONArray(history.take(200))).put("savedLib", JSONArray(saved))
            .put("followed", JSONArray(followed)).put("playlists", pls)) }
    }
    // Playback runs in this screen with a plain player. The separate
    // service/controller/notification path kept throwing the listener out
    // of the app when a song was tapped, so it is gone: every step here is
    // guarded and a failure shows a message instead of closing the app.
    private fun initPlayer() {
        if (controller != null) return
        // Android Auto service path: only when the owner turned it on, with a
        // 3-second timeout and automatic fallback to the in-Activity player.
        // Playback never waits on the service to start.
        if (prefBool("autoService", false) && !prefBool("serviceBroken", false) && servicePlayer == null) {
            try {
                val token = SessionToken(this, ComponentName(this, PlaybackService::class.java))
                val future = MediaController.Builder(this, token).buildAsync()
                var settled = false
                future.addListener({
                    try {
                        val mc = future.get()
                        if (!settled) { settled = true; servicePlayer = mc; controller = mc; attachPlayerListener(mc) }
                    } catch (e: Throwable) {
                        if (!settled) { settled = true
                            prefs.edit().putBoolean("serviceBroken", true).apply(); initLocalPlayer() }
                    }
                }, androidx.core.content.ContextCompat.getMainExecutor(this))
                ui.postDelayed({
                    if (!settled) { settled = true
                        prefs.edit().putBoolean("serviceBroken", true).apply(); initLocalPlayer() }
                }, 3000)
                return
            } catch (e: Throwable) {
                prefs.edit().putBoolean("serviceBroken", true).apply()
            }
        }
        initLocalPlayer()
    }
    // Pause is offered whenever playback is wanted (playing OR buffering):
    // a buffering song showing Play reads as paused/stopped, and tapping
    // it would pause the very start the listener is waiting for.
    private fun wantsPlay(): Boolean {
        val c = controller ?: return false
        return c.playWhenReady && c.playbackState != Player.STATE_ENDED
    }
    // Player-control label: a just-tapped song is still pending
    // (player opened before playQueue ran, previous song paused),
    // but it is playing as far as the listener is concerned. The
    // tick/refresh sync must not flip its Pause back to Play.
    private fun playerWantsPlay(): Boolean =
        wantsPlay() || (!userPaused && pendingSong != null)
    // Deliberate pause/play, synchronously: userPaused is set BEFORE
    // the player is told, and the controls relabel in the same frame.
    // It used to be set only from the playWhenReady listener (reason
    // permitting), while tickPlayerLoop auto-resumed any ready player
    // with userPaused still false -- so a tapped Pause could be undone
    // within 500ms and Play never appeared (QA run 53019185087), and
    // sleep/clip pauses were undone the same way.
    private fun pausePlayback() {
        userPaused = true
        try { controller?.pause() } catch (e: Throwable) {}
        logPlayback(force = true)
        refreshPlayer(); ui.post { refreshMini() }
    }
    private fun resumePlayback() {
        userPaused = false
        try { controller?.volume = 1f; controller?.play() } catch (e: Throwable) {}
        logPlayback(force = true)
        refreshPlayer(); ui.post { refreshMini() }
    }
    private fun togglePlayback() {
        if (playerWantsPlay()) pausePlayback() else resumePlayback()
    }
    private fun playbackStateLabel(): String {
        val c = controller ?: return "Playback state: no player"
        val st = when (c.playbackState) {
            Player.STATE_BUFFERING -> "buffering"
            Player.STATE_READY -> if (c.isPlaying) "playing" else "ready"
            Player.STATE_ENDED -> "ended"
            else -> "idle"
        }
        // Stable text: no tick counters/ages. This description used to
        // change on every 500ms tick, flooding accessibility events and
        // keeping the hierarchy permanently non-idle, so every dump
        // (and the measured tap-to-playing time) paid for it.
        return "Playback state: $st skips $consecutiveSkips queue $queueIndex/${queue.size} items ${c.mediaItemCount} pwr ${c.playWhenReady} up $userPaused"
    }
    private fun attachPlayerListener(player: Player) {
        player.addListener(object : Player.Listener {
            override fun onMediaItemTransition(item: MediaItem?, reason: Int) {
                try {
                    val id = item?.mediaId; queueIndex = queue.indexOfFirst { it.id == id }
                    if (pendingSong?.id == id) pendingSong = null
                    if (id != null) { history.remove(id); history.add(0, id); sync() }
                    logPlayback(force = true)
                    extendWindow(); refreshMini(); refreshPlayer()
                } catch (e: Throwable) {}
            }
            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
                try {
                    // Only a deliberate user pause counts. Audio-focus
                    // loss / becoming-noisy / remote pauses also flip
                    // playWhenReady, and marking those userPaused made
                    // checkStartStall disarm itself at once -- QA43 sat
                    // buffering 20s with skips 0 and never recovered.
                    if (!playWhenReady &&
                        reason == Player.PLAY_WHEN_READY_CHANGE_REASON_USER_REQUEST)
                        userPaused = true
                    if (playWhenReady) {
                        userPaused = false
                        val c = controller
                        val id = pendingSong?.id ?: c?.currentMediaItem?.mediaId
                        if (stallId == null && id != null && c != null &&
                            !c.isPlaying && c.currentPosition <= 2000 &&
                            queueIndex in queue.indices && queue[queueIndex].id == id) {
                            stallGen = playGen; stallId = id
                            stallStartedAt = System.currentTimeMillis()
                            stallReopened = false; stallChecks = 0
                            stallLastPos = -1L
                            stallPosChangedAt = stallStartedAt
                        }
                    }
                } catch (e: Throwable) {}
            }
            override fun onPlaybackStateChanged(playbackState: Int) {
                try {
                    when (playbackState) {
                        // No queue extension on READY: adding up to a
                        // dozen items then lets the player load ahead
                        // against the song that just started, and the
                        // 3-item window already covers Next and a
                        // short clip ending. Extension waits until
                        // the position is really moving (checkStartStall
                        // / onIsPlayingChanged), as before.
                        Player.STATE_ENDED -> ui.post {
                            val next = queueIndex + 1
                            if (!userPaused && next in queue.indices &&
                                controller?.playbackState == Player.STATE_ENDED &&
                                controller?.hasNextMediaItem() != true)
                                playQueue(queue, next, keepSkips = true)
                            else { refreshMini(); refreshPlayer() }
                        }
                    }
                } catch (e: Throwable) {}
            }
            override fun onIsPlayingChanged(isPlaying: Boolean) {
                try {
                    // Extend the queue only once the position is
                    // really moving: adding a dozen media items (and
                    // warming the next songs) around a start that
                    // reports playing but is frozen at 0:00 only
                    // competes with the recovery. checkStartStall
                    // extends when the position crosses 2s; Next
                    // extends on demand either way.
                    if (isPlaying && (controller?.currentPosition ?: 0) > 1000) {
                        consecutiveSkips = 0; extendQueueAfterStart() }
                    if (isPlaying && playTapAt > 0) {
                        prefs.edit().putLong("lastStartMs", System.currentTimeMillis() - playTapAt).apply()
                        playTapAt = 0
                    }
                    refreshMini(); refreshPlayer()
                } catch (e: Throwable) {}
            }
            override fun onPlayerError(error: PlaybackException) {
                try {
                    if (userPaused) return
                    val c = controller ?: return
                    val id = c.currentMediaItem?.mediaId
                    // 409 = not copied yet, 404/410 = gone: retrying the
                    // same song only fails again, slower. Skip at once.
                    // Anything else (network drop) gets one quick retry.
                    val code = httpCodeOf(error)
                    if (code !in intArrayOf(404, 409, 410, 416) &&
                        id != null && retriedId != id) {
                        retriedId = id; c.prepare(); c.play()
                    } else skipUnplayable(
                        if (code == 409) "This song is not ready yet. Skipping\u2026"
                        else "This song could not play. Skipping\u2026")
                } catch (e: Throwable) { toast("This song could not play.") }
            }
        })
    }
    private fun httpCodeOf(error: Throwable): Int {
        var e: Throwable? = error
        while (e != null) {
            if (e is androidx.media3.datasource.HttpDataSource.InvalidResponseCodeException)
                return e.responseCode
            e = e.cause
        }
        return -1
    }
    // Move past a song that cannot start, immediately. The queue window
    // is extended first so "no next" is real, and the cascade is capped
    // so a stretch of unplayable songs stops with a message instead of
    // skipping forever. The player/mini keep showing a title either way.
    private fun skipUnplayable(message: String) {
        if (consecutiveSkips >= 12) {
            toast("This song could not play.")
            refreshMini(); refreshPlayer(); return
        }
        var nextIndex = queueIndex + 1
        // Never land a skip on a preview/sample clip: it ends or
        // stalls before verification and reads as a dead mix head
        // (QA41 Daily Mix title "Kol Dodi - Preview").
        val inPreviewQueue = queue.getOrNull(queueIndex)?.isPreviewLike == true
        while (!inPreviewQueue && nextIndex in queue.indices &&
            nextIndex <= queueIndex + 5 &&
            queue[nextIndex].isPreviewLike) nextIndex++
        if (nextIndex !in queue.indices) nextIndex = queueIndex + 1
        if (nextIndex in queue.indices) {
            consecutiveSkips++
            if (consecutiveSkips == 1) toast(message)
            // Start the next song fresh (new media item, new watchdog)
            // instead of seekToNext on an extended window: window/
            // index drift left run19 buffering at 0s for 20s with
            // the title never moving. playQueue also reopens the
            // player title via pendingSong/refreshPlayer below.
            playQueue(queue, nextIndex, keepSkips = true)
            if (playerOverlay != null) refreshPlayer() else refreshMini()
        } else {
            toast("This song could not play.")
            refreshMini(); refreshPlayer()
        }
    }
    private fun initLocalPlayer() {
        if (controller != null) return
        try {
            val factory = DefaultDataSource.Factory(this, OwnHttpDataSource.Factory { api.cookieHeader() })
            val player = ExoPlayer.Builder(this)
                .setMediaSourceFactory(DefaultMediaSourceFactory(factory)
                    .setLoadErrorHandlingPolicy(FastLoadErrorPolicy()))
                .setLoadControl(DefaultLoadControl.Builder()
                    .setBufferDurationsMs(if (prefBool("dataSaver", false)) 3000 else 4000, if (prefBool("highQuality", true)) 45000 else 30000, 250, 250).build())
                .setWakeMode(C.WAKE_MODE_NETWORK)
                .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
                .setHandleAudioBecomingNoisy(true)
                .build()
            attachPlayerListener(player)
            localPlayer = player
            controller = player
            // Real media session on the in-activity player: lock
            // screen / headset controls, and a fast true playback
            // state (QA48: no session existed, so media proof read
            // None and every verify fell back to ~5s dumps).
            try {
                mediaSession = MediaSession.Builder(this, player)
                    .setId("yidmusic-main").build()
            } catch (e: Throwable) { mediaSession = null }
            ui.post(object : Runnable {
                override fun run() {
                    if (controller?.isPlaying == true) logPlayback()
                    ui.postDelayed(this, 2000)
                }
            })
            applyEq()
        } catch (e: Throwable) {
            controller = null
            toast("Player could not start. Close and reopen the app.")
        }
    }
    // If the app ever closes by itself, the reason is saved on the phone
    // and sent to Admin feedback on the next open, so it can be fixed
    // from the real cause instead of guessing.
    private fun installCrashCapture() {
        val prev = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            try {
                val sw = java.io.StringWriter(); e.printStackTrace(java.io.PrintWriter(sw))
                File(filesDir, "last_crash.txt").writeText(
                    "YidMusic " + BuildConfig.VERSION_NAME + " crash " +
                    java.util.Date().toString() + "\n" + sw.toString().take(6000))
            } catch (x: Throwable) {}
            prev?.uncaughtException(t, e)
        }
    }
    private fun sendSavedCrash() {
        val f = File(filesDir, "last_crash.txt")
        if (!f.exists()) return
        exec.execute {
            try {
                val text = f.readText()
                if (text.isNotBlank()) {
                    val (ok, _) = api.submitFeedback("Crash report\n" + text)
                    if (ok) f.delete()
                } else f.delete()
            } catch (e: Exception) {}
        }
    }
    private fun logo(size: Int = 34): LinearLayout {
        val l = LinearLayout(this); l.orientation = LinearLayout.HORIZONTAL; l.gravity = Gravity.CENTER_VERTICAL
        l.layoutDirection = View.LAYOUT_DIRECTION_LTR
        val mark = FrameLayout(this); mark.background = bg(RED, size / 4)
        mark.layoutParams = LinearLayout.LayoutParams(dp(size), dp(size))
        mark.addView(IconView(this, Icon.PLAY, Color.WHITE, (size * 0.58f).toInt()),
            FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        l.addView(mark)
        val name = TextView(this)
        name.text = android.text.SpannableString("  YidMusic").apply {
            setSpan(android.text.style.StyleSpan(Typeface.BOLD), 2, 5, 0)
        }
        name.textSize = size * 0.62f; name.setTextColor(Color.WHITE)
        name.typeface = Typeface.create("sans-serif", Typeface.NORMAL)
        name.includeFontPadding = false
        l.addView(name); return l
    }
    private fun showSplash() {
        root.removeAllViews()
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL; l.gravity = Gravity.CENTER
        l.addView(logo(64))
        val bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal)
        bar.isIndeterminate = true
        bar.indeterminateTintList = android.content.res.ColorStateList.valueOf(RED)
        bar.layoutParams = LinearLayout.LayoutParams(dp(120), dp(3)).apply { topMargin = dp(28) }
        l.addView(bar)
        root.addView(l, FrameLayout.LayoutParams(-1, -1))
        l.alpha = 0f; l.animate().alpha(1f).setDuration(220).start()
    }
    private fun input(hint: String, password: Boolean = false): FrameLayout {
        val wrap = FrameLayout(this)
        wrap.layoutParams = LinearLayout.LayoutParams(-1, dp(54)).apply { topMargin = dp(10) }
        val e = EditText(this).apply {
            this.hint = hint; setHintTextColor(DS.FAINT); setTextColor(Color.WHITE); textSize = 15f
            typeface = Typeface.create("sans-serif", Typeface.NORMAL)
            background = GradientDrawable().apply {
                setColor(CARD); cornerRadius = dp(12).toFloat()
                setStroke(dp(1), DS.DIVIDER) }
            setPadding(dp(16), 0, if (password) dp(52) else dp(16), 0)
            gravity = Gravity.CENTER_VERTICAL
            layoutDirection = View.LAYOUT_DIRECTION_LTR
            inputType = if (password) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                        else InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS
        }
        e.tag = "field"
        wrap.addView(e, FrameLayout.LayoutParams(-1, -1))
        if (password) {
            val eye = IconView(this, Icon.EYE_OFF, MUT, 22)
            val eyeBox = FrameLayout(this)
            eyeBox.addView(eye, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
            eyeBox.layoutParams = FrameLayout.LayoutParams(dp(48), -1, Gravity.END)
            var shown = false
            eyeBox.safeClick {
                shown = !shown
                e.inputType = InputType.TYPE_CLASS_TEXT or
                    if (shown) InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD else InputType.TYPE_TEXT_VARIATION_PASSWORD
                e.setSelection(e.text.length)
                eye.set(if (shown) Icon.EYE else Icon.EYE_OFF, MUT)
            }
            wrap.addView(eyeBox)
        }
        return wrap
    }
    private fun fieldText(wrap: FrameLayout) = (wrap.findViewWithTag<EditText>("field")).text.toString()
    private fun bigButton(text: String, bgColor: Int, fg: Int, click: () -> Unit) = Button(this).apply {
        this.text = text; setTextColor(fg); textSize = 15f
        typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        background = bg(bgColor, DS.R_PILL); isAllCaps = false
        stateListAnimator = null
        layoutParams = LinearLayout.LayoutParams(-1, dp(50)).apply { topMargin = dp(14) }
        safeClick { click() }
    }
    private fun googleButton(click: () -> Unit): LinearLayout {
        val b = LinearLayout(this); b.orientation = LinearLayout.HORIZONTAL; b.gravity = Gravity.CENTER
        b.background = bg(Color.WHITE, DS.R_PILL)
        b.layoutParams = LinearLayout.LayoutParams(-1, dp(50)).apply { topMargin = dp(14) }
        val g = tv("G", 18f, Color.parseColor("#4285F4"), true); g.gravity = Gravity.CENTER
        b.addView(g)
        b.addView(tv("  Continue with Google", 15f, Color.BLACK, true))
        b.safeClick { click() }; return b
    }
    private fun showSignIn(msg: String? = null, create: Boolean = false) {
        root.removeAllViews(); backStack.clear(); currentPage = null
        val scroll = ScrollView(this); scroll.isFillViewport = true
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.layoutDirection = View.LAYOUT_DIRECTION_LTR
        val side = maxOf(28, (screenDp() - 400) / 2)
        l.setPadding(dp(side), dp(64), dp(side), dp(32))
        val logoWrap = LinearLayout(this); logoWrap.gravity = Gravity.CENTER; logoWrap.addView(logo(44))
        l.addView(logoWrap, LinearLayout.LayoutParams(-1, -2))
        l.addView(tv(if (create) "Create your account" else "Sign in", DS.T_DISPLAY, Color.WHITE, true)
            .apply { gravity = Gravity.CENTER; setPadding(0, dp(28), 0, 0) })
        l.addView(tv("All your music, in one place", DS.T_SUB, MUT)
            .apply { gravity = Gravity.CENTER; setPadding(0, dp(8), 0, dp(10)) })
        if (msg != null) {
            val err = tv(msg, DS.T_SUB, DS.ERROR, false, 3)
            err.gravity = Gravity.CENTER
            err.background = bg(Color.parseColor("#2A1218"), 12)
            err.setPadding(dp(16), dp(12), dp(16), dp(12))
            err.layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) }
            l.addView(err)
        }
        l.addView(googleButton { googleSignIn() })
        val orRow = LinearLayout(this); orRow.orientation = LinearLayout.HORIZONTAL
        orRow.gravity = Gravity.CENTER_VERTICAL
        orRow.layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(20); bottomMargin = dp(4) }
        orRow.addView(divider(), LinearLayout.LayoutParams(0, 1, 1f))
        orRow.addView(tv("  or  ", DS.T_SUB, MUT))
        orRow.addView(divider(), LinearLayout.LayoutParams(0, 1, 1f))
        l.addView(orRow)
        val nameIn = if (create) input("Name").also { l.addView(it) } else null
        val emailIn = input("Email"); l.addView(emailIn)
        val pwIn = input("Password", true); l.addView(pwIn)
        val submit = bigButton(if (create) "Create account" else "Sign in", Color.WHITE, Color.BLACK) {}
        submit.safeClick {
            val email = fieldText(emailIn).trim(); val pw = fieldText(pwIn)
            if (email.isBlank() || pw.length < 6) { toast("Enter your email and a password of at least 6 characters."); return@safeClick }
            submit.isEnabled = false; submit.text = if (create) "Creating account…" else "Signing in…"
            exec.execute {
                val (u, err) = try { if (create) api.signUp(nameIn?.let { fieldText(it) } ?: "", email, pw) else api.signIn(email, pw) }
                    catch (e: Exception) { null to "No connection. Try again." }
                ui.post { if (u != null) { authGen++; user = u; rememberUser(u); enterApp() } else showSignIn(err, create) }
            }
        }
        l.addView(submit)
        val toggle = tv(if (create) "Already have an account?  Sign in" else "New here?  Create account", 14f, Color.WHITE, true)
        toggle.gravity = Gravity.CENTER; toggle.setPadding(0, dp(24), 0, dp(8))
        toggle.safeClick { showSignIn(null, !create) }; l.addView(toggle)
        scroll.addView(l); root.addView(scroll, FrameLayout.LayoutParams(-1, -1))
    }
    private fun googleSignIn() {
        val option = GetGoogleIdOption.Builder()
            .setFilterByAuthorizedAccounts(false)
            .setServerClientId(BuildConfig.GOOGLE_WEB_CLIENT_ID)
            .setAutoSelectEnabled(false).build()
        val request = GetCredentialRequest.Builder().addCredentialOption(option).build()
        val cm = CredentialManager.create(this)
        exec.execute {
            try {
                val result = kotlinx.coroutines.runBlocking { cm.getCredential(this@MainActivity, request) }
                val cred = result.credential
                if (cred is CustomCredential && cred.type == GoogleIdTokenCredential.TYPE_GOOGLE_ID_TOKEN_CREDENTIAL) {
                    val token = GoogleIdTokenCredential.createFrom(cred.data).idToken
                    val (u, err) = api.googleIdToken(token)
                    ui.post { if (u != null) { authGen++; user = u; rememberUser(u); enterApp() } else showSignIn(err) }
                } else ui.post { showSignIn("Google sign-in did not finish. Try email sign-in.") }
            } catch (e: GetCredentialException) {
                ui.post { showSignIn("Google sign-in is not ready on this phone yet. Sign in with email for now.") }
            } catch (e: Exception) { ui.post { showSignIn("Google sign-in failed. Try email sign-in.") } }
        }
    }

    private fun enterApp() {
        // QA39: sign-in keyboard stayed open over Home, pushing the
        // bottom bar up and covering content.
        try { getSystemService(android.view.inputmethod.InputMethodManager::class.java)
            ?.hideSoftInputFromWindow(root.windowToken, 0) } catch (e: Throwable) {}
        currentFocus?.clearFocus()
        root.removeAllViews(); backStack.clear()
        val main = LinearLayout(this); main.orientation = LinearLayout.VERTICAL
        main.layoutDirection = View.LAYOUT_DIRECTION_LTR
        topBar = LinearLayout(this); topBar.orientation = LinearLayout.HORIZONTAL; topBar.gravity = Gravity.CENTER_VERTICAL
        topBar.setPadding(dp(DS.PAGE), dp(8), dp(8), dp(4))
        topBar.addView(logo(30), LinearLayout.LayoutParams(0, -2, 1f))
        val bellBox = FrameLayout(this)
        bellBox.layoutParams = LinearLayout.LayoutParams(dp(48), dp(48))
        bellBox.addView(IconView(this, Icon.BELL, Color.WHITE, 24), FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        val unread = try { unreadNotifs() } catch (e: Throwable) { 0 }
        if (unread > 0) {
            val badge = tv(if (unread > 9) "9+" else "$unread", 10f, Color.WHITE, true)
            badge.gravity = Gravity.CENTER; badge.background = bg(RED, 9)
            badge.layoutParams = FrameLayout.LayoutParams(dp(18), dp(18), Gravity.TOP or Gravity.END)
                .apply { topMargin = dp(4); rightMargin = dp(4) }
            bellBox.addView(badge)
        }
        bellBox.foreground = ripple(true); bellBox.contentDescription = "Notifications"
        bellBox.safeClick { showNotifications() }; topBar.addView(bellBox)
        topBar.addView(iconBtn(Icon.SEARCH, desc = "Search") { showSearch() })
        val av = FrameLayout(this)
        av.background = bg(Color.parseColor("#7B61FF"), 18)
        val avText = tv((user?.name?.firstOrNull() ?: 'A').uppercase(), 15f, Color.WHITE, true)
        avText.gravity = Gravity.CENTER
        av.addView(avText, FrameLayout.LayoutParams(-1, -1))
        av.layoutParams = LinearLayout.LayoutParams(dp(36), dp(36))
        val avBox = FrameLayout(this)
        avBox.layoutParams = LinearLayout.LayoutParams(dp(48), dp(48)).apply { rightMargin = dp(4) }
        avBox.addView(av, FrameLayout.LayoutParams(dp(36), dp(36), Gravity.CENTER))
        avBox.foreground = ripple(true); avBox.contentDescription = "Settings"
        avBox.safeClick { showSettings() }; topBar.addView(avBox)
        main.addView(topBar)
        content = FrameLayout(this); main.addView(content, LinearLayout.LayoutParams(-1, 0, 1f))
        mini = LinearLayout(this); mini.orientation = LinearLayout.VERTICAL
        mini.setBackgroundColor(Color.parseColor("#1F1F1F"))
        mini.visibility = View.GONE; main.addView(mini)
        val navWrap = LinearLayout(this); navWrap.orientation = LinearLayout.VERTICAL
        navWrap.setBackgroundColor(BG); navWrap.addView(divider())
        bottomBar = LinearLayout(this); bottomBar.orientation = LinearLayout.HORIZONTAL
        bottomBar.layoutParams = LinearLayout.LayoutParams(-1, dp(maxOf(DS.NAV_H, textH(56))))
        navWrap.addView(bottomBar); main.addView(navWrap)
        root.addView(main, FrameLayout.LayoutParams(-1, -1))
        buildBottomBar()
        // Parsing the saved catalog on the main thread froze the splash
        // for seconds; load it in the background behind the skeleton.
        val hadSongs = Catalog.songs.isNotEmpty()
        if (hadSongs) showTab(tab) else showSkeleton()
        // Page generation at entry: if the listener has already
        // navigated by the time the fresh catalog lands, update the
        // catalog silently instead of rebuilding the tab under them
        // (a rebuild mid-tap eats taps and re-renders everything;
        // QA runs 24/25 taps died exactly this way while the copier
        // kept growing the catalog). Next navigation renders fresh.
        val genAtEnter = pageGen
        sendSavedCrash()
        Thread {
            val cached = if (hadSongs) Catalog.songs else api.loadSongsCached()
            if (!cached.isNullOrEmpty() && Catalog.songs.isEmpty()) {
                Catalog.songs = cached; Catalog.precompute()
                // Show the saved catalog at once; never sit on the skeleton
                // while derived lists warm up behind it.
                ui.post { if (user != null) showTab(tab, closePlayerFirst = false) }
            }
            try {
                val fresh = api.loadSongs()
                val changed = fresh.size != Catalog.songs.size
                // Swapping in a same-size catalog clears every derived
                // cache and races the main thread rebuilding them
                // under the listener's taps; only swap on real change.
                if (changed || Catalog.songs.isEmpty()) {
                    Catalog.songs = fresh; Catalog.precompute() }
                ui.post {
                    if (user == null) return@post
                    lastCatalogAt = System.currentTimeMillis()
                    if ((changed || cached.isNullOrEmpty()) &&
                        (pageGen == genAtEnter || cached.isNullOrEmpty()))
                        showTab(tab, closePlayerFirst = false)
                    checkUpdates(false)
                }
            } catch (e: Api.AuthException) { ui.post { if (user != null) { user = null; prefs.edit().remove("userName").remove("userEmail").apply(); showSignIn() } } }
            catch (e: Exception) {
                if (cached.isNullOrEmpty()) ui.post { showError("Could not load songs", "Check your connection and try again.") { enterApp() } }
            }
        }.start()
        api.preconnectStream()
        presenceTimer?.let { ui.removeCallbacks(it) }
        presenceTimer = object : Runnable { override fun run() { exec.execute { api.presence() }; ui.postDelayed(this, 30000) } }
        ui.post(presenceTimer!!)
        refreshMini()
    }
    private fun iconBtn(icon: Icon, size: Int = 24, color: Int = DS.TEXT, desc: String? = null, click: () -> Unit): FrameLayout {
        val box = FrameLayout(this)
        if (desc != null) box.contentDescription = desc
        box.layoutParams = LinearLayout.LayoutParams(dp(48), dp(48))
        box.addView(IconView(this, icon, color, size), FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        box.foreground = ripple(true)
        box.safeClick { click() }
        return box
    }
    private fun buildBottomBar() {
        if (!::bottomBar.isInitialized) return
        bottomBar.removeAllViews()
        val items = listOf(
            Triple("home", Icon.HOME, "Home"), Triple("samples", Icon.SAMPLES, "Samples"),
            Triple("explore", Icon.COMPASS, "Explore"), Triple("library", Icon.LIBRARY, "Library"))
        for ((key, icon, label) in items) {
            val active = tab == key
            val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL; l.gravity = Gravity.CENTER
            val pill = FrameLayout(this)
            if (active) pill.background = bg(DS.SURFACE2, 16)
            pill.layoutParams = LinearLayout.LayoutParams(dp(56), dp(32))
            pill.isSelected = active; pill.contentDescription = label
            pill.isClickable = false; pill.isFocusable = false
            pill.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
            pill.addView(IconView(this, icon, if (active) Color.WHITE else MUT, 23),
                FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
            l.addView(pill)
            // Selected state on the label as well as the item: whichever
            // node a reader picks for this tab, it must say selected.
            l.addView(tv(label, DS.T_NAV, if (active) Color.WHITE else MUT, active)
                .apply { gravity = Gravity.CENTER; setPadding(0, dp(3), 0, 0); isSelected = active
                    contentDescription = label; isClickable = false; isFocusable = false
                    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES })
            l.foreground = ripple(true); l.contentDescription = label; l.isSelected = active
            l.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
            l.descendantFocusability = android.view.ViewGroup.FOCUS_BLOCK_DESCENDANTS
            // Always switch, even to the current tab: if the bar and
            // the internal tab ever disagree, tapping the shown tab
            // must resync instead of doing nothing forever (QA final:
            // Explore stayed selected, Home taps dead). Tapping the
            // current tab also returns to its root, like YTM.
            l.safeClick { Log.i("YidMusic", "tab tap $key from $tab"); tab = key; buildBottomBar(); showTab(key) }
            bottomBar.addView(l, LinearLayout.LayoutParams(0, -1, 1f))
        }
    }
    private fun showLoading(msg: String) = showSkeleton()
    private fun skeletonBar(w: Int, h: Int, r: Int = 6): View = View(this).apply {
        background = bg(Color.parseColor("#262626"), r)
        layoutParams = LinearLayout.LayoutParams(dp(w), dp(h)).apply { bottomMargin = dp(8) }
    }
    private fun showSkeleton() {
        if (!::content.isInitialized) return
        content.removeAllViews()
        val w = shelfCardW()
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL; l.setPadding(dp(DS.PAGE), dp(14), dp(DS.PAGE), 0)
        l.addView(skeletonBar(150, 22))
        val shelfRow = LinearLayout(this); shelfRow.orientation = LinearLayout.HORIZONTAL
        repeat(3) {
            val c = LinearLayout(this); c.orientation = LinearLayout.VERTICAL
            c.layoutParams = LinearLayout.LayoutParams(dp(w), -2).apply { rightMargin = dp(DS.GAP) }
            c.addView(skeletonBar(w, w, DS.R_CARD)); c.addView(skeletonBar(w - 30, 14)); c.addView(skeletonBar(w - 60, 12))
            shelfRow.addView(c)
        }
        l.addView(shelfRow)
        l.addView(skeletonBar(130, 22).apply { (layoutParams as LinearLayout.LayoutParams).topMargin = dp(18) })
        repeat(6) {
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.setPadding(0, dp(6), 0, dp(6))
            row.addView(skeletonBar(DS.THUMB, DS.THUMB, DS.R_THUMB))
            val t = LinearLayout(this); t.orientation = LinearLayout.VERTICAL; t.setPadding(dp(12), 0, 0, 0)
            t.addView(skeletonBar(minOf(190, screenDp() - 130), 15)); t.addView(skeletonBar(minOf(120, screenDp() - 170), 12)); row.addView(t)
            l.addView(row)
        }
        // No infinite animator: it kept running on the detached
        // skeleton view forever after the catalog landed, keeping
        // the UI non-idle for every later tap/dump.
        content.addView(l, FrameLayout.LayoutParams(-1, -1))
    }
    private fun emptyState(icon: Icon, title: String, sub: String, actionLabel: String? = null,
                           action: (() -> Unit)? = null): LinearLayout {
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL; l.gravity = Gravity.CENTER_HORIZONTAL
        l.setPadding(dp(32), dp(48), dp(32), dp(32))
        val circle = FrameLayout(this); circle.background = bg(DS.SURFACE, 40)
        circle.layoutParams = LinearLayout.LayoutParams(dp(80), dp(80))
        circle.addView(IconView(this, icon, MUT, 36), FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        l.addView(circle)
        l.addView(tv(title, 18f, Color.WHITE, true).apply { gravity = Gravity.CENTER; setPadding(0, dp(18), 0, 0) })
        l.addView(tv(sub, DS.T_SUB, MUT, false, 3).apply { gravity = Gravity.CENTER; setPadding(0, dp(8), 0, 0) })
        if (actionLabel != null && action != null) {
            val b = bigButton(actionLabel, Color.WHITE, Color.BLACK, action)
            b.layoutParams = LinearLayout.LayoutParams(dp(200), dp(48)).apply { topMargin = dp(20) }
            l.addView(b)
        }
        return l
    }
    private fun showError(title: String, sub: String, retry: () -> Unit) {
        content.removeAllViews()
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL; l.gravity = Gravity.CENTER
        l.addView(emptyState(Icon.ALERT, title, sub, "Try again", retry))
        content.addView(l, FrameLayout.LayoutParams(-1, -1))
    }
    private fun page(build: (LinearLayout) -> Unit) {
        try { pageInner(build) } catch (e: Throwable) { toast("Something went wrong. Try again.") }
    }
    private fun pageInner(build: (LinearLayout) -> Unit) {
        pageGen++; currentPage = { page(build) }
        content.removeAllViews()
        val scroll = ScrollView(this); scroll.isFillViewport = true
        scroll.overScrollMode = View.OVER_SCROLL_NEVER
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.layoutDirection = View.LAYOUT_DIRECTION_LTR
        l.setPadding(0, dp(4), 0, dp(28))
        build(l); scroll.addView(l); content.addView(scroll, FrameLayout.LayoutParams(-1, -1))
        content.alpha = 1f
    }
    // Header + lazy RecyclerView body for long lists.
    private fun listPage(rebuild: () -> Unit, header: (LinearLayout) -> Unit, rv: RecyclerView) {
      try {
        pageGen++; currentPage = rebuild
        content.removeAllViews()
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.layoutDirection = View.LAYOUT_DIRECTION_LTR
        header(l)
        rv.overScrollMode = View.OVER_SCROLL_NEVER
        rv.itemAnimator = null
        l.addView(rv, LinearLayout.LayoutParams(-1, 0, 1f))
        content.addView(l, FrameLayout.LayoutParams(-1, -1))
        content.alpha = 1f
      } catch (e: Throwable) { toast("Something went wrong. Try again.") }
    }
    private fun pushBack() { currentPage?.let { b -> backStack.add(b) } }
    private fun goBack() {
        closeOverlays()
        val prev = if (backStack.isEmpty()) null else backStack.removeAt(backStack.size - 1)
        if (prev != null) prev() else showTab(tab)
    }
    // Closing search (or any overlay) must also put the keyboard
    // away and drop the text field's focus: a keyboard window left
    // up over the page eats every later tap while the hierarchy
    // still shows the page underneath (QA runs 24-30: after search,
    // song/Samples/Settings taps all dead, Home labels in dumps).
    private fun hideKeyboard() {
        try {
            val imm = getSystemService(android.view.inputmethod.InputMethodManager::class.java)
            imm?.hideSoftInputFromWindow(root.windowToken, 0)
            currentFocus?.clearFocus()
            if (::root.isInitialized) root.requestFocus()
        } catch (e: Throwable) {}
    }
    private fun closeOverlays() {
        val toRemove = (0 until root.childCount).map { root.getChildAt(it) }.filter { it.tag == "overlay" }
        if (toRemove.isNotEmpty()) hideKeyboard()
        toRemove.forEach { root.removeView(it) }
    }
    private fun chipsRow(l: LinearLayout, labels: List<String>, selected: String, click: (String) -> Unit) {
        val hs = HorizontalScrollView(this); hs.isHorizontalScrollBarEnabled = false
        hs.overScrollMode = View.OVER_SCROLL_NEVER
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
        row.setPadding(dp(DS.PAGE), dp(8), dp(DS.PAGE), dp(6))
        for (label in labels) {
            val sel = label == selected
            val c = tv(label, DS.T_BODY, if (sel) Color.BLACK else Color.WHITE, sel)
            c.background = bg(if (sel) Color.WHITE else CHIP, DS.R_CHIP)
            c.gravity = Gravity.CENTER
            c.setPadding(dp(12), 0, dp(12), 0)
            c.layoutParams = LinearLayout.LayoutParams(-2, dp(40)).apply { rightMargin = dp(6) }
            c.contentDescription = label; c.isSelected = sel
            c.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
            c.safeClick { if (!sel) click(label) }; row.addView(c)
            if (sel) hs.post { hs.smoothScrollTo(maxOf(0, c.left - dp(DS.PAGE)), 0) }
        }
        hs.addView(row); l.addView(hs)
    }
    private fun section(l: LinearLayout, title: String, sub: String? = null, inset: Int = DS.PAGE, seeAll: (() -> Unit)? = null) {
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.setPadding(dp(inset), dp(DS.SECTION_TOP), dp(inset), dp(DS.SECTION_BOT))
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL
        texts.addView(tv(title, DS.T_SECTION, Color.WHITE, true))
        if (sub != null) texts.addView(tv(sub, DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
        row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        if (seeAll != null) {
            val b = tv("See all", DS.T_SUB, Color.WHITE, true)
            b.background = bg(CHIP, DS.R_PILL); b.gravity = Gravity.CENTER
            b.setPadding(dp(14), 0, dp(14), 0)
            b.layoutParams = LinearLayout.LayoutParams(-2, dp(40))
            b.safeClick { seeAll() }; row.addView(b)
        }
        l.addView(row)
    }
    private fun shelf(l: LinearLayout, cards: List<View>) {
        val hs = HorizontalScrollView(this); hs.isHorizontalScrollBarEnabled = false
        hs.overScrollMode = View.OVER_SCROLL_NEVER
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
        row.setPadding(dp(DS.PAGE), 0, dp(4), dp(4))
        cards.forEach { row.addView(it) }; hs.addView(row); l.addView(hs)
    }
    // Fixed two-line title + one-line subtitle block: every card in a shelf
    // is exactly the same height, whatever the title length or language.
    private fun cardTexts(l: LinearLayout, title: String, sub: String) {
        l.addView(tv(title, DS.T_BODY, Color.WHITE, true, 2).apply {
            setPadding(0, dp(9), 0, 0)
            layoutParams = LinearLayout.LayoutParams(-1, dp(textH(40)))
            gravity = Gravity.START or Gravity.TOP
        })
        l.addView(tv(sub, DS.T_CAPTION, MUT).apply {
            setPadding(0, dp(2), 0, 0)
            layoutParams = LinearLayout.LayoutParams(-1, dp(textH(17)))
        })
    }
    private fun albumCard(a: Album, w: Int = shelfCardW()): LinearLayout {
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.layoutParams = LinearLayout.LayoutParams(dp(w), -2).apply { rightMargin = dp(DS.GAP) }
        l.addView(img(a.list.firstOrNull()?.coverUrl, w, w, DS.R_CARD, a.name, Icon.DISC))
        cardTexts(l, a.name, "Album • ${a.artist}")
        l.contentDescription = "Album: ${a.name} by ${a.artist}"
        l.safeClick { showAlbum(a) }; return l
    }
    // Track titles often carry their number ("12- 2nd Dance 1"); the row
    // number is shown separately, so the title itself stays clean.
    private val cleanTitleRe = Regex("^\\s*\\d{1,3}\\s*[-.–—]\\s*")
    fun cleanTitle(t: String) = t.replace(cleanTitleRe, "").trim().ifBlank { t }
    private fun songCard(s: Song, w: Int = shelfCardW()): LinearLayout {
        noteVisibleForWarm(s)
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.layoutParams = LinearLayout.LayoutParams(dp(w), -2).apply { rightMargin = dp(DS.GAP) }
        if (s.isVideo) {
            val wide = shelfWideW()
            l.layoutParams = LinearLayout.LayoutParams(dp(wide), -2).apply { rightMargin = dp(DS.GAP) }
            l.addView(img(s.coverUrl, wide, wide * 9 / 16, DS.R_CARD, s.title, Icon.VIDEO))
        } else l.addView(img(s.coverUrl, w, w, DS.R_CARD, s.title))
        cardTexts(l, cleanTitle(s.title), "${kindOf(s)} • ${s.artist}")
        l.contentDescription = "${kindOf(s)}: ${cleanTitle(s.title)} by ${s.artist}"
        l.safeClick { playAndOpen(Catalog.singles(), s) }; return l
    }
    private fun songRow(s: Song, list: List<Song>, sub: String? = null, inset: Int = DS.PAGE): LinearLayout {
        noteVisibleForWarm(s)
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.layoutDirection = View.LAYOUT_DIRECTION_LTR
        row.setPadding(dp(inset), dp(6), dp(4), dp(6))
        row.minimumHeight = dp(DS.ROW_H)
        val playing = currentSong()?.id == s.id
        if (playing) row.setBackgroundColor(Color.parseColor("#161616"))
        row.addView(img(s.coverUrl, DS.THUMB, DS.THUMB, DS.R_THUMB, s.title,
            if (s.isVideo) Icon.VIDEO else Icon.MUSIC))
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL
        texts.setPadding(dp(12), 0, dp(4), 0)
        texts.addView(tv(cleanTitle(s.title), DS.T_TITLE, Color.WHITE, playing).apply {
            contentDescription = (if (playing) "Now playing: " else
                "${kindOf(s)}: ") +
                "${cleanTitle(s.title)} by ${s.artist}"
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES })
        texts.addView(tv(sub ?: "${kindOf(s)} • ${s.artist}", DS.T_SUB, MUT)
            .apply { setPadding(0, dp(3), 0, 0) })
        row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        if (playing) row.addView(IconView(this, Icon.RADIO, RED, 20).apply {
            layoutParams = LinearLayout.LayoutParams(dp(28), dp(28)) })
        else if (downloaded.contains(s.id) && Downloads.has(this, s.id))
            row.addView(IconView(this, Icon.DOWNLOAD, MUT, 18).apply {
                layoutParams = LinearLayout.LayoutParams(dp(26), dp(26)) })
        row.addView(iconBtn(Icon.MORE_VERT, 22, desc = "More options for ${cleanTitle(s.title)}") { songMenu(s, list) })
        row.foreground = ripple()
        row.contentDescription = (if (playing) "Now playing: " else
            "${kindOf(s)}: ") + "${cleanTitle(s.title)} by ${s.artist}"
        row.isSelected = playing
        row.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        row.safeClick { playAndOpen(list, s) }
        return row
    }
    private fun songMenu(s: Song, list: List<Song>) {
        val overlay = FrameLayout(this); overlay.setBackgroundColor(Color.argb(160, 0, 0, 0)); overlay.tag = "overlay"
        val sheet = LinearLayout(this); sheet.orientation = LinearLayout.VERTICAL
        sheet.layoutDirection = View.LAYOUT_DIRECTION_LTR
        sheet.background = GradientDrawable().apply {
            setColor(DS.SURFACE)
            cornerRadii = floatArrayOf(dp(DS.R_SHEET).toFloat(), dp(DS.R_SHEET).toFloat(),
                dp(DS.R_SHEET).toFloat(), dp(DS.R_SHEET).toFloat(), 0f, 0f, 0f, 0f) }
        sheet.setPadding(dp(8), dp(8), dp(8), dp(20))
        val handle = View(this); handle.background = bg(Color.parseColor("#4D4D4D"), 2)
        handle.layoutParams = LinearLayout.LayoutParams(dp(36), dp(4)).apply {
            gravity = Gravity.CENTER_HORIZONTAL; bottomMargin = dp(10) }
        sheet.addView(handle)
        val head = LinearLayout(this); head.orientation = LinearLayout.HORIZONTAL; head.gravity = Gravity.CENTER_VERTICAL
        head.setPadding(dp(12), dp(4), dp(12), dp(14))
        head.addView(img(s.coverUrl, DS.THUMB, DS.THUMB, DS.R_THUMB, s.title))
        val ht = LinearLayout(this); ht.orientation = LinearLayout.VERTICAL; ht.setPadding(dp(12), 0, 0, 0)
        ht.addView(tv(s.title, DS.T_TITLE, Color.WHITE, true))
        ht.addView(tv(s.artist, DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
        head.addView(ht, LinearLayout.LayoutParams(0, -2, 1f)); sheet.addView(head)
        sheet.addView(divider().apply { (layoutParams as LinearLayout.LayoutParams).setMargins(dp(12), 0, dp(12), dp(6)) })
        fun close() { root.removeView(overlay) }
        fun item(icon: Icon, label: String, action: () -> Unit) {
            val r = LinearLayout(this); r.orientation = LinearLayout.HORIZONTAL; r.gravity = Gravity.CENTER_VERTICAL
            r.setPadding(dp(16), 0, dp(16), 0); r.minimumHeight = dp(52)
            r.addView(IconView(this, icon, Color.WHITE, 23).apply {
                layoutParams = LinearLayout.LayoutParams(dp(40), dp(40)) })
            r.addView(tv(label, DS.T_TITLE, Color.WHITE).apply { setPadding(dp(8), 0, 0, 0) })
            r.foreground = ripple(); r.contentDescription = label
            r.safeClick { close(); action() }; sheet.addView(r)
        }
        item(Icon.PLAY, "Play") { playSong(list, s) }
        item(if (liked.contains(s.id)) Icon.HEART_FILL else Icon.HEART,
            if (liked.contains(s.id)) "Remove from liked" else "Like") {
            if (liked.contains(s.id)) liked.remove(s.id) else { liked.add(s.id); disliked.remove(s.id) }; sync() }
        item(if (saved.contains(s.id)) Icon.BOOKMARK_FILL else Icon.BOOKMARK,
            if (saved.contains(s.id)) "Remove from library" else "Save to library") {
            if (saved.contains(s.id)) saved.remove(s.id) else saved.add(s.id); sync() }
        item(Icon.DOWNLOAD, if (downloaded.contains(s.id)) "Remove download" else "Download") {
            if (downloaded.contains(s.id)) { Downloads.delete(this, s.id); downloaded.remove(s.id); sync() } else downloadSong(s) }
        item(Icon.PLUS, "Add to playlist") { showCreatePlaylist(s) }
        item(Icon.RADIO, "Start radio") { startRadio(s) }
        item(Icon.SCISSORS, "Share clip") { showShareClip(s) }
        item(Icon.CHAT, "Comments") { showComments(s) }
        item(Icon.MUSIC, "Make ringtone") { showShareClip(s, ringtone = true) }
        item(Icon.SHARE, "Share song") {
            shareText("${cleanTitle(s.title)} — ${s.artist}\n$BASE/?song=" + android.net.Uri.encode(s.id), "Share song") }
        item(Icon.PERSON, "Go to artist") { Catalog.artists().firstOrNull { it.name == s.artist }?.let { showArtist(it) } }
        if (s.album != null) item(Icon.DISC, "Go to album") {
            Catalog.albums().firstOrNull { it.artist == s.artist && it.name == s.album }?.let { showAlbum(it) } }
        overlay.addView(sheet, FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
        overlay.safeClick { close() }
        sheet.safeClick { }
        var downY = 0f
        sheet.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> { downY = e.rawY; false }
                MotionEvent.ACTION_MOVE -> {
                    val dy = e.rawY - downY
                    if (dy > 0) { sheet.translationY = dy; true } else false }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (sheet.translationY > dp(90)) close()
                    else sheet.animate().translationY(0f).setDuration(160).start()
                    false }
                else -> false
            }
        }
        root.addView(overlay, FrameLayout.LayoutParams(-1, -1))
        sheet.post {
            sheet.translationY = sheet.height.toFloat()
            sheet.animate().translationY(0f).setDuration(220)
                .setInterpolator(android.view.animation.DecelerateInterpolator()).start()
        }
    }

    private var homeChip = "All"; private var exploreChip = "New releases"; private var libChip = "Playlists"
    private fun showTab(t: String, closePlayerFirst: Boolean = true) {
        try {
            // A tab switch must never leave the full-screen player (or
            // a sheet) covering the new tab and its bottom bar: close
            // them first; playback continues in the mini player. A
            // background catalog refresh rebuilding the same tab is
            // not a tab switch and must not close a player the
            // listener just opened.
            // Flip the tab and its selected state FIRST: if closing
            // the player or building the page then fails, the bar
            // still shows where the listener tapped instead of
            // staying stuck on the previous tab.
            tab = t; backStack.clear(); buildBottomBar()
            closeOverlays(); hideKeyboard()
            if (closePlayerFirst && playerOverlay != null) closePlayer()
            Log.i("YidMusic", "tab $t pageGen=$pageGen")
            when (t) { "home" -> if (kidsMode) showKidsHome() else showHome(); "samples" -> showSamples(); "explore" -> showExplore(); else -> showLibrary() }
            // Resync selected state after the page build: a rebuild
            // or mini-player refresh during the build must not leave
            // the previous tab showing selected (QA41: Home taps,
            // Explore stayed selected for 115s).
            buildBottomBar()
            ui.postDelayed({ if (tab == t) buildBottomBar() }, 350)
        } catch (e: Throwable) { toast("Something went wrong. Try again.") }
    }
    private fun showHome(): Unit = page { l ->
        if (kidsMode) { /* kids home replaces the normal home */ }
        if (homeChip != "All" && homeChip != "New releases") homeChip = "All"
        chipsRow(l, listOf("All", "New releases", "Albums", "Weddings", "Artists"), homeChip) { c ->
            homeChip = c
            when (c) { "Albums" -> showAlbums(); "Weddings" -> showWeddings(); "Artists" -> showArtists(); else -> showHome() }
        }
        val albums = Catalog.albums(); val singles = Catalog.singles()
        val weddings = Catalog.weddings(); val artists = Catalog.artists()
        section(l, "New releases", "${albums.size} albums • newest first") { showAlbums() }
        shelf(l, albums.take(8).map { albumCard(it) })
        val pure = visiblePureSingles()
        val newSongs = pure.byNew({ it.newTs }, { it.isNewTagged }).take(10)
        if (newSongs.isNotEmpty()) {
            section(l, "New music", "Just added")
            newSongs.take(5).forEach { l.addView(songRow(it, newSongs)) }
        }
        section(l, "Quick picks", "Start radio based on a song")
        pure.take(6).forEach { l.addView(songRow(it, pure)) }
        // Below-fold sections build after this frame, one per post,
        // so Home is tappable at once and a song tap never queues
        // behind mix computation + dozens of cover loads. The page
        // generation guard drops chunks for a page already replaced.
        val gen = pageGen
        val hist = history.mapNotNull { Catalog.byId[it] }.filter { !it.wedding }
        ui.postDelayed({ if (gen == pageGen && l.isAttachedToWindow) {
            madeForYou(l)
            section(l, "Listen again", user?.name)
            shelf(l, (hist.ifEmpty { pure }).take(8).map { songCard(it) })
        } }, 400)
        ui.postDelayed({ if (gen == pageGen && l.isAttachedToWindow) {
            section(l, "Weddings", "${weddings.size} weddings • each wedding separate") { showWeddings() }
            shelf(l, weddings.take(6).map { weddingCard(it) })
            section(l, "Artists", "${artists.size} artists") { showArtists() }
            shelf(l, artists.take(8).map { artistCard(it) })
        } }, 800)
    }
    private fun weddingCover(w: Wedding): String? =
        w.list.firstOrNull { !it.artistImg.isNullOrBlank() }?.artistImg?.let { ownUrl(it) }?.ifBlank { null }
            ?: w.list.firstOrNull()?.coverUrl
    private fun weddingCard(w: Wedding, width: Int = shelfWideW()): LinearLayout {
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.layoutParams = LinearLayout.LayoutParams(dp(width), -2).apply { rightMargin = dp(DS.GAP) }
        l.addView(img(weddingCover(w), width, width * 9 / 16, DS.R_CARD, w.name, Icon.RINGS))
        l.contentDescription = "Wedding: ${w.name}"
        cardTexts(l, w.name, "Wedding" + (if (w.day.isNotBlank()) " • ${w.day}" else "") + " • ${w.list.size} tracks")
        l.safeClick { showWedding(w) }; return l
    }
    private fun artistCard(a: Artist, w: Int = 108): LinearLayout {
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL; l.gravity = Gravity.CENTER_HORIZONTAL
        l.layoutParams = LinearLayout.LayoutParams(dp(w), -2).apply { rightMargin = dp(8) }
        l.addView(circleImg(a.cover, w - 12, a.name))
        l.addView(tv(a.name, DS.T_SUB, Color.WHITE, false, 2).apply {
            gravity = Gravity.CENTER; setPadding(dp(2), dp(8), dp(2), 0)
            layoutParams = LinearLayout.LayoutParams(-1, dp(textH(36))) })
        l.addView(tv("${a.songs} songs", DS.T_CAPTION, MUT).apply { gravity = Gravity.CENTER })
        l.contentDescription = "Artist: ${a.name}"
        l.safeClick { showArtist(a) }; return l
    }
    private fun showSamples() {
        try { showSamplesInner() } catch (e: Throwable) {
            // Never throw the listener out of the app: fall back to a list.
            val videos = visibleSamples().byNew({ it.newTs }, { it.isNewTagged })
            showSongList("Samples", videos, push = false)
        }
    }
    private fun showSamplesInner() {
        pageGen++; currentPage = { showSamples() }
        content.removeAllViews()
        val videos = visibleSamples().byNew({ it.newTs }, { it.isNewTagged })
        if (videos.isEmpty()) {
            content.addView(emptyState(Icon.SAMPLES, "No samples yet", "Music videos will appear here."),
                FrameLayout.LayoutParams(-1, -1)); return
        }
        val rv = RecyclerView(this)
        rv.layoutManager = LinearLayoutManager(this)
        rv.overScrollMode = View.OVER_SCROLL_NEVER; rv.itemAnimator = null
        PagerSnapHelper().attachToRecyclerView(rv)
        val pageH = (minOf(screenHDp(), 900) * 0.72f * resources.displayMetrics.density).toInt()
        rv.adapter = SimpleAdapter(minOf(videos.size, 40),
            create = { FrameLayout(it) },
            bind = { v, i ->
                val s = videos[i]; noteVisibleForWarm(s); val card = v as FrameLayout
                card.layoutParams = FrameLayout.LayoutParams(-1, pageH)
                val cover = img(s.coverUrl, screenDp(), (pageH / resources.displayMetrics.density).toInt(), 0, s.title, Icon.VIDEO)
                cover.layoutParams = FrameLayout.LayoutParams(-1, -1)
                card.addView(cover)
                val shade = View(this); shade.background = GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                    intArrayOf(Color.argb(70, 0, 0, 0), Color.TRANSPARENT, Color.argb(225, 0, 0, 0)))
                card.addView(shade, FrameLayout.LayoutParams(-1, -1))
                val playMark = FrameLayout(this); playMark.background = bg(Color.argb(110, 0, 0, 0), 36)
                playMark.layoutParams = FrameLayout.LayoutParams(dp(72), dp(72), Gravity.CENTER)
                playMark.addView(IconView(this, Icon.PLAY, Color.WHITE, 34),
                    FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
                card.addView(playMark)
                val cap = LinearLayout(this); cap.orientation = LinearLayout.VERTICAL
                cap.layoutDirection = View.LAYOUT_DIRECTION_LTR
                cap.addView(tv(s.title, 16f, Color.WHITE, true, 2))
                cap.addView(tv(s.artist, DS.T_SUB, Color.LTGRAY).apply { setPadding(0, dp(4), 0, 0) })
                val capLp = FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM)
                capLp.setMargins(dp(DS.PAGE), 0, dp(84), dp(20))
                card.addView(cap, capLp)
                val rail = LinearLayout(this); rail.orientation = LinearLayout.VERTICAL
                rail.gravity = Gravity.CENTER_HORIZONTAL
                fun railBtn(icon: Icon, label: String, click: (IconView) -> Unit) {
                    val b = LinearLayout(this); b.orientation = LinearLayout.VERTICAL; b.gravity = Gravity.CENTER_HORIZONTAL
                    b.setPadding(0, dp(9), 0, dp(2))
                    val c = FrameLayout(this); c.background = bg(Color.argb(120, 30, 30, 30), 26)
                    c.layoutParams = LinearLayout.LayoutParams(dp(52), dp(52))
                    val iv = IconView(this, icon, Color.WHITE, 25)
                    c.addView(iv, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER)); b.addView(c)
                    b.addView(tv(label, DS.T_NAV, Color.WHITE).apply { gravity = Gravity.CENTER; setPadding(0, dp(4), 0, 0) })
                    b.contentDescription = label; b.safeClick { click(iv) }; rail.addView(b)
                }
                railBtn(if (liked.contains(s.id)) Icon.HEART_FILL else Icon.HEART, "Like") { iv ->
                    if (liked.contains(s.id)) liked.remove(s.id) else liked.add(s.id); sync()
                    iv.set(if (liked.contains(s.id)) Icon.HEART_FILL else Icon.HEART, Color.WHITE) }
                railBtn(Icon.DOWNLOAD, "Download") { downloadSong(s) }
                railBtn(Icon.MORE_VERT, "More") { songMenu(s, videos) }
                val railLp = FrameLayout.LayoutParams(dp(68), -2, Gravity.BOTTOM or Gravity.END)
                railLp.setMargins(0, 0, dp(6), dp(52))
                card.addView(rail, railLp)
                card.contentDescription = "Sample video: ${cleanTitle(s.title)} by ${s.artist}"
                card.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
                val playSample = {
                    videoMode = true
                    queue = videos; queueIndex = i; pendingSong = s; userPaused = false
                    // Stream first, overlay second (same frame): the
                    // player build must not delay the first bytes.
                    try { playQueue(videos, i, showMini = false, explicitTap = true) } catch (e: Throwable) {}
                    try { openPlayer() } catch (e: Throwable) { refreshMini() }
                }
                card.safeClick { playSample() }
                cover.safeClick { playSample() }
                shade.safeClick { playSample() }
                playMark.safeClick { playSample() }
                cap.safeClick { playSample() }
            })
        content.addView(rv, FrameLayout.LayoutParams(-1, -1))
    }
    private fun showExplore(): Unit = page { l ->
        if (exploreChip != "New releases" && exploreChip != "Charts") exploreChip = "New releases"
        chipsRow(l, listOf("New releases", "Albums", "Weddings", "Artists", "Charts"), exploreChip) { c ->
            exploreChip = c
            when (c) { "Albums" -> showAlbums(); "Weddings" -> showWeddings(); "Artists" -> showArtists(); else -> showExplore() }
        }
        when (exploreChip) {
            "Charts" -> {
                val songs = topChartSongs()
                section(l, "Top songs", "${songs.size} songs")
                songs.take(20).forEach { l.addView(songRow(it, songs)) }
                val artists = Catalog.artists()
                section(l, "Top artists", "${artists.size} artists") { showArtists() }
                shelf(l, artists.take(16).map { artistCard(it) })
                section(l, "Top music videos")
                shelf(l, visibleMusicVideos().take(14).map { songCard(it) })
            }
            else -> {
                val albums = Catalog.albums(); val singles = Catalog.singles()
                section(l, "Albums", "${albums.size} albums") { showAlbums() }
                shelf(l, albums.take(6).map { albumCard(it) })
                madeForYou(l)
                section(l, "New releases", "New singles, newest first")
                val newSingles = visiblePureSingles().byNew({ it.newTs }, { it.isNewTagged })
                newSingles.take(20).forEach { l.addView(songRow(it, newSingles)) }
            }
        }
    }
    private fun showLibrary(): Unit = page { l ->
        if (libChip != "Playlists") libChip = "Playlists"
        chipsRow(l, listOf("Playlists", "Albums", "Artists", "Weddings", "Downloads"), libChip) { c ->
            libChip = c
            when (c) { "Albums" -> showAlbums(); "Artists" -> showArtists(); "Weddings" -> showWeddings();
                "Downloads" -> showDownloads(); else -> showLibrary() }
        }
        fun libRow(icon: Icon, title: String, sub: String, click: () -> Unit) {
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.setPadding(dp(DS.PAGE), dp(8), dp(12), dp(8)); row.minimumHeight = dp(72)
            val ic = FrameLayout(this); ic.background = bg(CHIP, DS.R_CARD)
            ic.layoutParams = LinearLayout.LayoutParams(dp(56), dp(56))
            ic.addView(IconView(this, icon, Color.WHITE, 26), FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
            row.addView(ic)
            val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(14), 0, 0, 0)
            texts.addView(tv(title, DS.T_TITLE, Color.WHITE))
            texts.addView(tv(sub, DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
            row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
            row.addView(IconView(this, Icon.CHEVRON_RIGHT, MUT, 22))
            row.foreground = ripple(); row.contentDescription = title
            row.safeClick { click() }; l.addView(row)
        }
        val like = Catalog.songs.filter { liked.contains(it.id) }
        val dl = Catalog.songs.filter { downloaded.contains(it.id) && Downloads.has(this, it.id) }
        val hist = history.mapNotNull { Catalog.byId[it] }
        libRow(Icon.PLUS, "New playlist", "Make your own list of songs") { showCreatePlaylist() }
        playlists.forEach { p -> playlistRow(l, p) }
        libRow(Icon.DOWNLOAD, "Import playlist", "Paste a playlist link") { importPlaylistDialog() }
        libRow(Icon.RINGS, "Wedding planner", "A playlist for every part") { showWeddingPlanner() }
        libRow(Icon.HEART_FILL, "Liked music", "Playlist • ${like.size} songs") { showSongList("Liked music", like) }
        libRow(Icon.DOWNLOAD, "Downloads", "${dl.size} on this phone • ${fmtBytes(Downloads.size(this))}") { showDownloads() }
        libRow(Icon.CLOCK, "History", "${hist.size} songs") { showSongList("History", hist) }
        libRow(Icon.DISC, "Albums", "${Catalog.albums().size} albums") { showAlbums() }
        libRow(Icon.PERSON, "Artists", "${Catalog.artists().size} artists") { showArtists() }
        libRow(Icon.RINGS, "Weddings", "${Catalog.weddings().size} weddings") { showWeddings() }
        val savedList = Catalog.songs.filter { saved.contains(it.id) }
        section(l, "Saved", "${savedList.size} songs")
        if (savedList.isEmpty()) l.addView(tv("Songs you save will appear here.", DS.T_SUB, MUT)
            .apply { setPadding(dp(DS.PAGE), 0, dp(DS.PAGE), 0) })
        savedList.take(30).forEach { l.addView(songRow(it, savedList)) }
    }
    private fun fmtBytes(b: Long) = when { b >= 1_000_000_000 -> "%.1f GB".format(b / 1e9); b >= 1_000_000 -> "%.0f MB".format(b / 1e6); b >= 1000 -> "%.0f KB".format(b / 1e3); else -> "$b B" }
    private fun backHeader(l: LinearLayout, title: String, sub: String? = null) {
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.layoutDirection = View.LAYOUT_DIRECTION_LTR
        row.setPadding(dp(4), dp(6), dp(DS.PAGE), dp(6))
        row.addView(iconBtn(Icon.BACK, desc = "Back") { goBack() })
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL
        texts.addView(tv(title, 19f, Color.WHITE, true))
        if (sub != null) texts.addView(tv(sub, DS.T_SUB, MUT).apply { setPadding(0, dp(2), 0, 0) })
        row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f)); l.addView(row)
    }
    private var albumSort = "Recent"; private var albumQuery = ""
    private fun showAlbums(push: Boolean = true) {
        if (push) pushBack(); closeOverlays()
        var albums = Catalog.albums()
        if (albumQuery.isNotBlank()) albums = albums.filter { norm(it.name).contains(norm(albumQuery)) || norm(it.artist).contains(norm(albumQuery)) }
        albums = when (albumSort) { "A–Z" -> albums.sortedBy { it.name.lowercase() }; "Most songs" -> albums.sortedByDescending { it.list.size }; else -> albums }
        val cols = ((screenDp() - DS.PAGE * 2 + DS.GAP) / 162).coerceIn(2, 5)
        val cardW = (screenDp() - DS.PAGE * 2 - DS.GAP * (cols - 1)) / cols
        val rv = RecyclerView(this)
        rv.layoutManager = GridLayoutManager(this, cols)
        rv.setPadding(dp(DS.PAGE - DS.GAP / 2), dp(4), dp(DS.PAGE - DS.GAP / 2), dp(24)); rv.clipToPadding = false
        rv.adapter = SimpleAdapter(albums.size,
            create = { LinearLayout(it) },
            bind = { v, i ->
                val box = v as LinearLayout; box.orientation = LinearLayout.VERTICAL
                box.setPadding(dp(DS.GAP / 2), dp(6), dp(DS.GAP / 2), dp(10))
                box.addView(albumCard(albums[i], cardW).apply {
                    (layoutParams as LinearLayout.LayoutParams).rightMargin = 0 })
            })
        listPage({ showAlbums(false) }, { l ->
            backHeader(l, "Albums", "${Catalog.albums().size} albums")
            val search = EditText(this); search.hint = "Search albums"; search.setHintTextColor(DS.FAINT)
            search.setTextColor(Color.WHITE); search.textSize = 15f
            search.background = bg(CARD, DS.R_PILL); search.setPadding(dp(18), dp(12), dp(18), dp(12))
            search.setText(albumQuery); search.setSelection(albumQuery.length)
            search.layoutParams = LinearLayout.LayoutParams(-1, -2).apply { setMargins(dp(DS.PAGE), dp(6), dp(DS.PAGE), dp(2)) }
            search.setOnEditorActionListener { _, _, _ -> albumQuery = search.text.toString(); showAlbums(false); true }
            l.addView(search)
            chipsRow(l, listOf("Recent", "A–Z", "Most songs"), albumSort) { albumSort = it; showAlbums(false) }
            if (albums.isEmpty()) l.addView(emptyState(Icon.DISC, "No albums found", "Try a different search."))
        }, rv)
    }
    private fun playShuffleRow(l: LinearLayout, list: List<Song>) {
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
        row.setPadding(dp(DS.PAGE), dp(16), dp(DS.PAGE), dp(8))
        fun pill(icon: Icon, label: String, bgC: Int, fg: Int, click: () -> Unit): LinearLayout {
            val b = LinearLayout(this); b.orientation = LinearLayout.HORIZONTAL; b.gravity = Gravity.CENTER
            b.background = bg(bgC, DS.R_PILL)
            b.addView(IconView(this, icon, fg, 20))
            b.addView(tv("  $label", 15f, fg, true))
            b.safeClick { click() }; return b
        }
        row.addView(pill(Icon.PLAY, "Play", Color.WHITE, Color.BLACK) { playQueue(list, 0) },
            LinearLayout.LayoutParams(0, dp(50), 1f).apply { rightMargin = dp(10) })
        row.addView(pill(Icon.SHUFFLE, "Shuffle", CHIP, Color.WHITE) { shuffleOn = true; playQueue(list.shuffled(), 0) },
            LinearLayout.LayoutParams(0, dp(50), 1f))
        l.addView(row)
    }
    private fun detailHero(l: LinearLayout, url: String?, label: String, icon: Icon, wide: Boolean = false) {
        val w = minOf(screenDp() - DS.PAGE * 2, if (wide) 520 else 340)
        val h = if (wide) w * 9 / 16 else w
        val cover = img(url, w, h, 12, label, icon, fit = true)
        cover.layoutParams = LinearLayout.LayoutParams(dp(w), dp(h)).apply {
            gravity = Gravity.CENTER_HORIZONTAL; setMargins(dp(DS.PAGE), dp(10), dp(DS.PAGE), 0) }
        l.addView(cover)
    }
    private fun showAlbum(a: Album) { pushBack(); closeOverlays(); page { l ->
        backHeader(l, a.name, "Album • ${a.artist} • ${a.list.size} songs")
        detailHero(l, a.list.firstOrNull()?.coverUrl, a.name, Icon.DISC)
        playShuffleRow(l, a.list)
        a.list.forEachIndexed { i, s -> val n = Catalog.trackNo(s).takeIf { it != 999 } ?: (i + 1); l.addView(songRow(s, a.list, "$n • ${s.artist}")) }
    } }
    private fun showArtists(push: Boolean = true) {
        if (push) pushBack(); closeOverlays()
        val artists = Catalog.artists()
        val cols = (screenDp() / 110).coerceIn(3, 6)
        val cardW = (screenDp() - DS.PAGE * 2) / cols
        val rv = RecyclerView(this)
        rv.layoutManager = GridLayoutManager(this, cols)
        rv.setPadding(dp(DS.PAGE), dp(8), dp(DS.PAGE), dp(24)); rv.clipToPadding = false
        rv.adapter = SimpleAdapter(artists.size,
            create = { LinearLayout(it) },
            bind = { v, i ->
                val box = v as LinearLayout; box.orientation = LinearLayout.VERTICAL; box.gravity = Gravity.CENTER_HORIZONTAL
                box.setPadding(0, dp(8), 0, dp(12))
                box.addView(artistCard(artists[i], cardW).apply {
                    (layoutParams as LinearLayout.LayoutParams).rightMargin = 0 })
            })
        listPage({ showArtists(false) }, { l ->
            backHeader(l, "Artists", "${artists.size} artists")
        }, rv)
    }
    private fun showArtist(a: Artist) { pushBack(); closeOverlays(); page { l ->
        backHeader(l, a.name, "${a.songs} songs • ${a.videos} videos • ${a.weddings} weddings")
        detailHero(l, a.cover, a.name, Icon.PERSON, wide = true)
        val songs = a.list.filter { !it.wedding && !it.isVideo }
        playShuffleRow(l, songs.ifEmpty { a.list })
        followRow(l, a)
        section(l, "Songs", "By date, newest first")
        if (songs.isEmpty()) l.addView(tv("No songs yet.", DS.T_SUB, MUT).apply { setPadding(dp(DS.PAGE), 0, 0, 0) })
        songs.take(60).forEach { l.addView(songRow(it, songs)) }
        val vids = a.list.filter { !it.wedding && it.isMusicVideo }
        if (vids.isNotEmpty()) { section(l, "Music videos"); shelf(l, vids.take(12).map { songCard(it) }) }
        val albums = Catalog.albums().filter { it.artist == a.name }
        if (albums.isNotEmpty()) { section(l, "Albums", "${albums.size} albums"); shelf(l, albums.map { albumCard(it) }) }
        val weds = Catalog.weddings().filter { w -> w.list.any { it.artists.contains(a.name) } }
        if (weds.isNotEmpty()) { section(l, "Weddings", "${weds.size} weddings"); shelf(l, weds.map { weddingCard(it) }) }
    } }
    private fun showWeddings(push: Boolean = true) {
        if (push) pushBack(); closeOverlays()
        val weddings = Catalog.weddings()
        val rv = RecyclerView(this)
        rv.layoutManager = LinearLayoutManager(this)
        rv.setPadding(0, dp(4), 0, dp(24)); rv.clipToPadding = false
        rv.adapter = SimpleAdapter(weddings.size,
            create = { LinearLayout(it) },
            bind = { v, i ->
                val w = weddings[i]; val row = v as LinearLayout
                row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
                row.layoutDirection = View.LAYOUT_DIRECTION_LTR
                row.setPadding(dp(DS.PAGE), dp(7), dp(12), dp(7)); row.minimumHeight = dp(76)
                row.addView(img(weddingCover(w), 104, 62, DS.R_THUMB, w.name, Icon.RINGS))
                val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL
                texts.setPadding(dp(14), 0, dp(4), 0)
                texts.addView(tv(w.name, DS.T_TITLE, Color.WHITE, false, 2))
                texts.addView(tv("Wedding" + (if (w.day.isNotBlank()) " • ${w.day}" else "") + " • ${w.list.size} tracks",
                    DS.T_CAPTION, MUT).apply { setPadding(0, dp(3), 0, 0) })
                row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
                row.addView(IconView(this, Icon.CHEVRON_RIGHT, MUT, 22))
                row.foreground = ripple()
                row.safeClick { showWedding(w) }
            })
        listPage({ showWeddings(false) }, { l ->
            backHeader(l, "Weddings", "${weddings.size} weddings • each wedding separate")
            if (weddings.isEmpty()) l.addView(emptyState(Icon.RINGS, "No weddings yet", "Weddings will appear here, each one separate."))
        }, rv)
    }
    private fun showWedding(w: Wedding) { pushBack(); closeOverlays(); page { l ->
        backHeader(l, w.name, "Wedding • ${w.list.size} tracks")
        detailHero(l, weddingCover(w), w.name, Icon.RINGS, wide = true)
        playShuffleRow(l, w.list)
        w.list.forEachIndexed { i, s -> val n = Catalog.trackNo(s).takeIf { it != 999 } ?: (i + 1); l.addView(songRow(s, w.list, "$n • ${s.artist}")) }
    } }
    private fun showSongList(title: String, list: List<Song>, push: Boolean = true) {
        if (push) pushBack(); closeOverlays()
        val rv = RecyclerView(this)
        rv.layoutManager = LinearLayoutManager(this)
        rv.setPadding(0, dp(4), 0, dp(24)); rv.clipToPadding = false
        rv.adapter = SimpleAdapter(list.size,
            create = { LinearLayout(it) },
            bind = { v, i -> (v as LinearLayout).addView(songRow(list[i], list),
                LinearLayout.LayoutParams(-1, -2)) })
        listPage({ showSongList(title, list, false) }, { l ->
            backHeader(l, title, "${list.size} songs")
            if (list.isNotEmpty()) playShuffleRow(l, list)
            else l.addView(emptyState(Icon.MUSIC, "Nothing here yet", "Songs you play and like will appear here."))
        }, rv)
    }
    private fun showDownloads(push: Boolean = true) {
        if (push) pushBack(); closeOverlays()
        val dl = Catalog.songs.filter { downloaded.contains(it.id) && Downloads.has(this, it.id) }
        val rv = RecyclerView(this)
        rv.layoutManager = LinearLayoutManager(this)
        rv.setPadding(0, dp(4), 0, dp(24)); rv.clipToPadding = false
        rv.adapter = SimpleAdapter(dl.size,
            create = { LinearLayout(it) },
            bind = { v, i -> (v as LinearLayout).addView(songRow(dl[i], dl, "Downloaded • ${dl[i].artist}"),
                LinearLayout.LayoutParams(-1, -2)) })
        listPage({ showDownloads(false) }, { l ->
            backHeader(l, "Downloads", "${dl.size} on this phone • ${fmtBytes(Downloads.size(this))}")
            if (dl.isNotEmpty()) {
                playShuffleRow(l, dl)
                val clear = tv("Remove all downloads", DS.T_TITLE, DS.ERROR)
                clear.setPadding(dp(DS.PAGE), dp(16), dp(DS.PAGE), dp(8))
                clear.safeClick {
                    AlertDialog.Builder(this).setTitle("Remove all downloads?")
                        .setPositiveButton("Remove") { _, _ -> Downloads.clear(this); downloaded.clear(); sync(); showDownloads(false) }
                        .setNegativeButton("Cancel", null).show()
                }; l.addView(clear)
            } else l.addView(emptyState(Icon.DOWNLOAD, "No downloads yet",
                "Download a song to listen without internet."))
        }, rv)
    }

    fun norm(s: String): String = normCache.getOrPut(s) { normRaw(s) }
    private val normMarksRe = Regex("[\u0591-\u05C7]")
    private val normApostropheRe = Regex("['\u2019\u2018`\u00B4\u05F3\u05F4]")
    private val normVavRe = Regex("ו{2,}")
    private val normYodRe = Regex("י{2,}")
    private val normPunctRe = Regex("[^\\p{L}\\p{N} ]")
    private val normSpaceRe = Regex("\\s+")
    private fun normRaw(s: String): String {
        var t = s.lowercase()
        // Strip Hebrew vowel points, fold final letters, unify Yiddish spellings.
        t = t.replace(normMarksRe, "")
        // Apostrophes join, they do not split: don't -> dont, ר׳ -> ר.
        t = t.replace(normApostropheRe, "")
        t = t.replace("ך", "כ").replace("ם", "מ").replace("ן", "נ").replace("ף", "פ").replace("ץ", "צ")
        t = t.replace("װ", "וו").replace("ױ", "וי").replace("ײ", "יי")
        // Collapse double-vav / double-yod spellings (וויינבערגער and
        // ויינבערגער, חיים and חיימ) so spelling variants land on one
        // form on both the query side and the catalog side.
        t = t.replace(normVavRe, "ו").replace(normYodRe, "י")
        return t.replace(normPunctRe, " ").replace(normSpaceRe, " ").trim()
    }
    // English <-> Hebrew/Yiddish equivalents: every form in a group
    // matches every other form, in both directions. Forms are stored
    // norm()-ed, so final-letter and double-vav/yod folding above
    // already applies to them.
    private val aliasGroups = listOf(
        listOf("shalom", "שלום"), listOf("aleichem", "alechem", "עליכם"),
        listOf("simcha", "simche", "שמחה"), listOf("simchas", "simchat", "שמחת"),
        listOf("nigun", "niggun", "nigunim", "ניגון", "ניגונים"),
        listOf("wedding", "weddings", "chasunah", "chasuna", "chasene", "חתונה", "חתונות"),
        listOf("hora", "הארא", "הורה"), listOf("yidden", "yidn", "yiden", "יודן", "יידן"),
        listOf("kalman", "kalmy", "kalmen", "קלמי", "קלמן"),
        listOf("schwartz", "shwartz", "shvarts", "שווארץ", "שוורץ"),
        listOf("gutman", "guttman", "גוטמאן", "גוטמן"),
        listOf("falkowitz", "falkovits", "פאלקאוויטש", "פאלקאוויץ"),
        listOf("schnitzler", "shnitzler", "שניצלער", "שניצלר"),
        listOf("samet", "סאמעט", "סאמט"),
        listOf("hershy", "hershi", "hersh", "הערשי", "הערש"),
        listOf("zanvil", "zanvel", "זאנוויל", "זאנוועל"),
        listOf("weinberger", "וויינבערגער", "ויינבערגער"),
        listOf("lipa", "lippa", "ליפא"),
        listOf("shabbos", "shabbat", "shabes", "שבת"),
        listOf("choir", "makhela", "מקהלה", "מקהלת"),
        listOf("acapella", "acappella", "אקאפלה", "אקאפעללא", "אקאפעלא"),
        listOf("children", "kids", "kinder", "ילדים", "קינדער", "ילד"),
        listOf("zemirot", "zmiros", "zemiros", "זמירות"),
        listOf("dance", "dancing", "tants", "טאנץ", "טאנצן"),
        listOf("kumzitz", "kumzits", "קומזיץ"),
        listOf("menucha", "meniche", "מנוחה"),
        listOf("mazel", "mazal", "מזל"), listOf("tov", "טוב"), listOf("yom", "יום"),
        listOf("freilach", "freilich", "freylekh", "פריילאך", "פרייליך"),
        listOf("chasidic", "hasidic", "chassidish", "חסידיש", "חסידי"),
        listOf("chabad", "חבד"), listOf("breslov", "breslev", "ברסלב"),
        listOf("sukkos", "sukkot", "סוכות"), listOf("pesach", "passover", "פסח"),
        listOf("chanukah", "hanukkah", "chanuka", "חנוכה"),
        listOf("purim", "פורים"), listOf("shavuot", "shavuos", "שבועות"),
        listOf("kippur", "כיפור"), listOf("torah", "תורה"),
        listOf("tehillim", "psalms", "תהילים"),
        listOf("tefillah", "tefilla", "תפילה"), listOf("davening", "דאווענען"),
        listOf("kaddish", "קדיש"), listOf("shema", "שמע"), listOf("hallel", "הלל"),
        listOf("song", "songs", "שיר", "שירים"),
        listOf("music", "muzik", "muzika", "מוזיק", "מוסיקה"),
        listOf("singer", "zamar", "זינגער", "זמר"), listOf("album", "אלבום"),
        listOf("melech", "king", "מלך"), listOf("hashem", "השם"),
        listOf("baruch", "ברוך"), listOf("yehi", "יהי"), listOf("ani", "אני"),
        listOf("kol", "קול"), listOf("bracha", "beracha", "blessing", "ברכה"),
        listOf("mitzvah", "mitzva", "מצוה", "מצווה"),
        listOf("chuppah", "chupa", "חופה"), listOf("kallah", "kala", "כלה"),
        listOf("chosson", "chatan", "chosn", "חתן"),
        listOf("badchan", "badchen", "בדחן"), listOf("grammen", "גראמען"),
        listOf("march", "מארש"), listOf("waltz", "וואלץ"),
        listOf("remix", "רימיקס"), listOf("medley", "מעדלי"),
        listOf("bochur", "בחור"), listOf("bochurim", "בחורים"),
        listOf("yeshiva", "ישיבה"), listOf("rebbe", "rabbi", "רבי"),
        listOf("tzaddik", "tzadik", "צדיק"), listOf("geulah", "גאולה"),
        listOf("moshiach", "mashiach", "messiah", "משיח"),
        listOf("yerushalayim", "jerusalem", "ירושלים"), listOf("eretz", "ארץ"),
        listOf("lechaim", "lchaim", "לחיים"),
        listOf("rikud", "rikudim", "ריקוד", "ריקודים"),
        listOf("sheva", "שבע"), listOf("brachos", "berachot", "ברכות"),
        listOf("rosh", "ראש"), listOf("hashana", "hashanah", "השנה"),
        listOf("avraham", "avrohom", "אברהם"), listOf("fried", "פריד"),
        listOf("yaakov", "yakov", "יעקב"), listOf("shwekey", "שוואקי"),
        listOf("shmuel", "שמואל"), listOf("mordechai", "mordche", "מרדכי"),
        listOf("michoel", "michael", "מיכאל"), listOf("yossi", "yosi", "יוסי"),
        listOf("dovid", "david", "דוד"), listOf("chaim", "חיים"),
        listOf("moshe", "moishe", "משה"), listOf("yankel", "yankele", "יענקל"),
        listOf("bleich", "בלייך"), listOf("schmeltzer", "שמעלצער"),
        listOf("shloime", "shlomo", "שלמה"), listOf("yisroel", "yisrael", "ישראל"),
        listOf("aharon", "aron", "אהרן"), listOf("eliezer", "אליעזר"),
        listOf("yehuda", "יהודה"), listOf("naftali", "נפתלי"),
        listOf("binyamin", "benjamin", "בנימין"), listOf("yosef", "joseph", "יוסף"),
        listOf("menachem", "מנחם"), listOf("shimon", "שמעון"),
        listOf("levi", "levy", "לוי"), listOf("cohen", "kohen", "כהן"),
        listOf("mendy", "מענדי"), listOf("sruli", "שרולי"),
        listOf("pinny", "פיני"), listOf("berri", "בערי"), listOf("ben", "בן"),
        listOf("friedman", "פרידמאן"), listOf("goldman", "גאלדמאן"),
        listOf("stern", "שטערן"), listOf("weiss", "weis", "ווייס"),
        listOf("klein", "קליין"), listOf("horowitz", "horovitz", "הורוויץ"),
        listOf("katz", "קאץ"), listOf("rosenberg", "ראזענבערג"),
        listOf("feldman", "פעלדמאן"), listOf("stein", "שטיין"),
        listOf("berger", "בערגער"), listOf("green", "גרין"),
        listOf("weber", "וועבער"))
    private val phraseAliasGroups = listOf(
        listOf("hershy bleich", "הערשי בלייך"),
        listOf("avraham fried", "אברהם פריד"),
        listOf("yaakov shwekey", "יעקב שוואקי"),
        listOf("mordechai ben david", "מרדכי בן דוד", "mbd"),
        listOf("ben david", "בן דוד"),
        listOf("lipa schmeltzer", "ליפא שמעלצער"),
        listOf("kalmy schwartz", "kalman schwartz", "קלמי שווארץ"),
        listOf("zanvil weinberger", "זאנוויל וויינבערגער"),
        listOf("shalom aleichem", "שלום עליכם"),
        listOf("mazel tov", "mazal tov", "מזל טוב"),
        listOf("sheva brachos", "שבע ברכות"),
        listOf("rosh hashana", "rosh hashanah", "ראש השנה"),
        listOf("yom tov", "יום טוב"), listOf("simchas torah", "שמחת תורה"),
        listOf("a capella", "אקאפלה"))
    private fun buildAliasMap(groups: List<List<String>>): Map<String, List<String>> {
        val m = HashMap<String, MutableSet<String>>()
        for (g in groups) {
            val forms = g.map { norm(it) }.filter { it.isNotBlank() }.distinct()
            for (f in forms) m.getOrPut(f) { mutableSetOf() }
                .addAll(forms.filter { it != f })
        }
        return m.mapValues { it.value.toList() }
    }
    private val wordAliases: Map<String, List<String>> by lazy { buildAliasMap(aliasGroups) }
    private val phraseAliases: Map<String, List<String>> by lazy { buildAliasMap(phraseAliasGroups) }
    private fun editDist(a: String, b: String): Int {
        if (abs(a.length - b.length) > 2) return 99
        val dp = Array(a.length + 1) { IntArray(b.length + 1) }
        for (i in 0..a.length) dp[i][0] = i
        for (j in 0..b.length) dp[0][j] = j
        for (i in 1..a.length) for (j in 1..b.length) {
            dp[i][j] = minOf(dp[i - 1][j] + 1, dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + if (a[i - 1] == b[j - 1]) 0 else 1)
        }
        return dp[a.length][b.length]
    }
    // Ranked search. A query is prepared once per search (not once per
    // song): its words, each word's alias variants (literal first), and
    // whole-phrase alias variants.
    private class SearchQuery(val words: List<String>,
        val variants: List<List<String>>, val phrases: List<String>)
    private fun prepareSearch(q: String): SearchQuery? {
        val nq = norm(q); if (nq.isBlank()) return null
        val words = nq.split(" ").filter { it.isNotBlank() }
        if (words.isEmpty()) return null
        return SearchQuery(words,
            words.map { w -> (listOf(w) + (wordAliases[w] ?: emptyList())).distinct() },
            (listOf(nq) + (phraseAliases[nq] ?: emptyList())).distinct())
    }
    // Score tiers by field role: 0 = title/name, 1 = artist,
    // 2 = album/cls/tags. Exact title/name > starts with the phrase >
    // every word exact > word prefix > substring > typo. An exact
    // artist is strong (880: under an exact/starting title, over a
    // title that merely contains the words), so searching a singer
    // puts the singer and then their songs first. A match that only
    // works through an alias scores a little under the same literal
    // match. 0 = no match: every query word must match somewhere.
    private val tierExact = intArrayOf(1000, 880, 500)
    private val tierStarts = intArrayOf(900, 800, 470)
    private val tierPhraseIn = intArrayOf(840, 760, 440)
    private val tierReordered = intArrayOf(860, 750, 460)
    private val tierWordExact = intArrayOf(800, 730, 450)
    private val tierPrefix = intArrayOf(650, 590, 400)
    private val tierReversePrefix = intArrayOf(560, 510, 370)
    private val tierSubstring = intArrayOf(540, 500, 360)
    private val tierTypo1 = intArrayOf(380, 340, 220)
    private val tierTypo2 = intArrayOf(300, 270, 180)
    // Best score for one query word (with its alias variants) in one
    // already-norm()-ed field.
    private fun wordFieldScore(variants: List<String>, fieldWords: List<String>, role: Int): Int {
        var best = 0
        for ((vi, v) in variants.withIndex()) {
            val penalty = if (vi == 0) 0 else 20
            var s = 0
            for (hw in fieldWords) {
                val cand = when {
                    hw == v -> tierWordExact[role]
                    v.length >= 2 && hw.startsWith(v) -> tierPrefix[role]
                    hw.length >= 4 && v.startsWith(hw) && v.length - hw.length <= 3 ->
                        tierReversePrefix[role]
                    v.length >= 3 && hw.contains(v) -> tierSubstring[role]
                    else -> 0
                }
                if (cand > s) s = cand
                if (s == tierWordExact[role]) break
            }
            // Typo tolerance on the literal form only (Hebrew, Yiddish
            // and English alike): 1 edit, or 2 for longer words. Alias
            // forms are already exact spellings, and typo-checking
            // every alias against every word of every song is the one
            // expensive path in a full-catalog scan.
            if (s == 0 && vi == 0 && v.length >= 4) {
                val allowed = if (v.length >= 7) 2 else 1
                for (hw in fieldWords) {
                    if (abs(v.length - hw.length) > allowed) continue
                    val d = editDist(v, hw)
                    if (d in 1..allowed) {
                        val cand = if (d == 1) tierTypo1[role] else tierTypo2[role]
                        if (cand > s) s = cand
                        if (s == tierTypo1[role]) break
                    }
                }
            }
            if (s > 0 && s - penalty > best) best = s - penalty
            if (best == tierWordExact[role]) break
        }
        return best
    }
    // Whole-phrase score for one already-norm()-ed field: exact,
    // starts with the phrase at a word boundary, the phrase inside
    // the field in order, or the same words in another order.
    // Shorter fields rank over longer ones inside a tier.
    private fun phraseFieldScore(sq: SearchQuery, field: String,
                                 fieldWords: List<String>, role: Int): Int {
        val extraWords = maxOf(0, fieldWords.size - sq.words.size)
        val lengthPenalty = minOf(24, extraWords * 4)
        var best = 0
        for ((pi, p) in sq.phrases.withIndex()) {
            val penalty = if (pi == 0) 0 else 20
            val s = when {
                field == p -> tierExact[role] - penalty
                field.startsWith("$p ") -> tierStarts[role] - penalty - lengthPenalty
                p.contains(" ") && (field.contains(" $p ") || field.endsWith(" $p")) ->
                    tierPhraseIn[role] - penalty - lengthPenalty
                else -> 0
            }
            if (s > best) best = s
        }
        if (sq.words.size >= 2 && fieldWords.size == sq.words.size &&
            sq.variants.all { variants -> variants.any { it in fieldWords } }) {
            val s = tierReordered[role] - lengthPenalty
            if (s > best) best = s
        }
        return best
    }
    private fun searchScore(sq: SearchQuery, primary: String?,
                            secondary: String? = null, extra: String? = null): Int {
        val fields = listOfNotNull(
            primary?.let { 0 to norm(it) },
            secondary?.let { 1 to norm(it) },
            extra?.let { 2 to norm(it) })
            .filter { it.second.isNotBlank() }
            .map { Triple(it.first, it.second,
                it.second.split(" ").filter { w -> w.isNotBlank() }) }
        if (fields.isEmpty()) return 0
        var phraseBest = 0
        for ((role, field, fieldWords) in fields) {
            val s = phraseFieldScore(sq, field, fieldWords, role)
            if (s > phraseBest) phraseBest = s
        }
        // Every query word must match in some field (title word +
        // artist word is a match); the average of each word's best
        // field score ranks cross-field matches under same-field
        // ones. A whole-phrase alias match (mbd, a capella) stands
        // even when its words do not match one by one.
        var wordTotal = 0
        for (variants in sq.variants) {
            var best = 0
            for ((role, _, fieldWords) in fields) {
                val s = wordFieldScore(variants, fieldWords, role)
                if (s > best) best = s
                if (best == tierWordExact[0]) break
            }
            if (best == 0) return phraseBest
            wordTotal += best
        }
        return maxOf(wordTotal / sq.words.size, phraseBest)
    }
    private fun matches(q: String, vararg fields: String?): Boolean {
        val sq = prepareSearch(q) ?: return false
        if (fields.isEmpty()) return false
        val extra = fields.drop(2).filterNotNull().joinToString(" ")
        return searchScore(sq, fields[0], fields.getOrNull(1),
            extra.ifBlank { null }) > 0
    }
    private fun showSearch() {
        Log.i("YidMusic", "search open")
        val overlay = FrameLayout(this); overlay.setBackgroundColor(BG); overlay.tag = "overlay"
        overlay.layoutDirection = View.LAYOUT_DIRECTION_LTR
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        val bar = LinearLayout(this); bar.orientation = LinearLayout.HORIZONTAL; bar.gravity = Gravity.CENTER_VERTICAL
        bar.setPadding(dp(4), dp(10), dp(12), dp(8))
        bar.addView(iconBtn(Icon.BACK, desc = "Back") { hideKeyboard(); root.removeView(overlay) })
        val field = FrameLayout(this); field.background = bg(CARD, DS.R_PILL)
        val input = EditText(this); input.hint = "Search songs, albums, artists"; input.contentDescription = "Search songs, albums, artists"; input.setHintTextColor(DS.FAINT)
        input.setTextColor(Color.WHITE); input.textSize = 15f; input.background = null
        input.setPadding(dp(18), dp(12), dp(46), dp(12)); input.maxLines = 1
        input.imeOptions = android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH
        field.addView(input, FrameLayout.LayoutParams(-1, -2))
        val clear = iconBtn(Icon.CLOSE, 20, MUT, desc = "Clear search") { input.setText("") }
        clear.visibility = View.GONE
        field.addView(clear, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.END or Gravity.CENTER_VERTICAL))
        bar.addView(field, LinearLayout.LayoutParams(0, -2, 1f))
        bar.addView(iconBtn(Icon.MIC, 24, desc = "Voice search") {
            voiceSearch { q -> input.setText(q); input.setSelection(q.length) } })
        l.addView(bar)
        val results = LinearLayout(this); results.orientation = LinearLayout.VERTICAL
        results.setPadding(0, 0, 0, dp(28))
        val scroll = ScrollView(this); scroll.overScrollMode = View.OVER_SCROLL_NEVER
        scroll.addView(results); l.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
    fun renderSearchResults(results: LinearLayout, overlay: FrameLayout, q: String,
        songs: List<Song>, albums: List<Album>, artists: List<Artist>, weds: List<Wedding>,
        topSongScore: Int = 0, topArtistScore: Int = 0) {
        if (songs.isEmpty() && albums.isEmpty() && artists.isEmpty() && weds.isEmpty()) {
            results.addView(emptyState(Icon.SEARCH, "No results for \"$q\"",
                "Check the spelling, or try the singer's name."))
            return
        }
        // Top result is the best artist against the best song by
        // score (the lists arrive ranked); the artist keeps a tie,
        // as before. An exact song title therefore tops a singer
        // search result, and an exact singer tops their own songs.
        val topArtist = artists.firstOrNull()
        val topSong = songs.firstOrNull()
        if (topSong != null && (topArtist == null || topSongScore > topArtistScore)) {
            section(results, "Top result")
            results.addView(songRow(topSong, songs))
        } else topArtist?.let { a ->
            section(results, "Top result")
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.setPadding(dp(DS.PAGE), dp(6), dp(DS.PAGE), dp(6)); row.minimumHeight = dp(80)
            row.addView(circleImg(a.cover, 64, a.name))
            val t = LinearLayout(this); t.orientation = LinearLayout.VERTICAL; t.setPadding(dp(14), 0, 0, 0)
            t.addView(tv(a.name, 17f, Color.WHITE, true))
            t.addView(tv("Artist • ${a.songs} songs", DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
            row.addView(t, LinearLayout.LayoutParams(0, -2, 1f))
            row.foreground = ripple(); row.contentDescription = "Artist: ${a.name}"
            row.safeClick { hideKeyboard(); root.removeView(overlay); showArtist(a) }; results.addView(row)
        }
        if (songs.isNotEmpty()) { section(results, "Songs"); songs.take(12).forEach { results.addView(songRow(it, songs)) } }
        if (albums.isNotEmpty()) { section(results, "Albums"); shelf(results, albums.take(12).map { albumCard(it) }) }
        if (artists.isNotEmpty()) { section(results, "Artists"); shelf(results, artists.take(6).map { artistCard(it) }) }
        if (weds.isNotEmpty()) { section(results, "Weddings"); shelf(results, weds.take(4).map { weddingCard(it) }) }
    }
        fun runSearch() {
            val q = input.text.toString().trim(); results.removeAllViews()
            clear.visibility = if (q.isEmpty()) View.GONE else View.VISIBLE
            if (q.isBlank()) {
                results.addView(emptyState(Icon.SEARCH, "Search all your music",
                    "Songs, albums, artists and weddings."))
                return
            }
            val gen = ++searchGen
            results.addView(emptyState(Icon.SEARCH, "Searching…", ""))
            exec.execute {
              // A superseded keystroke search must stop at once:
              // several full-catalog fuzzy scans running together
              // starved the main thread and every later tap.
              var scanned = 0
              // Ranked by searchScore, best first, before any take()
              // in the renderer. The sort is stable, so equal scores
              // keep catalog order (artists: most songs first,
              // albums/weddings: newest first, as Catalog returns).
              val sq = prepareSearch(q)
              val scoredSongs = if (sq == null) emptyList() else
                kidsFilter(Catalog.playable()).mapNotNull { s ->
                  if (++scanned % 256 == 0 && gen != searchGen) return@execute
                  val sc = searchScore(sq, s.title,
                    (listOf(s.artist) + s.artists).distinct().joinToString(" "),
                    (listOfNotNull(s.album, s.cls) + s.tags).joinToString(" "))
                  if (sc > 0) s to sc else null
                }.sortedByDescending { it.second }
              val scoredAlbums = if (sq == null) emptyList() else
                Catalog.albums().mapNotNull { a ->
                  val sc = searchScore(sq, a.name, a.artist)
                  if (sc > 0) a to sc else null
                }.sortedByDescending { it.second }
              val scoredArtists = if (sq == null) emptyList() else
                Catalog.artists().mapNotNull { a ->
                  val sc = searchScore(sq, a.name)
                  if (sc > 0) a to sc else null
                }.sortedByDescending { it.second }
              val scoredWeds = if (sq == null) emptyList() else
                Catalog.weddings().mapNotNull { w ->
                  val sc = searchScore(sq, w.name, w.artist)
                  if (sc > 0) w to sc else null
                }.sortedByDescending { it.second }
              val songs = scoredSongs.map { it.first }
              val albums = scoredAlbums.map { it.first }
              val artists = scoredArtists.map { it.first }
              val weds = scoredWeds.map { it.first }
              val topSongScore = scoredSongs.firstOrNull()?.second ?: 0
              val topArtistScore = scoredArtists.firstOrNull()?.second ?: 0
              ui.post { if (gen == searchGen && input.text.toString().trim() == q) {
                results.removeAllViews(); renderSearchResults(results, overlay, q, songs, albums, artists, weds, topSongScore, topArtistScore) } }
            }
            return
        }
        runSearch()
        input.setOnEditorActionListener { _, _, _ -> runSearch(); true }
        input.addTextChangedListener(object : android.text.TextWatcher {
            override fun afterTextChanged(t: android.text.Editable?) {
                searchDebounce?.let { ui.removeCallbacks(it) }
                searchDebounce = Runnable { runSearch() }
                ui.postDelayed(searchDebounce!!, 300)
            }
            override fun beforeTextChanged(t: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(t: CharSequence?, a: Int, b: Int, c: Int) {}
        })
        overlay.addView(l, FrameLayout.LayoutParams(-1, -1)); root.addView(overlay, FrameLayout.LayoutParams(-1, -1))
        overlay.alpha = 0f; overlay.animate().alpha(1f).setDuration(150).start()
        input.requestFocus()
        val imm = getSystemService(android.view.inputmethod.InputMethodManager::class.java)
        ui.postDelayed({ imm?.showSoftInput(input, 0) }, 200)
    }
    private fun settingsCard(l: LinearLayout, build: (LinearLayout) -> Unit) {
        val card = LinearLayout(this); card.orientation = LinearLayout.VERTICAL
        card.background = bg(CARD, 14)
        card.layoutParams = LinearLayout.LayoutParams(-1, -2).apply {
            setMargins(dp(contentSide(640)), dp(4), dp(contentSide(640)), dp(8)) }
        build(card); l.addView(card)
    }
    private fun settingsRow(card: LinearLayout, icon: Icon, title: String, sub: String? = null,
                            danger: Boolean = false, click: (() -> Unit)? = null) {
        val r = LinearLayout(this); r.orientation = LinearLayout.HORIZONTAL; r.gravity = Gravity.CENTER_VERTICAL
        r.setPadding(dp(16), dp(13), dp(12), dp(13)); r.minimumHeight = dp(60)
        r.addView(IconView(this, icon, if (danger) DS.ERROR else Color.WHITE, 23).apply {
            layoutParams = LinearLayout.LayoutParams(dp(38), dp(38)) })
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(8), 0, 0, 0)
        texts.addView(tv(title, DS.T_TITLE, if (danger) DS.ERROR else Color.WHITE).apply {
            contentDescription = title
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES })
        if (sub != null) texts.addView(tv(sub, DS.T_SUB, MUT, false, 2).apply { setPadding(0, dp(3), 0, 0) })
        r.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        r.contentDescription = title
        r.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        if (click != null) {
            r.addView(IconView(this, Icon.CHEVRON_RIGHT, MUT, 20))
            r.foreground = ripple(); r.safeClick { click() }
        }
        card.addView(r)
    }
    private fun cardDivider(card: LinearLayout) =
        card.addView(divider().apply { (layoutParams as LinearLayout.LayoutParams).setMargins(dp(62), 0, 0, 0) })
    private fun showSettings(push: Boolean = true) { Log.i("YidMusic", "settings open"); if (push) pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Settings")
        section(l, "Account")
        settingsCard(l) { card ->
            settingsRow(card, Icon.PERSON, user?.name ?: "",
                (user?.email ?: "") + if (user?.email == ADMIN_EMAIL) " • Admin" else "")
            if (user?.email == ADMIN_EMAIL) {
                cardDivider(card)
                settingsRow(card, Icon.SHIELD, "Admin", "Online now, sign-ups, all stats") { showAdmin() }
            }
            cardDivider(card)
            settingsRow(card, Icon.LOGOUT, "Sign out", danger = true) {
                AlertDialog.Builder(this).setTitle("Sign out?").setPositiveButton("Sign out") { _, _ ->
                    clearPlaybackState(); refreshMini()
                    presenceTimer?.let { ui.removeCallbacks(it) }
                    exec.execute { api.signOut() }; authGen++; user = null
                    prefs.edit().remove("userName").remove("userEmail").apply()
                    showSignIn()
                }.setNegativeButton("Cancel", null).show()
            }
        }
        section(l, "Playback")
        settingsCard(l) { card ->
            settingsRow(card, Icon.PLAY, "Background play", "Music keeps playing with the screen off")
            cardDivider(card)
            settingsRow(card, Icon.MUSIC, "Audio quality", "High")
        }
        section(l, "Downloads & storage")
        val dlCount = Catalog.songs.count { downloaded.contains(it.id) && Downloads.has(this, it.id) }
        settingsCard(l) { card ->
            settingsRow(card, Icon.DOWNLOAD, "Downloads", "$dlCount on this phone • ${fmtBytes(Downloads.size(this))}") { showDownloads() }
            cardDivider(card)
            settingsRow(card, Icon.CLOSE, "Remove all downloads", danger = true) {
                AlertDialog.Builder(this).setTitle("Remove all downloads?")
                    .setPositiveButton("Remove") { _, _ -> Downloads.clear(this); downloaded.clear(); sync(); showSettings(false) }
                    .setNegativeButton("Cancel", null).show()
            }
        }
        additionsSettings(l)
        if (FEEDBACK_UI) {
            section(l, "Help")
            settingsCard(l) { card ->
                settingsRow(card, Icon.CHAT, "Send feedback", "Tell us what is missing") { showFeedback() }
            }
        }
        section(l, "About")
        settingsCard(l) { card ->
            settingsRow(card, Icon.REFRESH, "Check for updates", "Version ${BuildConfig.VERSION_NAME}") { checkUpdates(true) }
            cardDivider(card)
            settingsRow(card, Icon.INFO, "About YidMusic",
                "${Catalog.songSingles().size} songs • ${Catalog.albums().size} albums • ${Catalog.weddings().size} weddings • ${Catalog.artists().size} artists")
        }
    } }
    private fun showFeedback() { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Send feedback", "Tell us what is missing or not working")
        l.addView(tv("${user?.name ?: ""} • ${user?.email ?: ""}", DS.T_SUB, MUT)
            .apply { setPadding(dp(DS.PAGE), dp(8), dp(DS.PAGE), 0) })
        val input = EditText(this); input.hint = "Write your feedback…"; input.contentDescription = "Write your feedback"; input.setHintTextColor(DS.FAINT)
        input.setTextColor(Color.WHITE); input.textSize = 15f
        input.background = GradientDrawable().apply {
            setColor(CARD); cornerRadius = dp(14).toFloat(); setStroke(dp(1), DS.DIVIDER) }
        input.minLines = 7; input.gravity = Gravity.TOP
        input.setPadding(dp(16), dp(14), dp(16), dp(14))
        input.layoutParams = LinearLayout.LayoutParams(-1, -2).apply { setMargins(dp(DS.PAGE), dp(16), dp(DS.PAGE), 0) }
        l.addView(input)
        val send = bigButton("Send feedback", Color.WHITE, Color.BLACK) {}
        send.safeClick {
            val text = input.text.toString().trim()
            if (text.length < 2) { toast("Write a little more first."); return@safeClick }
            send.isEnabled = false; send.text = "Sending…"
            exec.execute {
                val crash = try { File(filesDir, "last_crash.txt").takeIf { it.exists() }?.readText() } catch (e: Exception) { null }
                val (ok, err) = try { api.submitFeedback(if (crash.isNullOrBlank()) text else text + "\n\nLast crash:\n" + crash) } catch (e: Exception) { false to null }
                ui.post {
                    if (ok) page { l2 ->
                        backHeader(l2, "Thank you!")
                        l2.addView(emptyState(Icon.CHECK, "Feedback sent", "Thank you — we read every message."))
                        val done = bigButton("Done", Color.WHITE, Color.BLACK) { goBack() }
                        done.layoutParams = LinearLayout.LayoutParams(-1, dp(50)).apply {
                            setMargins(dp(DS.PAGE), dp(8), dp(DS.PAGE), 0) }
                        l2.addView(done)
                    } else { send.isEnabled = true; send.text = "Send feedback"
                        toast(err ?: "Could not send feedback. Try again.") }
                }
            }
        }
        (send.layoutParams as LinearLayout.LayoutParams).setMargins(dp(DS.PAGE), dp(18), dp(DS.PAGE), 0)
        l.addView(send)
    } }
    private var feedbackFilter = "New"
    private fun showAdminFeedback(push: Boolean = true) {
        if (push) pushBack(); closeOverlays()
        val gen = pageGen; showLoading("Loading feedback…")
        exec.execute {
            try {
                val d = api.adminFeedback(); val items = d.optJSONArray("items") ?: JSONArray()
                val counts = d.optJSONObject("counts")
                ui.post { if (gen == pageGen) page { l ->
                    backHeader(l, "Feedback", "${counts?.optInt("new") ?: 0} new • ${counts?.optInt("total") ?: 0} in all")
                    chipsRow(l, listOf("New", "All", "Done"), feedbackFilter) { feedbackFilter = it; showAdminFeedback(false) }
                    var shown = 0
                    for (i in 0 until items.length()) {
                        val o = items.getJSONObject(i); val done = o.optString("status") == "done"
                        if (feedbackFilter == "New" && done) continue
                        if (feedbackFilter == "Done" && !done) continue
                        shown++
                        val card = LinearLayout(this); card.orientation = LinearLayout.VERTICAL
                        card.background = bg(CARD, 14); card.setPadding(dp(16), dp(13), dp(16), dp(13))
                        card.layoutParams = LinearLayout.LayoutParams(-1, -2).apply {
                            setMargins(dp(DS.PAGE), dp(5), dp(DS.PAGE), dp(5)) }
                        val whenTxt = java.text.SimpleDateFormat("MMM d, h:mm a", java.util.Locale.US).format(java.util.Date(o.optLong("at")))
                        card.addView(tv((if (done) "" else "New • ") + "${o.optString("name")} • $whenTxt",
                            DS.T_SUB, if (done) MUT else Color.WHITE, !done))
                        card.addView(tv(o.optString("text").take(140), DS.T_TITLE, Color.WHITE, false, 2)
                            .apply { setPadding(0, dp(5), 0, 0) })
                        card.addView(tv("${o.optString("email")} • ${o.optString("source")} ${o.optString("version")}",
                            DS.T_CAPTION, MUT).apply { setPadding(0, dp(5), 0, 0) })
                        card.safeClick { showFeedbackItem(o) }; l.addView(card)
                    }
                    if (shown == 0) l.addView(emptyState(Icon.CHAT, "No feedback yet", "New feedback will appear here."))
                } }
            } catch (e: Exception) { ui.post { showError("Feedback", "Could not load feedback.", { showAdmin(false) }) } }
        }
    }
    private fun showFeedbackItem(o: JSONObject) { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Feedback")
        val whenTxt = java.text.SimpleDateFormat("MMM d, yyyy h:mm a", java.util.Locale.US).format(java.util.Date(o.optLong("at")))
        val card = LinearLayout(this); card.orientation = LinearLayout.VERTICAL
        card.background = bg(CARD, 14); card.setPadding(dp(18), dp(16), dp(18), dp(16))
        card.layoutParams = LinearLayout.LayoutParams(-1, -2).apply { setMargins(dp(DS.PAGE), dp(10), dp(DS.PAGE), 0) }
        card.addView(tv("${o.optString("name")} • ${o.optString("email")}", DS.T_TITLE, Color.WHITE, true))
        card.addView(tv("$whenTxt • ${o.optString("source")} • ${o.optString("device")} ${o.optString("version")}",
            DS.T_SUB, MUT).apply { setPadding(0, dp(4), 0, 0) })
        card.addView(tv(o.optString("text"), 16f, Color.WHITE, false, 60).apply { setPadding(0, dp(16), 0, 0) })
        l.addView(card)
        val done = o.optString("status") == "done"
        l.addView(bigButton(if (done) "Reopen" else "Mark done", Color.WHITE, Color.BLACK) {
            exec.execute { api.adminFeedbackAction(o.optString("id"), if (done) "reopen" else "done")
                ui.post { showAdminFeedback(false) } }
        }.apply { (layoutParams as LinearLayout.LayoutParams).setMargins(dp(DS.PAGE), dp(20), dp(DS.PAGE), 0) })
        l.addView(bigButton("Delete", CHIP, DS.ERROR) {
            AlertDialog.Builder(this).setTitle("Delete this feedback?")
                .setPositiveButton("Delete") { _, _ -> exec.execute {
                    api.adminFeedbackAction(o.optString("id"), "delete"); ui.post { showAdminFeedback(false) } } }
                .setNegativeButton("Cancel", null).show()
        }.apply { (layoutParams as LinearLayout.LayoutParams).setMargins(dp(DS.PAGE), dp(10), dp(DS.PAGE), 0) })
    } }
    private fun showAdmin(push: Boolean = true) {
        if (push) pushBack(); closeOverlays()
        val gen = pageGen; showLoading("Loading admin…")
        exec.execute {
            try {
                val d = api.adminStats(); val u = d.optJSONObject("users"); val online = d.optJSONArray("online")
                ui.post { if (gen == pageGen) page { l ->
                    backHeader(l, "Admin", "Only you can see this")
                    fun statRow(cards: List<Pair<String, String>>) {
                        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
                        row.setPadding(dp(DS.PAGE), dp(6), dp(DS.PAGE), dp(6))
                        for ((value, label) in cards) {
                            val card = LinearLayout(this); card.orientation = LinearLayout.VERTICAL
                            card.background = bg(CARD, 14); card.setPadding(dp(16), dp(14), dp(16), dp(14))
                            card.layoutParams = LinearLayout.LayoutParams(0, -2, 1f).apply { rightMargin = dp(10) }
                            card.addView(tv(value, 24f, Color.WHITE, true))
                            card.addView(tv(label, DS.T_SUB, MUT).apply { setPadding(0, dp(4), 0, 0) })
                            row.addView(card)
                        }
                        l.addView(row)
                    }
                    section(l, "People")
                    statRow(listOf("${u?.optInt("onlineNow") ?: 0}" to "Online now",
                        "${u?.optInt("total") ?: 0}" to "Signed up"))
                    statRow(listOf("${u?.optInt("today") ?: 0}" to "New today",
                        "${u?.optInt("week") ?: 0}" to "New this week"))
                    if (online != null && online.length() > 0) {
                        section(l, "Online now")
                        settingsCard(l) { card ->
                            for (i in 0 until online.length()) {
                                val o = online.getJSONObject(i)
                                if (i > 0) cardDivider(card)
                                settingsRow(card, Icon.PERSON, o.optString("name"), o.optString("email"))
                            }
                        }
                    }
                    section(l, "Music")
                    statRow(listOf("${Catalog.songSingles().size}" to "Songs", "${Catalog.albums().size}" to "Albums"))
                    statRow(listOf("${Catalog.weddings().size}" to "Weddings", "${Catalog.artists().size}" to "Artists"))
                    section(l, "Health")
                    settingsCard(l) { card ->
                        settingsRow(card, Icon.MUSIC, "Catalog",
                            "${Catalog.songs.size} items • ${Catalog.songSingles().size} songs • ${Catalog.albums().size} albums • ${Catalog.weddings().size} weddings")
                        cardDivider(card)
                        settingsRow(card, Icon.PLAY, "Playback",
                            "Last song started in ${prefs.getLong("lastStartMs", 0)} ms" +
                            if (prefBool("serviceBroken", false)) " • Android Auto service off (fallback player)" else "")
                        cardDivider(card)
                        settingsRow(card, Icon.DOWNLOAD, "Downloads on this phone",
                            "${downloaded.size} songs • ${fmtBytes(Downloads.size(this))}")
                        cardDivider(card)
                        settingsRow(card, Icon.REFRESH, "App version", BuildConfig.VERSION_NAME) { checkUpdates(true) }
                        cardDivider(card)
                        settingsRow(card, Icon.BELL, "Notifications", "${unreadNotifs()} unread") { showNotifications() }
                    }
                    if (FEEDBACK_UI) {
                        section(l, "Feedback")
                        settingsCard(l) { card ->
                            settingsRow(card, Icon.CHAT, "Feedback inbox", "Read what people sent") { showAdminFeedback() }
                        }
                    }
                } }
            } catch (e: Exception) { ui.post { showError("Admin", e.message ?: "Could not load", { showSettings(false) }) } }
        }
    }
    private var pendingSong: Song? = null
    private fun currentSong(): Song? = pendingSong ?: controller?.currentMediaItem?.mediaId?.let { Catalog.byId[it] }
        ?: queue.getOrNull(queueIndex)
    // One stop path: pendingSong must die with the queue, or
    // currentSong() resurrects the mini after dismiss/sign-out.
    private fun clearPlaybackState() {
        pendingSong = null; queue = emptyList(); queueIndex = -1
        stallId = null; lastMiniKey = null; userPaused = false
        try { controller?.stop(); controller?.clearMediaItems() } catch (e: Throwable) {}
    }
    private fun mediaItem(s: Song): MediaItem {
        val uri = if (downloaded.contains(s.id) && Downloads.has(this, s.id)) Uri.fromFile(Downloads.file(this, s.id)) else Uri.parse(s.streamUrl)
        val meta = MediaMetadata.Builder().setTitle(s.title).setArtist(s.artist).setAlbumTitle(s.album)
        if (s.coverUrl.isNotBlank()) meta.setArtworkUri(Uri.parse(s.coverUrl))
        return MediaItem.Builder().setMediaId(s.id).setUri(uri).setMediaMetadata(meta.build()).build()
    }
    // Only a window of the queue is handed to the player (building media
    // items for thousands of songs made the first song start slowly);
    // the window grows as playback nears its end.
    private var windowStart = 0; private var windowEnd = 0
    private fun playSong(list: List<Song>, s: Song) {
        val i = list.indexOfFirst { it.id == s.id }
        if (i >= 0) playQueue(list, i, explicitTap = true) else playQueue(listOf(s) + list, 0, explicitTap = true)
    }
    // A song tap must always end with a visible player or mini: a
    // failure starting playback must not stop the player opening, and
    // a failure opening the player must leave the mini showing.
    private fun playAndOpen(list: List<Song>, s: Song) {
        Log.i("YidMusic", "song tap ${s.id} tab=$tab")
        // Player first, playback second: the tap must show the
        // player in the same frame even if starting the stream is
        // slow, instead of queueing the overlay behind playQueue.
        val i = list.indexOfFirst { it.id == s.id }
        val useList = if (i >= 0) list else listOf(s) + list
        val useIndex = if (i >= 0) i else 0
        queue = useList; queueIndex = useIndex; pendingSong = s
        videoMode = s.isVideo; userPaused = false
        // Playback first, player second, still in the same click:
        // building the full overlay (artwork, actions, up-next) on
        // the main thread before prepare() delayed the stream start
        // itself (QA instant start 34.2s against a 15s budget).
        try { playQueue(useList, useIndex, showMini = false, explicitTap = true) } catch (e: Throwable) {
            Log.e("YidMusic", "play start failed", e) }
        try { openPlayer() } catch (e: Throwable) {
            Log.e("YidMusic", "player open failed", e); refreshMini() }
        Log.i("YidMusic", "player open ${s.id} overlay=${playerOverlay != null}")
    }
    private var playRetries = 0
    private var playGen = 0
    private var queueExtended = true
    private fun playQueue(list: List<Song>, start: Int, keepSkips: Boolean = false,
                          showMini: Boolean = true, explicitTap: Boolean = false) {
        if (list.isEmpty() || start !in list.indices) return
        // A queue played from its head (mix/playlist/radio) must
        // never open on a preview/sample clip when a full song
        // follows: it stalls/ends before verification and reads
        // as a dead Daily Mix head ("Kol Dodi - Preview", QA41/43).
        // An explicitly tapped preview (start > 0, Samples) plays.
        if (!explicitTap && start == 0 && list[0].isPreviewLike) {
            val full = (1..minOf(5, list.lastIndex))
                .firstOrNull { !list[it].isPreviewLike }
            if (full != null) { playQueue(list, full, keepSkips, showMini); return }
        }
        try {
            closeOverlays()
            queue = list; queueIndex = start; pendingSong = list[start]; videoMode = list[start].isVideo; retriedId = null; if (!keepSkips) consecutiveSkips = 0
            playTapAt = System.currentTimeMillis(); clipEndSec = -1; userPaused = false
            val c = controller ?: run { initPlayer()
                // The tapped song is already pendingSong: show it in the
                // mini player NOW, while the controller is still
                // starting, instead of leaving the tap with no visible
                // player at all until a retry succeeds.
                refreshMini()
                if (playRetries++ < 16) ui.postDelayed({ playQueue(list, start) }, 500)
                else { playRetries = 0; refreshMini(); toast("Player could not start. Close and reopen the app.") }; return }
            playRetries = 0
            // Instant start: hand the player the tapped song plus the
            // next two. The player only loads ahead once the current
            // song is buffered, so the extra items do not compete for
            // the first bytes -- but Next and a short song ending
            // before the window extends now always have somewhere to
            // go. The full window is added on READY/playing
            // (extendQueueAfterStart). Warming the next songs waits
            // until this one is playing: warming three more streams
            // server-side while this start is cold only queues this
            // start behind them.
            val gen = ++playGen
            stallGen = gen; stallId = list[start].id
            stallStartedAt = System.currentTimeMillis()
            stallReopened = false; stallChecks = 0
            stallLastPos = -1L; stallPosChangedAt = stallStartedAt
            windowStart = start
            windowEnd = minOf(list.size, start + 3); queueExtended = false
            c.setMediaItems(list.subList(start, windowEnd).map { mediaItem(it) }, 0, 0)
            c.shuffleModeEnabled = shuffleOn; c.repeatMode = repeatMode
            c.volume = 1f; c.prepare(); c.play(); if (showMini) refreshMini()
            scheduleStartWatchdog(gen, list[start].id)
        } catch (e: Throwable) {
            toast("This song could not play. Try again.")
        }
    }
    // Add the surrounding queue window once the tapped song is playing.
    private fun extendQueueAfterStart() {
        if (queueExtended) return
        val c = controller ?: return
        if (queue.isEmpty() || queueIndex !in queue.indices) return
        // Only for the song actually loaded: a READY/playing callback
        // for the previous song must not extend the wrong window.
        val curId = c.currentMediaItem?.mediaId
        if (curId != null && curId != queue[queueIndex].id &&
            pendingSong?.id != curId) return
        queueExtended = true
        try {
            val afterTo = minOf(queue.size, queueIndex + if (prefBool("gapless", true)) 12 else 4)
            if (afterTo > windowEnd) {
                c.addMediaItems(queue.subList(windowEnd, afterTo).map { mediaItem(it) })
                windowEnd = afterTo
            }
            val beforeFrom = maxOf(0, queueIndex - 3)
            if (beforeFrom < windowStart) {
                c.addMediaItems(0, queue.subList(beforeFrom, windowStart).map { mediaItem(it) })
                windowStart = beforeFrom
            }
            // Warm the next songs once this start is safely playing,
            // not in the same breath as the extension.
            val warmFrom = queueIndex + 1
            ui.postDelayed({
                if (warmFrom in queue.indices)
                    warmSongs(queue.subList(warmFrom, minOf(queue.size, warmFrom + 3)))
            }, 2500)
        } catch (e: Throwable) {}
    }
    private fun seekNextSong() { extendQueueAfterStart(); controller?.seekToNextMediaItem() }
    private fun seekPrevSong() { extendQueueAfterStart(); controller?.seekToPreviousMediaItem() }
    // A tapped song must never sit buffering in silence: reopen the
    // stream once at 2s if no bytes arrived (the server prefix cache
    // is warm by then, and a dead socket is replaced), and at 5s
    // move on instead of hanging. Reopening repeatedly (the old
    // 5s/10s/15s ladder) restarted the player's own load retries
    // each time, so one unplayable song could burn ~50s before
    // anything was heard (QA run12). A hard error (409 not-copied)
    // never waits for this: onPlayerError skips it at once.
    // Skipping at 5s leaves room inside a 15s tap-to-playing budget
    // for the next (warmed) song to start.
    private fun scheduleStartWatchdog(gen: Int, id: String) {
        // Repeating check, not two one-shot messages (QA run21:
        // Achshav sat buffering, buffered 0s, position 0, pwr true
        // for the whole 20s verify with skips 0 -- the one-shot 6s
        // skip never landed, so a stalled fresh song ate the whole
        // instant-start budget). Run23 still showed skips 0 with the
        // repeating Handler alone, so the same shared check is also
        // driven by tickPlayerLoop() (player open) and the mini
        // ticker (player closed): whichever ticker is alive skips a
        // song that has not started within 5s.
        val tick = object : Runnable {
            override fun run() {
                if (checkStartStall(gen, id)) ui.postDelayed(this, 500)
            }
        }
        ui.postDelayed(tick, 500)
    }
    // Returns true while this start still needs watching. All callers
    // run on the main thread; attempting a skip clears stallId first
    // (playQueue for the next song arms its own window), so redundant
    // tickers can never double-skip or toast in a loop at queue end.
    private fun checkStartStall(expectedGen: Int? = null,
                                expectedId: String? = null): Boolean {
        val id = stallId ?: return false
        if (expectedGen != null && expectedGen != stallGen) return false
        if (expectedId != null && expectedId != id) return false
        if (stallGen != playGen) return false
        val elapsed = System.currentTimeMillis() - stallStartedAt
        try {
            val c = controller ?: return elapsed < 8000
            stallChecks++
            val currentId = c.currentMediaItem?.mediaId
            val isCurrent = currentId == id
            val isPending = pendingSong?.id == id ||
                queue.getOrNull(queueIndex)?.id == id
            if (!isCurrent && !isPending) {
                stallId = null
                return false
            }
            val pos = if (isCurrent) c.currentPosition else 0L
            if (pos > stallLastPos) {
                stallLastPos = pos
                stallPosChangedAt = System.currentTimeMillis()
            }
            // Started means the position is really moving past 2s.
            // isPlaying alone is not proof (run 52967103868: state
            // playing, buffered 72s, position 0:00 for 20s, and the
            // old isPlaying disarm left nothing to recover it).
            if (isCurrent && pos > 2000) {
                stallId = null
                consecutiveSkips = 0
                extendQueueAfterStart()
                return false
            }
            val frozenFor = System.currentTimeMillis() -
                maxOf(stallPosChangedAt, stallStartedAt)
            // Absolute start deadline: whatever state the player
            // claims (buffering, ready, playing, paused-by-focus),
            // a start that has not passed 2s in 6s is dead. Move
            // on instead of eating the whole verify (QA43 instant
            // 25.8s, buffering 0->0, skips 0). Deliberate user
            // pause is the only exemption.
            val startDeadline = if (queue.getOrNull(queueIndex)?.isVideo == true) 12000L else 6000L
            if (elapsed >= startDeadline && pos <= 2000 && !userPaused) {
                stallId = null
                skipUnplayable("This song is taking too long. Skipping\u2026")
                return false
            }
            if (!c.playWhenReady) {
                if (userPaused) {
                    // Deliberate pause: never skip under the listener.
                    // Resuming re-arms a fresh window (listener above).
                    stallId = null
                    return false
                }
                if (elapsed < 8000) {
                    // Paused before it ever started and the listener
                    // did not ask for that: resume the start instead
                    // of sitting ready/paused (run21 Samples).
                    c.volume = 1f; c.play()
                    return true
                }
                stallId = null
                skipUnplayable("This song is taking too long. Skipping\u2026")
                return false
            }
            when {
                isCurrent && c.playbackState == Player.STATE_ENDED &&
                    elapsed >= 1000 -> {
                    stallId = null
                    skipUnplayable("This song is taking too long. Skipping\u2026")
                    return false
                }
                // Ready/"playing" but the position is frozen near
                // zero: reopen the stream once (the prefix cache is
                // warm by now), then give that reopen a fair window
                // before skipping -- still inside a 15s tap-to-
                // playing budget for the next, warmed song.
                isCurrent && c.isPlaying && pos <= 500 &&
                    !stallReopened && elapsed >= 3000 &&
                    frozenFor >= 2500 -> {
                    reopenStalledStart(c)
                    return true
                }
                isCurrent && c.isPlaying && pos <= 500 &&
                    elapsed >= 6000 && frozenFor >= 2000 -> {
                    stallId = null
                    skipUnplayable("This song is taking too long. Skipping\u2026")
                    return false
                }
                // Buffering with no start by 5s: move on (existing
                // instant-start policy). A position already past
                // 500ms and still increasing is a late start, not a
                // stall -- the frozen checks below guard it instead
                // of this blunt deadline killing it at 5s.
                elapsed >= (if (queue.getOrNull(queueIndex)?.isVideo == true) 10000L else 4000L) && pos <= 500 && !c.isPlaying -> {
                    stallId = null
                    skipUnplayable("This song is taking too long. Skipping\u2026")
                    return false
                }
                elapsed >= 8000 && frozenFor >= 4000 -> {
                    stallId = null
                    skipUnplayable("This song is taking too long. Skipping\u2026")
                    return false
                }
                // Reopen only a truly byte-less start, and not at 2s:
                // reopening a slow-but-progressing load discards it
                // and doubles the wait.
                elapsed >= 2500 && !stallReopened && isCurrent &&
                    c.playbackState == Player.STATE_BUFFERING &&
                    c.bufferedPosition == 0L -> {
                    reopenStalledStart(c)
                    return true
                }
                elapsed < 15000 -> return true
                else -> {
                    stallId = null
                    return false
                }
            }
        } catch (e: Throwable) {
            return elapsed < 15000
        }
    }
    // Reopen a stalled start in place: same song, fresh stream,
    // position clock reset so the reopen gets its own frozen window
    // before the watchdog skips.
    private fun reopenStalledStart(c: Player) {
        stallReopened = true
        stallLastPos = -1L
        stallPosChangedAt = System.currentTimeMillis()
        // Warm the next songs now: if this start still fails and the
        // watchdog skips at 5-8s, the skip target must not be cold
        // (visible-song warming is paused while a start stalls).
        if (queueIndex + 1 in queue.indices)
            warmSongs(queue.subList(queueIndex + 1,
                minOf(queue.size, queueIndex + 3)))
        val item = c.currentMediaItem ?: return
        // Truly reopen the stream, preserving the queue window:
        // seekTo(currentPosition)+prepare on a multi-item player
        // can keep the same dead load instead of opening a fresh
        // one (the window is 3 items since the instant-start fix,
        // so the old single-item reopen path never ran).
        if (queueIndex in queue.indices &&
            queue[queueIndex].id == item.mediaId &&
            windowStart <= queueIndex && queueIndex < windowEnd) {
            queueExtended = false
            c.setMediaItems(
                queue.subList(windowStart, windowEnd)
                    .map { mediaItem(it) },
                queueIndex - windowStart, 0)
        } else {
            windowStart = queueIndex; windowEnd = queueIndex + 1
            queueExtended = false
            c.setMediaItem(item, 0)
        }
        c.prepare(); c.play()
    }
    // Warm first-megabyte server cache for songs on screen / next in queue.
    private val warmedIds = HashSet<String>()
    private val pendingWarm = LinkedHashSet<String>()
    private var warmFlushScheduled = false
    private fun warmSongs(songs: List<Song>) {
        if (prefBool("dataSaver", false)) return
        val ids = songs.map { it.id }.filter { warmedIds.add(it) }
        if (ids.isEmpty()) return
        exec.execute { try { api.warmSongs(ids) } catch (e: Throwable) {} }
    }
    private fun noteVisibleForWarm(s: Song) {
        // Videos too: a Samples card tap must start like a song tap.
        // Overflow is queued, never dropped: Home renders ~30 rows/
        // cards, and the old 12-cap silently left every song past
        // the first batch cold until some later re-render.
        api.preconnectStream()
        if (warmedIds.size > 240) warmedIds.clear()
        if (warmedIds.contains(s.id) || pendingWarm.contains(s.id) ||
            pendingWarm.size >= 16) return
        pendingWarm.add(s.id)
        scheduleWarmFlush()
    }
    private fun scheduleWarmFlush() {
        if (warmFlushScheduled || pendingWarm.isEmpty()) return
        warmFlushScheduled = true
        ui.postDelayed({
            warmFlushScheduled = false
            // Never warm while a tapped song is still starting: the
            // server work queues ahead of the stream being waited on.
            if (stallId != null) { scheduleWarmFlush() }
            else {
            val ids = pendingWarm.take(4)
            pendingWarm.removeAll(ids.toSet())
            warmedIds.addAll(ids)
            if (ids.isNotEmpty() && !prefBool("dataSaver", false))
                exec.execute { try { api.warmSongs(ids) } catch (e: Throwable) {} }
            scheduleWarmFlush() // next batch, if any queued
            }
        }, 600)
    }
    private fun extendWindow() {
        val c = controller ?: return
        if (queue.isEmpty() || !queueExtended) return
        // Endless radio: refill the queue before it runs out.
        if (radioSeed != null && queueIndex >= queue.size - 10) {
            val more = radioQueue(radioSeed!!).filter { s -> queue.none { it.id == s.id } }
            if (more.isNotEmpty()) queue = queue + more
        }
        val idx = c.currentMediaItemIndex
        if (windowEnd < queue.size && idx >= (windowEnd - windowStart) - 8) {
            val addTo = minOf(queue.size, windowEnd + 20)
            c.addMediaItems(queue.subList(windowEnd, addTo).map { mediaItem(it) })
            windowEnd = addTo
        }
        if (windowStart > 0 && idx <= 3) {
            val addFrom = maxOf(0, windowStart - 10)
            c.addMediaItems(0, queue.subList(addFrom, windowStart).map { mediaItem(it) })
            windowStart = addFrom
        }
    }
    private fun downloadSong(s: Song) {
        if (downloaded.contains(s.id) && Downloads.has(this, s.id)) { toast("Already downloaded"); return }
        toast("Downloading…")
        exec.execute {
            try {
                val tmp = File(Downloads.dir(this), "tmp-" + System.currentTimeMillis())
                api.client.newCall(Request.Builder().url(s.streamUrl).build()).execute().use { r ->
                    if (!r.isSuccessful) throw Exception("HTTP ${r.code}")
                    tmp.outputStream().use { out -> r.body!!.byteStream().copyTo(out) }
                }
                if (tmp.length() == 0L) throw Exception("empty")
                tmp.renameTo(Downloads.file(this, s.id)); downloaded.add(s.id); sync()
                toast("Downloaded — plays without internet")
                ui.post { refreshPlayer() }
            } catch (e: Exception) { toast("Download failed. Try again.") }
        }
    }
    private fun refreshMini() {
        if (!::mini.isInitialized) return
        mini.animate().cancel()
        // An overlay that never got attached (its build failed) is not
        // a player: clear it so it cannot hide the mini player.
        if (playerOverlay != null && playerOverlay?.parent == null) playerOverlay = null
        val s = currentSong()
        if (s == null || playerOverlay != null) {
            mini.visibility = View.GONE; lastMiniKey = null; return }
        // Listener callbacks call this several times per start/skip;
        // rebuilding the mini (and reloading its cover) each time
        // floods the main thread. Same song + same play state = no-op.
        val key = s.id + "|" + playerWantsPlay()
        if (key == lastMiniKey && mini.visibility == View.VISIBLE &&
            mini.childCount > 0) {
            mini.translationY = 0f; mini.alpha = 1f; return }
        lastMiniKey = key
        mini.visibility = View.VISIBLE; mini.removeAllViews(); mini.translationY = 0f; mini.alpha = 1f
        mini.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        mini.contentDescription = "Now playing: ${cleanTitle(s.title)} by ${s.artist}" +
            if (playerWantsPlay()) " (playing)" else " (paused)"
        val progTrack = FrameLayout(this); progTrack.setBackgroundColor(DS.DIVIDER)
        progTrack.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        progTrack.layoutParams = LinearLayout.LayoutParams(-1, dp(2))
        val prog = View(this); prog.setBackgroundColor(RED)
        prog.layoutParams = FrameLayout.LayoutParams(-1, -1); prog.pivotX = 0f; prog.scaleX = 0f
        progTrack.addView(prog); miniProgress = prog
        mini.addView(progTrack)
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.layoutDirection = View.LAYOUT_DIRECTION_LTR
        row.setPadding(dp(10), dp(7), dp(4), dp(7)); row.minimumHeight = dp(DS.MINI_H)
        row.contentDescription = "Now playing: ${cleanTitle(s.title)} by ${s.artist}"
        row.addView(img(s.coverUrl, 48, 48, DS.R_THUMB, s.title, if (s.isVideo) Icon.VIDEO else Icon.MUSIC))
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(11), 0, dp(4), 0)
        // Title description on the leaf text too, not only containers:
        // a container's description is not always exposed (run12).
        texts.addView(tv(cleanTitle(s.title), DS.T_TITLE, Color.WHITE)
            .apply { contentDescription = "Now playing: ${cleanTitle(s.title)} by ${s.artist}" })
        texts.addView(tv(s.artist, DS.T_SUB, MUT).apply { setPadding(0, dp(2), 0, 0) })
        row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        val playing = playerWantsPlay()
        row.addView(iconBtn(if (playing) Icon.PAUSE else Icon.PLAY, 26,
            desc = if (playing) "Pause" else "Play") {
            togglePlayback()
        })
        row.addView(iconBtn(Icon.NEXT, 24, desc = "Next song") { seekNextSong() })
        mini.addView(row)
        // Tap opens · swipe up opens · swipe down dismisses · swipe sideways skips
        var downX = 0f; var downY = 0f; var dragging = false
        row.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> { downX = e.rawX; downY = e.rawY; dragging = false; true }
                MotionEvent.ACTION_MOVE -> {
                    val dx = e.rawX - downX; val dy = e.rawY - downY
                    if (abs(dx) > dp(14) || abs(dy) > dp(14)) dragging = true
                    if (dragging) {
                        if (abs(dy) >= abs(dx)) mini.translationY = dy.coerceAtLeast(-dp(60).toFloat())
                        else row.translationX = dx * 0.55f
                    }
                    true }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    val dx = e.rawX - downX; val dy = e.rawY - downY
                    row.animate().translationX(0f).setDuration(160).start()
                    when {
                        !dragging -> openPlayer()
                        dy < -dp(44) && abs(dy) > abs(dx) -> { mini.translationY = 0f; openPlayer() }
                        dy > dp(44) && abs(dy) > abs(dx) -> {
                            mini.animate().translationY(mini.height.toFloat()).alpha(0f).setDuration(180)
                                .withEndAction {
                                    clearPlaybackState()
                                    mini.translationY = 0f; mini.alpha = 1f; refreshMini()
                                }.start() }
                        dx < -dp(64) -> { mini.translationY = 0f; seekNextSong() }
                        dx > dp(64) -> { mini.translationY = 0f; seekPrevSong() }
                        else -> mini.animate().translationY(0f).setDuration(160).start()
                    }
                    true }
                else -> true
            }
        }
        updateWidgetSnapshot(s)
        startMiniTicker()
    }
    private fun startMiniTicker() {
        miniTicker?.let { ui.removeCallbacks(it) }
        miniTicker = object : Runnable {
            override fun run() {
                val c = controller; val prog = miniProgress
                if (c != null && prog != null && mini.visibility == View.VISIBLE && c.duration > 0) {
                    val parentW = (prog.parent as? View)?.width ?: 0
                    if (parentW > 0) {
                        // scaleX, not layout width: a layout pass every
                    // second keeps the UI non-idle for dumps.
                    prog.pivotX = 0f
                    prog.scaleX = (c.currentPosition.toFloat() /
                        c.duration).coerceIn(0f, 1f)
                    }
                }
                checkStartStall(); checkSleepAndClip(); recordStats()
                if (mini.visibility == View.VISIBLE) ui.postDelayed(this, 1000)
            }
        }
        ui.post(miniTicker!!)
    }

    private var playerViews: MutableMap<String, View> = mutableMapOf()
    private var playerTickGen = 0
    private val matchingVideoCache = HashMap<String, Song?>()
    private fun matchingVideo(s: Song): Song? {
        if (s.isVideo) return s
        if (matchingVideoCache.containsKey(s.id)) return matchingVideoCache[s.id]
        // Videos only (~65), never the whole catalog: scanning every song
        // with norm() on the main thread in openPlayer blocked the UI for
        // seconds on slow phones/emulators (QA run16: hierarchy dump
        // idle-timed-out, app looked gone, 60.6s instant start).
        val t = norm(s.title); val a = norm(s.artist)
        val found = Catalog.videos().firstOrNull { norm(it.title) == t && norm(it.artist) == a }
        if (matchingVideoCache.size > 512) matchingVideoCache.clear()
        matchingVideoCache[s.id] = found
        return found
    }
    // The full-screen player is modal: everything under it must leave
    // the accessibility tree while it is up. QA run37 dumps showed the
    // Home page + mini player (with the NEXT song's title) instead of
    // the player, so Pause/Next taps landed on occluded mini controls
    // at the bottom of the screen and Daily Mix verification read the
    // stale mini title ("Kol Dodi - Preview") while the mix was in
    // fact playing in the overlay. Hiding the underlay also shrinks
    // every hierarchy dump during playback.
    private val underlayVisibility = HashMap<View, Int>()
    private fun setUnderlayA11y(hidden: Boolean) {
        if (!::root.isInitialized) return
        for (i in 0 until root.childCount) {
            val child = root.getChildAt(i)
            if (child === playerOverlay) continue
            child.importantForAccessibility = if (hidden)
                View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
            else View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
            // INVISIBLE too, not only a11y-hidden: QA47 dumps kept
            // returning the underlay + GONE mini and omitted the
            // overlay entirely, so taps computed from dumps landed
            // on the player. The overlay is opaque; the underlay
            // has no business in the tree while it is up. Previous
            // visibility is restored exactly (mini may be GONE).
            if (hidden) {
                if (!underlayVisibility.containsKey(child))
                    underlayVisibility[child] = child.visibility
                child.visibility = View.INVISIBLE
            } else {
                underlayVisibility.remove(child)?.let {
                    child.visibility = it }
            }
        }
        if (!hidden) underlayVisibility.clear()
    }
    private fun openPlayer(animate: Boolean = true) {
        val s = currentSong() ?: return
        hideKeyboard()
        playerOverlay?.let { root.removeView(it) }
        setUnderlayA11y(false)
        val overlay = FrameLayout(this); overlay.setBackgroundColor(BG); playerOverlay = overlay
        overlay.contentDescription = "Player: ${cleanTitle(s.title)} by ${s.artist}"
        overlay.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        overlay.layoutDirection = View.LAYOUT_DIRECTION_LTR
        // Attach BEFORE building the contents: if anything in the build
        // below throws, safeClick used to swallow it with the overlay
        // assigned but never added -- no player, and refreshMini hid
        // the mini because playerOverlay was non-null. The catch at
        // the end now falls back to the mini player instead.
        root.addView(overlay, FrameLayout.LayoutParams(-1, -1))
        setUnderlayA11y(true)
        try {
        val scroll = ScrollView(this); scroll.overScrollMode = View.OVER_SCROLL_NEVER
        scroll.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        val side = contentSide(560); l.setPadding(dp(side), dp(8), dp(side), dp(32))
        val top = LinearLayout(this); top.orientation = LinearLayout.HORIZONTAL; top.gravity = Gravity.CENTER_VERTICAL
        top.addView(iconBtn(Icon.CHEVRON_DOWN, 28, desc = "Close player") { closePlayer() })
        top.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f))
        top.addView(iconBtn(Icon.MORE_VERT, 24, desc = "More options") { songMenu(s, queue) }); l.addView(top)
        val vid = matchingVideo(s)
        if (vid != null) {
            val toggle = LinearLayout(this); toggle.orientation = LinearLayout.HORIZONTAL
            toggle.background = bg(CHIP, DS.R_PILL)
            toggle.layoutParams = LinearLayout.LayoutParams(dp(minOf(224, screenDp() - 64)), dp(44)).apply {
                gravity = Gravity.CENTER_HORIZONTAL; topMargin = dp(6); bottomMargin = dp(16) }
            fun seg(label: String, active: Boolean, click: () -> Unit): TextView {
                val t = tv(label, 14f, if (active) Color.BLACK else Color.WHITE, true); t.gravity = Gravity.CENTER
                t.background = bg(if (active) Color.WHITE else Color.TRANSPARENT, DS.R_PILL)
                t.contentDescription = label; t.isSelected = active; t.safeClick { if (!active) click() }; return t
            }
            toggle.addView(seg("Song", !videoMode) { videoMode = false; openPlayer(false) },
                LinearLayout.LayoutParams(0, -1, 1f))
            toggle.addView(seg("Video", videoMode) {
                videoMode = true
                if (!s.isVideo) playQueue(listOf(vid) + queue.filter { it.id != vid.id }, 0)
                openPlayer(false)
            }, LinearLayout.LayoutParams(0, -1, 1f))
            val wrap = LinearLayout(this); wrap.gravity = Gravity.CENTER; wrap.addView(toggle); l.addView(wrap)
        }
        // Artwork fills its box exactly: square for a song, 16:9 for a video.
        // No fixed tall box, so no black area above or below the picture.
        val artW = minOf(screenDp() - side * 2, 400)
        val artH = if (videoMode && s.isVideo) artW * 9 / 16 else artW
        val art = FrameLayout(this)
        art.layoutParams = LinearLayout.LayoutParams(dp(artW), dp(artH)).apply {
            gravity = Gravity.CENTER_HORIZONTAL; topMargin = dp(6) }
        art.clipToOutline = true
        art.outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(v: View, o: Outline) = o.setRoundRect(0, 0, v.width, v.height, dp(12).toFloat())
        }
        if (videoMode && s.isVideo) {
            val pv = PlayerView(this); pv.player = controller; pv.useController = false
            pv.resizeMode = androidx.media3.ui.AspectRatioFrameLayout.RESIZE_MODE_FIT
            pv.setShutterBackgroundColor(Color.BLACK)
            pv.setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING)
            art.addView(pv, FrameLayout.LayoutParams(-1, -1))
        } else {
            val cover = img(s.coverUrl, artW, artH, 12, s.title)
            cover.layoutParams = FrameLayout.LayoutParams(-1, -1)
            art.addView(cover)
        }
        val flash = FrameLayout(this); flash.background = bg(Color.argb(120, 0, 0, 0), 40)
        flash.layoutParams = FrameLayout.LayoutParams(dp(80), dp(80), Gravity.CENTER)
        val flashIcon = IconView(this, Icon.PAUSE, Color.WHITE, 38)
        flash.addView(flashIcon, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        flash.alpha = 0f; art.addView(flash)
        // Tap = play/pause · swipe down = close · swipe sideways = next/previous
        var downX = 0f; var downY = 0f; var downT = 0L
        art.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> { downX = e.rawX; downY = e.rawY; downT = e.eventTime; true }
                MotionEvent.ACTION_MOVE -> {
                    val dx = e.rawX - downX; val dy = e.rawY - downY
                    if (dy > 0 && abs(dy) > abs(dx)) {
                        overlay.translationY = dy * 0.85f
                        overlay.alpha = (1f - dy / (overlay.height.coerceAtLeast(1) * 1.4f)).coerceIn(0.35f, 1f)
                    } else if (abs(dx) > abs(dy)) art.translationX = dx * 0.55f
                    true }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    val dx = e.rawX - downX; val dy = e.rawY - downY
                    val dt = (e.eventTime - downT).coerceAtLeast(1)
                    val vy = dy * 1000f / dt
                    when {
                        (dy > dp(110) || (dy > dp(48) && vy > 900)) && abs(dy) > abs(dx) -> {
                            // Removed at once, no slide-away: while the
                            // overlay animated out it kept covering the
                            // mini player and bottom bar and ate taps.
                            if (playerOverlay === overlay) playerOverlay = null
                            overlay.animate().cancel()
                            root.removeView(overlay)
                            setUnderlayA11y(false)
                            hideKeyboard(); refreshMini() }
                        dx < -dp(64) && abs(dx) > abs(dy) -> {
                            art.animate().translationX(-dp(60).toFloat()).alpha(0.3f).setDuration(140)
                                .withEndAction { art.translationX = 0f; art.alpha = 1f }.start()
                            seekNextSong() }
                        dx > dp(64) && abs(dx) > abs(dy) -> {
                            art.animate().translationX(dp(60).toFloat()).alpha(0.3f).setDuration(140)
                                .withEndAction { art.translationX = 0f; art.alpha = 1f }.start()
                            seekPrevSong() }
                        abs(dx) < dp(12) && abs(dy) < dp(12) -> {
                            // A tap while the song is still buffering
                            // must not pause the start (an accidental
                            // second tap on the row behind the player
                            // landed here and froze QA at 0:00).
                            val wasPlaying = playerWantsPlay()
                            togglePlayback()
                            flashIcon.set(if (wasPlaying) Icon.PAUSE else Icon.PLAY, Color.WHITE)
                            flash.alpha = 1f; flash.scaleX = 0.85f; flash.scaleY = 0.85f
                            flash.animate().alpha(0f).scaleX(1.15f).scaleY(1.15f).setDuration(420).start() }
                        else -> {
                            overlay.animate().translationY(0f).alpha(1f).setDuration(170).start()
                            art.animate().translationX(0f).setDuration(170).start() }
                    }; true }
                else -> true
            }
        }
        art.contentDescription = "Cover: ${cleanTitle(s.title)}"
        l.addView(art)
        // The leaf title always carries the Player description, even
        // if the overlay container's own description is not exposed.
        val title = tv(cleanTitle(s.title), 20f, Color.WHITE, true, 2).apply {
            setPadding(0, dp(22), 0, 0); gravity = Gravity.START or Gravity.TOP
            contentDescription = "Player: ${cleanTitle(s.title)} by ${s.artist}"
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES }
        val artist = tv(s.artist + (s.album?.takeIf { it != "null" }?.let { " • $it" } ?: ""), DS.T_BODY, MUT)
            .apply { setPadding(0, dp(5), 0, 0) }
        l.addView(title); l.addView(artist)
        playerViews["title"] = title; playerViews["artist"] = artist
        val actions = HorizontalScrollView(this); actions.isHorizontalScrollBarEnabled = false
        actions.overScrollMode = View.OVER_SCROLL_NEVER
        val arow = LinearLayout(this); arow.orientation = LinearLayout.HORIZONTAL
        arow.setPadding(0, dp(18), 0, dp(4))
        fun action(icon: Icon, label: String, active: Boolean = false, click: () -> Unit) {
            val b = LinearLayout(this); b.orientation = LinearLayout.HORIZONTAL; b.gravity = Gravity.CENTER
            b.background = bg(if (active) Color.WHITE else CHIP, DS.R_PILL)
            b.setPadding(dp(16), 0, dp(16), 0)
            b.layoutParams = LinearLayout.LayoutParams(-2, dp(44)).apply { rightMargin = dp(8) }
            b.addView(IconView(this, icon, if (active) Color.BLACK else Color.WHITE, 19))
            b.addView(tv("  $label", DS.T_BODY, if (active) Color.BLACK else Color.WHITE, true))
            b.contentDescription = label; b.isSelected = active; b.safeClick { click() }; arow.addView(b)
        }
        action(if (liked.contains(s.id)) Icon.HEART_FILL else Icon.HEART, "Like", liked.contains(s.id)) {
            if (liked.contains(s.id)) liked.remove(s.id) else { liked.add(s.id); disliked.remove(s.id) }
            sync(); openPlayer(false) }
        action(Icon.THUMB_DOWN, "Dislike", disliked.contains(s.id)) {
            if (disliked.contains(s.id)) { disliked.remove(s.id); sync(); openPlayer(false) }
            else { disliked.add(s.id); liked.remove(s.id); sync(); seekNextSong() } }
        action(if (saved.contains(s.id)) Icon.BOOKMARK_FILL else Icon.BOOKMARK,
            if (saved.contains(s.id)) "Saved" else "Save", saved.contains(s.id)) {
            if (saved.contains(s.id)) saved.remove(s.id) else saved.add(s.id); sync(); openPlayer(false) }
        action(Icon.DOWNLOAD, if (downloaded.contains(s.id) && Downloads.has(this, s.id)) "Downloaded" else "Download",
            downloaded.contains(s.id)) { downloadSong(s) }
        action(Icon.RADIO, "Radio", radioSeed?.id == s.id) { startRadio(s) }
        action(Icon.PLUS, "Playlist") { showCreatePlaylist(s) }
        action(Icon.CHAT, "Comments") { closePlayer(); showComments(s) }
        action(Icon.SCISSORS, "Clip") { showShareClip(s) }
        action(Icon.MOON, "Sleep timer", sleepAtMs > 0 || sleepEndOfSong) { showSleepTimer() }
        action(Icon.CAR, "Car mode") { showCarMode() }
        actions.addView(arow); l.addView(actions)
        val seek = SeekBar(this); seek.max = 1000; seek.contentDescription = "Seek"
        // Progress moves every tick; as an accessibility node that
        // floods events and the UI never idles (QA44 dumps timed
        // out/stale during playback). Touch seeking is unaffected;
        // position text remains the accessible clock.
        seek.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        seek.setPadding(0, dp(18), 0, 0)
        seek.progressTintList = android.content.res.ColorStateList.valueOf(Color.WHITE)
        seek.progressBackgroundTintList = android.content.res.ColorStateList.valueOf(Color.parseColor("#4D4D4D"))
        seek.thumbTintList = android.content.res.ColorStateList.valueOf(Color.WHITE)
        val times = LinearLayout(this); times.orientation = LinearLayout.HORIZONTAL
        times.setPadding(0, dp(6), 0, 0)
        // Initial position is this song's, not a hardcoded 0:00:
        // reopening the player mid-song (or a rebuild) must not
        // flash/reset the clock the listener and QA read.
        val startPos = if (controller?.currentMediaItem?.mediaId == s.id)
            controller?.currentPosition ?: 0L else 0L
        // The clock/state/duration change while playing; as
        // accessibility nodes they fire an event every second, the
        // UI never idles, and hierarchy dumps time out or return
        // the stale underlay (QA44/46: player visually playing at
        // 0:32 while dumps showed Home+mini, Pause taps landed on
        // the occluded mini, instant start read 34s). Keep them
        // visual only; Pause/Play + audio session prove playback.
        val pos = tv(fmtMs(startPos), DS.T_CAPTION, MUT).apply {
            contentDescription = "Playback position"
            importantForAccessibility =
                View.IMPORTANT_FOR_ACCESSIBILITY_YES }
        val stateView = tv("", 1f, BG).apply {
            importantForAccessibility =
                View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
            layoutParams = LinearLayout.LayoutParams(-1, dp(1)) }
        playerViews["state"] = stateView
        val dur = tv("--:--", DS.T_CAPTION, MUT).apply {
            importantForAccessibility =
                View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS }
        times.addView(pos, LinearLayout.LayoutParams(0, -2, 1f)); times.addView(dur)
        l.addView(seek); l.addView(times); l.addView(stateView)
        playerViews["seek"] = seek; playerViews["pos"] = pos; playerViews["dur"] = dur
        seek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, p: Int, fromUser: Boolean) {
                if (fromUser) controller?.let { if (it.duration > 0) pos.text = fmtMs(it.duration * p / 1000) }
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {
                controller?.let { if (it.duration > 0) it.seekTo(it.duration * (sb?.progress ?: 0) / 1000) }
            }
        })
        val controls = LinearLayout(this); controls.orientation = LinearLayout.HORIZONTAL
        controls.gravity = Gravity.CENTER_VERTICAL; controls.setPadding(0, dp(14), 0, dp(10))
        val shuffleBtn = iconBtn(Icon.SHUFFLE, 22, if (shuffleOn) Color.WHITE else MUT, desc = "Shuffle") {
            shuffleOn = !shuffleOn; controller?.shuffleModeEnabled = shuffleOn
            toast(if (shuffleOn) "Shuffle on" else "Shuffle off"); openPlayer(false) }
        controls.addView(shuffleBtn, LinearLayout.LayoutParams(0, -2, 1f))
        controls.addView(iconBtn(Icon.PREV, 32, desc = "Previous song") { seekPrevSong() },
            LinearLayout.LayoutParams(0, -2, 1f))
        val playBox = FrameLayout(this); playBox.background = bg(Color.WHITE, 36)
        playBox.layoutParams = LinearLayout.LayoutParams(dp(72), dp(72))
        // The player opens BEFORE playQueue on a tap (same-frame
        // visual), so wantsPlay() still describes the previous,
        // paused song and the control was born labelled Play for a
        // song about to play (run 52967103868 Samples: position
        // advancing, no Pause ever exposed). A pending, not
        // user-paused song is playing: label it Pause from birth.
        val startPlaying = !userPaused &&
            (pendingSong?.id == s.id || wantsPlay())
        val playIcon = IconView(this, if (startPlaying) Icon.PAUSE else Icon.PLAY, Color.BLACK, 34)
        playBox.addView(playIcon, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        playBox.contentDescription = if (startPlaying) "Pause" else "Play"
        playBox.importantForAccessibility =
            View.IMPORTANT_FOR_ACCESSIBILITY_YES
        playBox.safeClick { togglePlayback() }
        controls.addView(playBox); playerViews["playIcon"] = playIcon; playerViews["playBox"] = playBox
        controls.addView(iconBtn(Icon.NEXT, 32, desc = "Next song") { seekNextSong() },
            LinearLayout.LayoutParams(0, -2, 1f))
        val repeatIcon = when (repeatMode) {
            Player.REPEAT_MODE_ONE -> Icon.REPEAT_ONE; else -> Icon.REPEAT }
        controls.addView(iconBtn(repeatIcon, 22,
            if (repeatMode == Player.REPEAT_MODE_OFF) MUT else Color.WHITE, desc = "Repeat") {
            repeatMode = when (repeatMode) {
                Player.REPEAT_MODE_OFF -> Player.REPEAT_MODE_ALL
                Player.REPEAT_MODE_ALL -> Player.REPEAT_MODE_ONE
                else -> Player.REPEAT_MODE_OFF }
            controller?.repeatMode = repeatMode
            toast(when (repeatMode) {
                Player.REPEAT_MODE_ALL -> "Repeat all"; Player.REPEAT_MODE_ONE -> "Repeat one"; else -> "Repeat off" })
            openPlayer(false)
        }, LinearLayout.LayoutParams(0, -2, 1f))
        l.addView(controls)
        scroll.addView(l); overlay.addView(scroll, FrameLayout.LayoutParams(-1, -1))
        // Up-next rows (8 covers) build after the player is on
        // screen, so opening never waits on them.
        val upNext = queue.drop(queueIndex + 1).take(8)
        val upQueue = queue
        // Deferred past the start: eight rows + covers built in the
        // first frame compete with the stream and the first dumps.
        ui.postDelayed({
            if (playerOverlay === overlay && overlay.isAttachedToWindow) {
                section(l, "Up next", inset = 0)
                if (upNext.isEmpty()) l.addView(tv("Nothing up next", DS.T_BODY, MUT).apply { setPadding(dp(2), 0, 0, 0) })
                upNext.forEach { l.addView(songRow(it, upQueue, it.artist, inset = 0)) }
            }
        }, 1500)
        // No slide-in: a translated overlay covers the bottom bar
        // while its content is off-screen, and on a busy main thread
        // the animation may not run for seconds (QA run33: player
        // open, every later tap dead, hierarchy still Home).
        overlay.translationY = 0f; overlay.alpha = 1f
        // Samples/video autoplay: attaching PlayerView (or a focus
        // blip while the player built) must not leave a just-tapped
        // song ready-but-paused. Only a deliberate pause stands.
        if (!userPaused && controller?.currentMediaItem?.mediaId == s.id &&
            controller?.playbackState != Player.STATE_ENDED) {
            controller?.volume = 1f; controller?.play()
        }
        refreshMini(); tickPlayer()
        } catch (e: Throwable) {
            try {
                val sw = java.io.StringWriter(); e.printStackTrace(java.io.PrintWriter(sw))
                File(filesDir, "last_crash.txt").writeText(
                    "YidMusic " + BuildConfig.VERSION_NAME + " player open error " +
                    java.util.Date().toString() + "\n" + sw.toString().take(6000))
            } catch (x: Throwable) {}
            if (playerOverlay === overlay) playerOverlay = null
            root.removeView(overlay)
            setUnderlayA11y(false)
            // Fallback must still show the song: keep it pending so the
            // mini player (with its title) is guaranteed to appear.
            if (pendingSong == null) pendingSong = s
            Log.e("YidMusic", "player build failed", e)
            refreshMini()
            toast("Something went wrong. Try again.")
        }
    }
    private fun closePlayer() {
        val o = playerOverlay ?: return
        playerOverlay = null
        // Remove at once, no slide-down: while the overlay was still
        // animating out it kept covering the bottom bar (and stayed in
        // the hierarchy), so the next tab tap landed on the player
        // and never selected (QA run12 Samples/Library).
        o.animate().cancel()
        root.removeView(o)
        setUnderlayA11y(false)
        hideKeyboard()
        refreshMini()
    }
    private fun fmtMs(ms: Long): String { if (ms <= 0) return "0:00"; val s = ms / 1000; return "%d:%02d".format(s / 60, s % 60) }
    private fun tickPlayer() {
        val gen = ++playerTickGen
        tickPlayerLoop(gen)
    }
    private fun tickPlayerLoop(gen: Int) {
        if (playerOverlay == null || gen != playerTickGen) return
        val c = controller
        (playerViews["seek"] as? SeekBar)?.let { if (c != null && c.duration > 0 && !it.isPressed) {
            val p = (c.currentPosition * 1000 / c.duration).toInt()
            if (it.progress != p) it.progress = p } }
        // Only touch the position text when the second actually changes:
        // rewriting it every 500ms floods accessibility events and can
        // keep hierarchy dumps from ever seeing an idle UI.
        (playerViews["pos"] as? TextView)?.let { val t = fmtMs(c?.currentPosition ?: 0)
            if (it.text != t) it.text = t }
        (playerViews["state"] as? TextView)?.let { val d = playbackStateLabel()
            if (it.contentDescription != d) it.contentDescription = d }
        // Buffering -> playing flips Pause/Play without a rebuild.
        val want = playerWantsPlay()
        val box = playerViews["playBox"]
        val wantDesc = if (want) "Pause" else "Play"
        if (box != null && box.contentDescription != wantDesc) {
            box.contentDescription = wantDesc
            (playerViews["playIcon"] as? IconView)?.set(
                if (want) Icon.PAUSE else Icon.PLAY, Color.BLACK)
        }
        // The Player title description must always name the song that
        // is actually current, even after a skip/transition that no
        // refresh caught.
        currentSong()?.let { s ->
            val desc = "Player: ${cleanTitle(s.title)} by ${s.artist}"
            if (playerOverlay?.contentDescription != desc)
                playerOverlay?.contentDescription = desc
            val titleView = playerViews["title"] as? TextView
            if (titleView != null && titleView.contentDescription != desc &&
                titleView.text == cleanTitle(s.title))
                titleView.contentDescription = desc
        }
        val durMs = if (c != null && c.duration > 0) c.duration else (currentSong()?.duration?.times(1000) ?: 0)
        (playerViews["dur"] as? TextView)?.let {
            val t = if (durMs > 0) fmtMs(durMs) else "--:--"
            if (it.text != t) it.text = t }
        checkStartStall(); checkSleepAndClip(); recordStats()
        // No unconditional auto-resume here: it undid deliberate
        // pauses (and sleep/clip pauses) within one tick whenever
        // userPaused had not been set by the listener yet. A stuck
        // start is resumed by checkStartStall, inside its start
        // window only. 500ms tick: position text only changes once
        // a second and the state label is stable now, so this no
        // longer floods accessibility -- and a 1s tick delayed the
        // visible position/Pause sync by up to a second.
        ui.postDelayed({ tickPlayerLoop(gen) }, 500)
    }
    private fun refreshPlayer() {
        if (playerOverlay == null) return
        val s = currentSong() ?: return
        (playerViews["playIcon"] as? IconView)?.set(
            if (playerWantsPlay()) Icon.PAUSE else Icon.PLAY, Color.BLACK)
        playerViews["playBox"]?.contentDescription =
            if (playerWantsPlay()) "Pause" else "Play"
        // Position/state in place too: a transition/skip must not
        // leave the previous song's clock on screen until the tick.
        (playerViews["pos"] as? TextView)?.let {
            val t = fmtMs(if (controller?.currentMediaItem?.mediaId == s.id)
                controller?.currentPosition ?: 0L else 0L)
            if (it.text != t) it.text = t }
        (playerViews["state"] as? TextView)?.let {
            val d = playbackStateLabel()
            if (it.contentDescription != d) it.contentDescription = d }
        playerOverlay?.contentDescription =
            "Player: ${cleanTitle(s.title)} by ${s.artist}"
        // Update title/artist in place on a skip/transition instead
        // of rebuilding the whole player (20 up-next rows + covers)
        // on the main thread every time a song changes or fails.
        (playerViews["title"] as? TextView)?.let {
            if (it.text != cleanTitle(s.title)) it.text = cleanTitle(s.title)
            it.contentDescription =
                "Player: ${cleanTitle(s.title)} by ${s.artist}" }
        (playerViews["artist"] as? TextView)?.let {
            val sub = s.artist + (s.album?.takeIf { a -> a != "null" }
                ?.let { a -> " • $a" } ?: "")
            if (it.text != sub) it.text = sub }
    }
    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        val overlay = (0 until root.childCount).map { root.getChildAt(it) }.lastOrNull { it.tag == "overlay" }
        when {
            overlay != null -> { hideKeyboard(); root.removeView(overlay) }
            playerOverlay != null -> closePlayer()
            backStack.isNotEmpty() -> goBack()
            tab != "home" -> showTab("home")
            else -> super.onBackPressed()
        }
    }
    private fun checkUpdates(manual: Boolean) {
        exec.execute {
            try {
                val url = "https://github.com/848848448/yidmusic/releases/latest/download/version.json"
                val txt = api.client.newCall(Request.Builder().url(url).build()).execute().use { it.body?.string() ?: "" }
                val d = JSONObject(txt); val code = d.optInt("versionCode"); val name = d.optString("versionName")
                val notes = d.optString("notes"); val apkUrl = d.optString("apkUrl")
                ui.post {
                    if (code > BuildConfig.VERSION_CODE && apkUrl.isNotBlank()) {
                        AlertDialog.Builder(this).setTitle("Update available — $name")
                            .setMessage(if (notes.isBlank()) "A new YidMusic update is ready." else notes)
                            .setPositiveButton("Update now") { _, _ -> downloadUpdate(apkUrl) }
                            .setNegativeButton("Later", null).show()
                    } else if (manual) toast("YidMusic is up to date (${BuildConfig.VERSION_NAME}).")
                }
            } catch (e: Exception) { if (manual) toast("Could not check for updates.") }
        }
    }
    private fun downloadUpdate(apkUrl: String) {
        toast("Downloading update…")
        exec.execute {
            try {
                val dir = File(cacheDir, "updates").apply { mkdirs() }
                val apk = File(dir, "YIDMUSIC.apk")
                api.client.newCall(Request.Builder().url(apkUrl).build()).execute().use { r ->
                    if (!r.isSuccessful) throw Exception("HTTP ${r.code}")
                    apk.outputStream().use { out -> r.body!!.byteStream().copyTo(out) }
                }
                ui.post {
                    val uri = FileProvider.getUriForFile(this, "com.yidmusic.app.files", apk)
                    val intent = Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
                    startActivity(intent)
                }
            } catch (e: Exception) { toast("Update download failed. Try again.") }
        }
    }

    // ================= Additions (lists 1+2, comments/likes, wedding
    // planner, daily mix / top charts / import / data saver / high
    // quality / gapless) — local-first, backend when live, graceful degrade.
    private var playlists = mutableListOf<Playlist>()
    private var followed = mutableSetOf<String>()
    private var profiles = mutableListOf<Profile>()
    private var currentProfileId = "main"
    private var radioSeed: Song? = null
    private var sleepAtMs = 0L; private var sleepEndOfSong = false
    private var clipEndSec = -1; private var clipLoop = false
    private var lastSyncAt = 0L; private var lastCatalogAt = 0L
    private var playTapAt = 0L; private var statsLastTick = 0L; private var statsSaveAt = 0L
    private var voiceCallback: ((String) -> Unit)? = null
    private var localPlayer: ExoPlayer? = null
    private var servicePlayer: Player? = null
    private val kidsMode: Boolean get() = prefs.getBoolean("kidsMode", false) ||
        profiles.firstOrNull { it.id == currentProfileId }?.kind == "kid"
    private fun prefBool(k: String, d: Boolean = false) = prefs.getBoolean(k, d)
    private fun setPrefBool(k: String, v: Boolean) = prefs.edit().putBoolean(k, v).apply()

    private fun loadAdditions() {
        try {
            playlists = mutableListOf()
            val pa = JSONArray(prefs.getString("playlists", "[]") ?: "[]")
            for (i in 0 until pa.length()) playlists.add(Playlist.fromJson(pa.getJSONObject(i)))
        } catch (e: Throwable) { playlists = mutableListOf() }
        followed = setOf("followed")
        try {
            profiles = mutableListOf()
            val pr = JSONArray(prefs.getString("profiles", "[]") ?: "[]")
            for (i in 0 until pr.length()) profiles.add(Profile.fromJson(pr.getJSONObject(i)))
        } catch (e: Throwable) { profiles = mutableListOf() }
        if (profiles.isEmpty()) profiles.add(Profile("main", user?.name ?: "Me", "parent"))
        currentProfileId = prefs.getString("currentProfile", "main") ?: "main"
        if (profiles.none { it.id == currentProfileId }) currentProfileId = profiles[0].id
        sleepAtMs = prefs.getLong("sleepAtMs", 0L)
        if (sleepAtMs in 1..System.currentTimeMillis()) sleepAtMs = 0L
    }
    private fun savePlaylists() {
        val a = JSONArray(); playlists.forEach { a.put(it.toJson()) }
        prefs.edit().putString("playlists", a.toString()).apply()
    }
    private fun saveProfiles() {
        val a = JSONArray(); profiles.forEach { a.put(it.toJson()) }
        prefs.edit().putString("profiles", a.toString()).putString("currentProfile", currentProfileId).apply()
    }
    private fun playlistSongs(p: Playlist): List<Song> = p.ids.mapNotNull { Catalog.byId[it] }
    private fun kidsFilter(list: List<Song>): List<Song> =
        if (!kidsMode) list else list.filter { isKidsSong(it) }
    private fun isKidsSong(s: Song): Boolean {
        if (playlists.any { it.name.contains("kid", true) && it.ids.contains(s.id) }) return true
        // Server classification decides: cls/tag kids is in, a song the
        // server classified as anything else is out even if its title
        // mentions kids. Title words are fallback for unclassified only.
        if (s.isKidsClassified) return true
        if (s.classified) return false
        val t = (s.title + " " + s.artist + " " + (s.album ?: "")).lowercase()
        return listOf("kids", "kinder", "children", "\u05d9\u05dc\u05d3\u05d9\u05dd", "\u05e7\u05d9\u05e0\u05d3\u05e2\u05e8", "kindergarten", "sing along")
            .any { t.contains(it) }
    }
    private fun visiblePureSingles() = kidsFilter(Catalog.pureSingles())
    private fun visibleSamples() = kidsFilter(Catalog.samples())
    private fun visibleMusicVideos() = kidsFilter(Catalog.musicVideos())
    // Newest first by when it arrived (server-tagged new first), never
    // by release date alone.
    private fun <T> List<T>.byNew(ts: (T) -> Long, tagged: (T) -> Boolean = { false }): List<T> =
        sortedWith(compareByDescending<T> { if (tagged(it)) 1 else 0 }.thenByDescending { ts(it) })
    private fun kindOf(s: Song): String =
        if (!s.wedding && !s.isVideo && Catalog.isAlbumTrack(s)) "Album song" else s.kindLabel
    private fun visibleSingles() = kidsFilter(Catalog.singles())
    private fun visibleSongSingles() = kidsFilter(Catalog.songSingles())

    // ---- generic sheet / dialog helpers (YTM bottom sheet look) ----
    private fun sheet(title: String, build: (LinearLayout, () -> Unit) -> Unit) {
        val overlay = FrameLayout(this); overlay.setBackgroundColor(Color.argb(160, 0, 0, 0)); overlay.tag = "overlay"
        val sheetL = LinearLayout(this); sheetL.orientation = LinearLayout.VERTICAL
        sheetL.layoutDirection = View.LAYOUT_DIRECTION_LTR
        sheetL.background = GradientDrawable().apply { setColor(DS.SURFACE)
            cornerRadii = floatArrayOf(dp(16).toFloat(), dp(16).toFloat(), dp(16).toFloat(), dp(16).toFloat(), 0f, 0f, 0f, 0f) }
        sheetL.setPadding(dp(20), dp(10), dp(20), dp(24))
        val handle = View(this); handle.background = bg(Color.parseColor("#4D4D4D"), 2)
        handle.layoutParams = LinearLayout.LayoutParams(dp(36), dp(4)).apply {
            gravity = Gravity.CENTER_HORIZONTAL; bottomMargin = dp(12) }
        sheetL.addView(handle)
        sheetL.addView(tv(title, 19f, Color.WHITE, true).apply { setPadding(0, 0, 0, dp(10)) })
        val scroll = ScrollView(this); scroll.overScrollMode = View.OVER_SCROLL_NEVER
        val body = LinearLayout(this); body.orientation = LinearLayout.VERTICAL
        scroll.addView(body)
        sheetL.addView(scroll, LinearLayout.LayoutParams(-1, -2))
        fun close() { root.removeView(overlay) }
        build(body) { close() }
        overlay.addView(sheetL, FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
        overlay.safeClick { close() }; sheetL.safeClick { }
        root.addView(overlay, FrameLayout.LayoutParams(-1, -1))
        sheetL.post { sheetL.translationY = sheetL.height.toFloat()
            sheetL.animate().translationY(0f).setDuration(220)
                .setInterpolator(android.view.animation.DecelerateInterpolator()).start() }
    }
    private fun sheetItem(body: LinearLayout, icon: Icon, label: String, sub: String? = null,
                          close: () -> Unit, action: () -> Unit) {
        val r = LinearLayout(this); r.orientation = LinearLayout.HORIZONTAL; r.gravity = Gravity.CENTER_VERTICAL
        r.setPadding(dp(4), dp(6), dp(4), dp(6)); r.minimumHeight = dp(56)
        r.addView(IconView(this, icon, Color.WHITE, 23).apply {
            layoutParams = LinearLayout.LayoutParams(dp(40), dp(40)) })
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(8), 0, 0, 0)
        texts.addView(tv(label, DS.T_TITLE, Color.WHITE))
        if (sub != null) texts.addView(tv(sub, DS.T_SUB, MUT).apply { setPadding(0, dp(2), 0, 0) })
        r.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        r.foreground = ripple(); r.contentDescription = label
        r.safeClick { close(); action() }; body.addView(r)
    }
    private fun textDialog(title: String, hint: String, initial: String = "", numeric: Boolean = false,
                           okLabel: String = "Save", done: (String) -> Unit) {
        val input = EditText(this); input.hint = hint; input.setText(initial)
        input.contentDescription = hint; input.setTextColor(Color.WHITE); input.setHintTextColor(DS.FAINT)
        if (numeric) input.inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
        AlertDialog.Builder(this).setTitle(title).setView(input)
            .setPositiveButton(okLabel) { _, _ -> done(input.text.toString().trim()) }
            .setNegativeButton("Cancel", null).show()
    }
    private fun shareText(text: String, title: String = "Share") {
        try {
            val i = Intent(Intent.ACTION_SEND).setType("text/plain")
                .putExtra(Intent.EXTRA_TEXT, text).putExtra(Intent.EXTRA_SUBJECT, title)
            startActivity(Intent.createChooser(i, title))
        } catch (e: Throwable) { toast("Sharing is not available on this phone.") }
    }
    private fun toggleView(on: Boolean, desc: String, changed: (Boolean) -> Unit): FrameLayout {
        val track = FrameLayout(this)
        track.layoutParams = LinearLayout.LayoutParams(dp(52), dp(32))
        track.contentDescription = desc; track.isSelected = on
        fun draw(v: Boolean) {
            track.background = bg(if (v) RED else DS.SURFACE2, 16)
            track.removeAllViews()
            val knob = View(this); knob.background = bg(Color.WHITE, 13)
            knob.layoutParams = FrameLayout.LayoutParams(dp(26), dp(26),
                if (v) Gravity.END or Gravity.CENTER_VERTICAL else Gravity.START or Gravity.CENTER_VERTICAL)
                .apply { leftMargin = dp(3); rightMargin = dp(3) }
            track.addView(knob); track.isSelected = v
        }
        var state = on; draw(state)
        track.safeClick { state = !state; draw(state); changed(state) }
        return track
    }
    private fun toggleRow(card: LinearLayout, icon: Icon, title: String, sub: String?,
                          key: String, def: Boolean = false, after: ((Boolean) -> Unit)? = null) {
        val r = LinearLayout(this); r.orientation = LinearLayout.HORIZONTAL; r.gravity = Gravity.CENTER_VERTICAL
        r.setPadding(dp(16), dp(11), dp(16), dp(11)); r.minimumHeight = dp(60)
        r.addView(IconView(this, icon, Color.WHITE, 23).apply {
            layoutParams = LinearLayout.LayoutParams(dp(38), dp(38)) })
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(8), 0, dp(8), 0)
        texts.addView(tv(title, DS.T_TITLE, Color.WHITE).apply {
            contentDescription = title
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES })
        if (sub != null) texts.addView(tv(sub, DS.T_SUB, MUT, false, 2).apply { setPadding(0, dp(3), 0, 0) })
        r.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        val track = toggleView(prefBool(key, def), title) { v ->
            setPrefBool(key, v); r.isSelected = v; after?.invoke(v) }
        r.addView(track)
        r.contentDescription = title
        r.isSelected = prefBool(key, def)
        r.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        // Whole row is the tap target (like every settings app), which
        // also makes the row a real clickable node for readers/QA --
        // toggle rows were invisible to the settings scan before.
        r.foreground = ripple()
        r.safeClick { track.performClick() }
        card.addView(r)
    }
    private fun fourCover(songs: List<Song>, size: Int, label: String): FrameLayout {
        val frame = FrameLayout(this)
        frame.layoutParams = LinearLayout.LayoutParams(dp(size), dp(size))
        frame.background = bg(DS.SURFACE2, DS.R_CARD); frame.clipToOutline = true
        frame.outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(v: View, o: Outline) = o.setRoundRect(0, 0, v.width, v.height, dp(DS.R_CARD).toFloat()) }
        val covers = songs.map { it.coverUrl }.filter { it.isNotBlank() }.distinct().take(4)
        if (covers.size < 4) {
            val one = img(covers.firstOrNull(), size, size, DS.R_CARD, label, Icon.LIST)
            one.layoutParams = FrameLayout.LayoutParams(-1, -1); frame.addView(one)
        } else {
            val half = size / 2
            covers.forEachIndexed { i, url ->
                val im = img(url, half, half, 0, label)
                im.layoutParams = FrameLayout.LayoutParams(dp(half), dp(half),
                    (if (i % 2 == 0) Gravity.START else Gravity.END) or
                    (if (i < 2) Gravity.TOP else Gravity.BOTTOM))
                frame.addView(im)
            }
        }
        return frame
    }
    private fun playlistRow(l: LinearLayout, p: Playlist) {
        val songs = playlistSongs(p)
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.layoutDirection = View.LAYOUT_DIRECTION_LTR
        row.setPadding(dp(DS.PAGE), dp(7), dp(4), dp(7)); row.minimumHeight = dp(72)
        row.addView(fourCover(songs, 56, p.name))
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(14), 0, dp(4), 0)
        texts.addView(tv(p.name, DS.T_TITLE, Color.WHITE))
        texts.addView(tv("Playlist • ${songs.size} songs" + if (p.shared) " • Shared" else "" +
            (p.owner?.let { " • by $it" } ?: ""), DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
        row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        row.addView(iconBtn(Icon.MORE_VERT, 22, desc = "More options for playlist ${p.name}") { playlistMenu(p) })
        row.foreground = ripple(); row.contentDescription = "Playlist: ${p.name}"
        row.safeClick { showPlaylist(p) }; l.addView(row)
    }
    private fun playlistMenu(p: Playlist) = sheet(p.name) { body, close ->
        sheetItem(body, Icon.PLAY, "Play", null, close) { playQueue(playlistSongs(p), 0); openPlayer() }
        sheetItem(body, Icon.SHARE, "Share playlist", "Anyone with the link can listen", close) { sharePlaylist(p) }
        sheetItem(body, Icon.DOWNLOAD, "Download playlist", null, close) {
            playlistSongs(p).take(100).forEach { downloadSong(it) } }
        sheetItem(body, Icon.PERSON, "Rename playlist", null, close) {
            textDialog("Rename playlist", "Playlist name", p.name) { n ->
                if (n.isNotBlank()) { p.name = n; savePlaylists(); sync(); currentPage?.invoke() } } }
        sheetItem(body, Icon.CLOSE, "Delete playlist", null, close) {
            AlertDialog.Builder(this).setTitle("Delete \"${p.name}\"?")
                .setPositiveButton("Delete") { _, _ ->
                    playlists.remove(p); savePlaylists(); sync(); showTab("library") }
                .setNegativeButton("Cancel", null).show() }
    }
    private fun createPlaylist(name: String, first: Song? = null, shared: Boolean = false): Playlist {
        val p = Playlist("pl" + System.currentTimeMillis().toString(36), name.ifBlank { "My playlist" },
            mutableListOf(), shared)
        if (first != null) p.ids.add(first.id)
        playlists.add(0, p); savePlaylists(); sync()
        if (shared) sharePlaylist(p)
        return p
    }
    private fun showCreatePlaylist(first: Song? = null) =
        sheet(if (first != null) "Add to playlist" else "Create playlist") { body, close ->
        if (first != null) {
            val head = LinearLayout(this); head.orientation = LinearLayout.HORIZONTAL; head.gravity = Gravity.CENTER_VERTICAL
            head.addView(img(first.coverUrl, DS.THUMB, DS.THUMB, DS.R_THUMB, first.title))
            val ht = LinearLayout(this); ht.orientation = LinearLayout.VERTICAL; ht.setPadding(dp(12), 0, 0, 0)
            ht.addView(tv(cleanTitle(first.title), DS.T_TITLE, Color.WHITE, true))
            ht.addView(tv(first.artist, DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
            head.addView(ht, LinearLayout.LayoutParams(0, -2, 1f)); body.addView(head)
        }
        val nameIn = EditText(this); nameIn.hint = "New playlist name"; nameIn.contentDescription = "New playlist name"
        nameIn.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        nameIn.setTextColor(Color.WHITE); nameIn.setHintTextColor(DS.FAINT)
        nameIn.background = bg(CARD, 12); nameIn.setPadding(dp(16), dp(14), dp(16), dp(14))
        nameIn.layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(16) }
        body.addView(nameIn)
        var shareChoice = false
        val privRow = LinearLayout(this); privRow.orientation = LinearLayout.HORIZONTAL
        privRow.setPadding(0, dp(12), 0, dp(4))
        fun choice(label: String, value: Boolean): TextView {
            val t = tv(label, DS.T_BODY, Color.WHITE, true); t.gravity = Gravity.CENTER
            t.background = bg(CHIP, DS.R_PILL); t.setPadding(dp(16), dp(10), dp(16), dp(10))
            t.contentDescription = label
            t.safeClick { shareChoice = value
                privRow.getChildAt(0).background = bg(if (!value) Color.WHITE else CHIP, DS.R_PILL)
                (privRow.getChildAt(0) as TextView).setTextColor(if (!value) Color.BLACK else Color.WHITE)
                privRow.getChildAt(1).background = bg(if (value) Color.WHITE else CHIP, DS.R_PILL)
                (privRow.getChildAt(1) as TextView).setTextColor(if (value) Color.BLACK else Color.WHITE) }
            return t
        }
        privRow.addView(choice("Private", false), LinearLayout.LayoutParams(-2, -2).apply { rightMargin = dp(8) })
        privRow.addView(choice("Anyone with link", true))
        (privRow.getChildAt(0) as TextView).background = bg(Color.WHITE, DS.R_PILL)
        (privRow.getChildAt(0) as TextView).setTextColor(Color.BLACK)
        body.addView(privRow)
        val create = bigButton(if (first != null) "Create and add song" else "Create playlist", RED, Color.WHITE) {
            val n = nameIn.text.toString().trim()
            if (n.isBlank()) { toast("Give the playlist a name first."); return@bigButton }
            val p = createPlaylist(n, first, shareChoice); close(); toast("Playlist created")
            if (first == null) showPlaylist(p)
        }
        create.contentDescription = if (first != null) "Create and add song" else "Create playlist"
        create.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        body.addView(create)
        if (playlists.isNotEmpty()) {
            body.addView(tv("Add to an existing playlist", DS.T_SUB, MUT, true).apply { setPadding(0, dp(18), 0, dp(6)) })
            playlists.forEach { p ->
                val has = first != null && p.ids.contains(first.id)
                sheetItem(body, if (has) Icon.CHECK else Icon.LIST, p.name,
                    "${playlistSongs(p).size} songs" + if (has) " • already in" else "", close) {
                    if (first != null && !has) { p.ids.add(first.id); savePlaylists(); sync(); toast("Added to ${p.name}") }
                    else if (first == null) showPlaylist(p)
                }
            }
        }
    }
    private fun showPlaylist(p: Playlist) { pushBack(); closeOverlays(); page { l ->
        val songs = playlistSongs(p)
        backHeader(l, p.name, "Playlist • ${songs.size} songs" + if (p.shared) " • Shared link" else "")
        val hero = fourCover(songs, minOf(screenDp() - DS.PAGE * 2, 300), p.name)
        hero.layoutParams = LinearLayout.LayoutParams(dp(minOf(screenDp() - DS.PAGE * 2, 300)),
            dp(minOf(screenDp() - DS.PAGE * 2, 300))).apply {
            gravity = Gravity.CENTER_HORIZONTAL; setMargins(dp(DS.PAGE), dp(8), dp(DS.PAGE), 0) }
        l.addView(hero)
        if (p.shared) l.addView(tv("Anyone with the link can listen", DS.T_SUB, MUT).apply {
            gravity = Gravity.CENTER; setPadding(dp(DS.PAGE), dp(12), dp(DS.PAGE), 0) })
        playShuffleRow(l, songs)
        val actions = HorizontalScrollView(this); actions.isHorizontalScrollBarEnabled = false
        val arow = LinearLayout(this); arow.orientation = LinearLayout.HORIZONTAL
        arow.setPadding(dp(DS.PAGE), dp(10), dp(DS.PAGE), dp(4))
        fun act(icon: Icon, label: String, click: () -> Unit) {
            val b = LinearLayout(this); b.orientation = LinearLayout.HORIZONTAL; b.gravity = Gravity.CENTER
            b.background = bg(CHIP, DS.R_PILL); b.setPadding(dp(16), 0, dp(16), 0)
            b.layoutParams = LinearLayout.LayoutParams(-2, dp(44)).apply { rightMargin = dp(8) }
            b.addView(IconView(this, icon, Color.WHITE, 19))
            b.addView(tv("  $label", DS.T_BODY, Color.WHITE, true))
            b.contentDescription = label; b.safeClick { click() }; arow.addView(b)
        }
        act(Icon.SHARE, "Share") { sharePlaylist(p) }
        act(Icon.DOWNLOAD, "Download") { songs.take(100).forEach { downloadSong(it) } }
        act(Icon.PLUS, "Add songs") { showAddSongs(p) }
        act(Icon.HEART, "Like") { songs.forEach { liked.add(it.id) }; sync(); toast("Liked ${songs.size} songs") }
        actions.addView(arow); l.addView(actions)
        if (songs.isEmpty()) l.addView(emptyState(Icon.LIST, "No songs yet", "Add songs to this playlist.",
            "Add songs") { showAddSongs(p) })
        songs.forEachIndexed { i, s -> l.addView(songRow(s, songs, "${i + 1} • ${s.artist}")) }
    } }
    private fun showAddSongs(p: Playlist, weddingPart: Int = -1) {
        pushBack(); closeOverlays()
        var query = ""
        fun render() { page { l ->
            backHeader(l, "Add songs", "Tap a song to add it to ${p.name}")
            val search = EditText(this); search.hint = "Search songs"; search.contentDescription = "Search songs to add"
            search.setHintTextColor(DS.FAINT); search.setTextColor(Color.WHITE); search.textSize = 15f
            search.background = bg(CARD, DS.R_PILL); search.setPadding(dp(18), dp(12), dp(18), dp(12))
            search.setText(query); search.setSelection(query.length)
            search.layoutParams = LinearLayout.LayoutParams(-1, -2).apply { setMargins(dp(DS.PAGE), dp(6), dp(DS.PAGE), dp(8)) }
            search.setOnEditorActionListener { _, _, _ -> query = search.text.toString(); render(); true }
            l.addView(search)
            val sq = if (query.isBlank()) null else prepareSearch(query)
            val list = when {
                query.isBlank() -> visibleSongSingles().take(60)
                sq == null -> emptyList()
                else -> visibleSongSingles().mapNotNull { s ->
                    val sc = searchScore(sq, s.title, s.artist)
                    if (sc > 0) s to sc else null
                }.sortedByDescending { it.second }.take(60).map { it.first }
            }
            list.forEach { s ->
                val row = songRow(s, list)
                row.contentDescription = "Add song: ${cleanTitle(s.title)} by ${s.artist}"
                row.safeClick {
                    if (weddingPart >= 0) addToWeddingPart(weddingPart, s)
                    else if (!p.ids.contains(s.id)) { p.ids.add(s.id); savePlaylists(); sync() }
                    toast("Added ${cleanTitle(s.title)}"); goBack()
                }
                l.addView(row)
            }
        } }
        render()
    }
    private fun sharePlaylist(p: Playlist) {
        p.shared = true; savePlaylists()
        toast("Making share link…")
        exec.execute {
            val d = api.sharePlaylist(p.name, p.ids, p.id)
            val url = d?.str("url") ?: d?.str("shareId")?.let { "$BASE/?pl=$it" }
                ?: "$BASE/?pl=local:" + android.net.Uri.encode(p.name) + ":" + p.ids.take(200).joinToString(",")
            if (d?.str("shareId") != null) { p.shareId = d.str("shareId"); savePlaylists() }
            ui.post { shareText("${p.name} — listen on YidMusic\n$url", "Share playlist") }
        }
    }
    private fun importPlaylistDialog() {
        textDialog("Import playlist", "Paste a playlist link", "", okLabel = "Import") { text ->
            if (text.isBlank()) return@textDialog
            toast("Importing playlist…")
            exec.execute {
                val token = Regex("[?&]pl=([^\\s&]+)").find(text)?.groupValues?.get(1)
                    ?.let { android.net.Uri.decode(it) } ?: text.trim()
                var name = "Imported playlist"; var ids: List<String> = emptyList()
                if (token.startsWith("local:")) {
                    val parts = token.removePrefix("local:").split(":", limit = 2)
                    if (parts.size == 2) { name = parts[0].ifBlank { name }; ids = parts[1].split(",").filter { it.isNotBlank() } }
                } else {
                    val d = api.sharedPlaylist(token)
                    if (d != null) {
                        name = d.strOr("name", name)
                        val a = d.optJSONArray("ids")
                        if (a != null) ids = (0 until a.length()).map { a.optString(it) }
                    }
                }
                if (ids.isEmpty()) ids = Catalog.songs.map { it.id }.filter { text.contains(it) }
                val playable = ids.filter { Catalog.byId.containsKey(it) }
                ui.post {
                    if (playable.isEmpty()) toast("Could not import that playlist. Check the link and try again.")
                    else {
                        val p = Playlist("pl" + System.currentTimeMillis().toString(36), name,
                            playable.toMutableList(), shared = true, owner = "Shared with me")
                        playlists.add(0, p); savePlaylists(); sync(); showPlaylist(p)
                    }
                }
            }
        }
    }

    // ---- Radio / mixes / daily / charts (server first, local scoring) ----
    // Every mix/radio is kind-pure: a wedding seed stays in weddings, a
    // sample seed in samples, a video seed in music videos, a song seed
    // in songs. Server-returned ids are filtered the same way, so a
    // wrong-kind id from the server can never pollute the queue.
    private fun sameKind(seed: Song, s: Song): Boolean = when {
        seed.wedding -> s.wedding
        seed.isSampleClassified -> s.isSample
        seed.isVideo -> !s.wedding && s.isMusicVideo
        else -> !s.wedding && !s.isVideo
    }
    // Autoplay queues (daily/mood/top/radio) carry full songs only:
    // a preview/sample clip misclassified as a single (QA daily mix
    // opened on "Kol Dodi Preview" and never verified) must not head
    // a mix. Browsing/search still show it where it belongs.
    private fun fullSong(s: Song) = !s.isPreviewLike
    private fun radioQueue(seed: Song, limit: Int = 50): List<Song> {
        val pool = kidsFilter(Catalog.playable()).filter {
            it.id != seed.id && !disliked.contains(it.id) && sameKind(seed, it) &&
                (seed.isVideo || seed.wedding || fullSong(it)) }
        val rnd = java.util.Random((seed.id + java.time.LocalDate.now().toString()).hashCode().toLong())
        val scored = pool.map { s ->
            var score = rnd.nextInt(20)
            if (s.artists.any { seed.artists.contains(it) }) score += 50
            if (!s.album.isNullOrBlank() && s.album == seed.album) score -= 40
            // Server tags/tempo: shared mood tags and close bpm are the
            // strongest "sounds alike" signal the catalog carries.
            score += minOf(36, s.tags.count { seed.tags.contains(it) } * 12)
            val b1 = seed.effBpm; val b2 = s.effBpm
            if (b1 != null && b2 != null) score += when {
                abs(b1 - b2) <= 10 -> 20; abs(b1 - b2) <= 20 -> 10; abs(b1 - b2) > 40 -> -20; else -> 0 }
            else if (seed.tempoBand != null && seed.tempoBand == s.tempoBand) score += 10
            val y1 = Catalog.year(seed)?.toIntOrNull(); val y2 = Catalog.year(s)?.toIntOrNull()
            if (y1 != null && y2 != null && abs(y1 - y2) <= 3) score += 10
            if (liked.contains(s.id)) score += 15
            if (history.take(50).contains(s.id)) score -= 60
            s to score
        }.sortedByDescending { it.second }.map { it.first }
        val out = mutableListOf(seed); var lastArtist = ""; var run = 0
        for (s in scored) {
            if (out.size >= limit) break
            if (s.artist == lastArtist && run >= 2) continue
            if (s.artist == lastArtist) run++ else { lastArtist = s.artist; run = 1 }
            out.add(s)
        }
        return out
    }
    private fun startRadio(seed: Song) {
        radioSeed = seed; clipEndSec = -1
        playQueue(radioQueue(seed), 0); openPlayer()
        exec.execute {
            val ids = api.radioIds(seed.id, history.take(50)) ?: return@execute
            val songs = kidsFilter(ids.mapNotNull { Catalog.byId[it] })
                .filter { it.id != seed.id && sameKind(seed, it) && (seed.isVideo || seed.wedding || fullSong(it)) }
            if (songs.size >= 10 && radioSeed?.id == seed.id) ui.post {
                val cur = currentSong()
                if (cur?.id == seed.id) { queue = listOf(seed) + songs; windowEnd = minOf(queue.size, windowEnd) }
            }
        }
    }
    private fun showRadio() {
        val seed = radioSeed ?: currentSong() ?: visibleSongSingles().firstOrNull() ?: return
        pushBack(); closeOverlays(); page { l ->
            backHeader(l, "Radio", "Based on ${seed.artist} • Endless similar songs")
            val list = if (queue.isNotEmpty() && radioSeed != null) queue else radioQueue(seed)
            playShuffleRow(l, list)
            val stop = tv("Stop radio", DS.T_TITLE, DS.ERROR, true)
            stop.setPadding(dp(DS.PAGE), dp(10), dp(DS.PAGE), dp(6)); stop.contentDescription = "Stop radio"
            stop.safeClick { radioSeed = null; toast("Radio stopped"); goBack() }; l.addView(stop)
            section(l, "Up next")
            list.take(40).forEach { l.addView(songRow(it, list)) }
        }
    }
    private val moods = listOf(
        Triple("relax", "Relax", listOf("relax", "calm", "nigun", "slow", "shabbos", "kumzitz", "ballad")),
        Triple("workout", "Workout", listOf("workout", "dance", "freilich", "energy", "fast", "upbeat")),
        Triple("wedding", "Wedding", listOf("wedding", "chuppah", "chasunah")),
        Triple("late-night", "Late Night", listOf("late-night", "night", "nigun", "kumzitz", "calm", "slow")),
        Triple("happy", "Happy", listOf("happy", "simcha", "freilich", "upbeat", "dance")),
        Triple("focus", "Focus", listOf("focus", "instrumental", "piano", "violin", "calm")))
    // Title words are fallback only, for songs with no server fields.
    private val moodTitleWords = mapOf(
        "relax" to listOf("relax", "calm", "nigun", "\u05e0\u05d9\u05d2\u05d5\u05df", "slow", "shabbos", "\u05e9\u05d1\u05ea"),
        "workout" to listOf("workout", "dance", "\u05e8\u05d9\u05e7\u05d5\u05d3", "freilich", "\u05e4\u05e8\u05d9\u05d9\u05dc\u05d9\u05da", "energy"),
        "late-night" to listOf("night", "\u05dc\u05d9\u05dc\u05d4", "nigun", "\u05e0\u05d9\u05d2\u05d5\u05df", "kumzitz", "\u05e7\u05d5\u05de\u05e6\u05d9\u05e5"),
        "happy" to listOf("happy", "simcha", "\u05e9\u05de\u05d7\u05d4", "freilich", "\u05e4\u05e8\u05d9\u05d9\u05dc\u05d9\u05da"),
        "focus" to listOf("focus", "instrumental", "piano", "violin", "calm"))
    private val allMoodTags: Set<String> by lazy { moods.flatMap { it.third }.toSet() }
    private fun moodMatches(id: String, s: Song): Boolean {
        // Wedding mix = wedding tracks only. Every other mood = songs
        // only: no wedding tracks, no videos, no samples, ever.
        if (id == "wedding") return s.wedding
        if (s.wedding || s.isVideo) return false
        val aliases = moods.firstOrNull { it.first == id }?.third ?: return false
        if (aliases.any { s.hasTag(it) || s.hasCls(it) }) return true
        // Classified with a different mood: the server already said
        // what this is, tempo/title words do not override it.
        if (s.tags.any { allMoodTags.contains(it) }) return false
        // No mood tag: server tempo/bpm places it, purely by speed.
        val bpm = s.effBpm
        when (id) {
            "relax", "late-night" -> if (s.tempoBand == "slow") return true
            "workout" -> if (s.tempoBand == "fast") return true
            "happy" -> if (s.tempoBand == "fast" || (bpm != null && bpm >= 105)) return true
            "focus" -> if (s.tempoBand == "slow" || (bpm != null && bpm <= 100)) return true
        }
        if (s.classified || bpm != null || s.tempo != null) return false
        val t = (s.title + " " + s.artist + " " + (s.album ?: "")).lowercase()
        return (moodTitleWords[id] ?: emptyList()).any { t.contains(it) }
    }
    // Snapshot parameters: mix computation runs off the main thread
    // while liked/history/etc. mutate on it. Reading the live sets
    // there could throw ConcurrentModificationException, which the
    // old madeForYou swallowed into an empty, never-filled shelf
    // (run 52967103868: Daily Mix card not in Explore).
    private fun moodSongs(id: String,
                          dislikedSnap: Set<String> = disliked.toSet()): List<Song> {
        if (moods.none { it.first == id }) return emptyList()
        val seed = (id + java.time.LocalDate.now().toString()).hashCode().toLong()
        val base = if (id == "wedding") kidsFilter(Catalog.playable())
            else visibleSongSingles().filter { fullSong(it) }
        // Pure or small: never padded with the whole catalog.
        return base.filter { moodMatches(id, it) && !dislikedSnap.contains(it.id) }
            .shuffled(java.util.Random(seed)).take(50)
    }
    private fun dailyMix(likedSnap: Set<String> = liked.toSet(),
                         followedSnap: Set<String> = followed.toSet(),
                         historySnap: List<String> = history.toList(),
                         dislikedSnap: Set<String> = disliked.toSet()): List<Song> {
        val seed = (java.time.LocalDate.now().toString() + (user?.email ?: "")).hashCode().toLong()
        val recent = historySnap.take(80).toSet()
        val pool = visibleSongSingles().filter { fullSong(it) }
        val loved = pool.filter { !dislikedSnap.contains(it.id) && (likedSnap.contains(it.id) || followedSnap.contains(it.artist) ||
            recent.contains(it.id)) }
        val fresh = pool.filter { !dislikedSnap.contains(it.id) }.byNew({ it.newTs }, { it.isNewTagged }).take(120)
        return (loved.shuffled(java.util.Random(seed)).take(25) +
            fresh.shuffled(java.util.Random(seed + 1)).take(25)).distinctBy { it.id }
    }
    private fun playCounts(): Map<String, Int> {
        val out = HashMap<String, Int>()
        try {
            val o = JSONObject(prefs.getString("stats", "{}") ?: "{}")
            val songs = o.optJSONObject("songs") ?: JSONObject()
            val keys = songs.keys(); while (keys.hasNext()) { val k = keys.next()
                out[k] = songs.optJSONObject(k)?.optInt("p") ?: 0 }
        } catch (e: Throwable) {}
        return out
    }
    private fun topChartSongs(likedSnap: Set<String> = liked.toSet()): List<Song> {
        val counts = playCounts()
        val pool = visibleSongSingles().filter { fullSong(it) }
        val played = pool.filter { (counts[it.id] ?: 0) > 0 }
            .sortedByDescending { counts[it.id] }
        val loved = pool.filter { likedSnap.contains(it.id) }
        val fresh = pool.byNew({ it.newTs }, { it.isNewTagged })
        return (played + loved + fresh).distinctBy { it.id }.take(50)
    }
    private fun mixCard(l: LinearLayout, title: String, sub: String, songs: List<Song>, desc: String,
                        onTap: (() -> Unit)? = null) {
        val card = LinearLayout(this); card.orientation = LinearLayout.VERTICAL
        val w = shelfCardW()
        card.layoutParams = LinearLayout.LayoutParams(dp(w), -2).apply { rightMargin = dp(DS.GAP) }
        val art = fourCover(songs, w, title); card.addView(art)
        cardTexts(card, title, sub)
        card.contentDescription = desc
        card.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        card.safeClick {
            if (onTap != null) onTap()
            else if (songs.isNotEmpty()) { val full = songs.filter { fullSong(it) }; playQueue(full.ifEmpty { songs }, 0); openPlayer() }
            else toast("No songs here yet.") }
        l.addView(card)
    }
    // Mixes are computed once per catalog/day/likes state, not on
    // every Home/Explore rebuild: dailyMix+topCharts+6 mood filters
    // each scan/sort thousands of songs on the main thread, and a
    // rebuild queued behind that work eats the listener's tap.
    private var mixCacheKey: String? = null
    private var mixCache: List<Pair<String, List<Song>>> = emptyList()
    private val mixLock = Any()
    private fun mixKey(likedSnap: Set<String>, followedSnap: Set<String>,
                       historySnap: List<String>,
                       dislikedSnap: Set<String>) =
        "${Catalog.songs.size}|${java.time.LocalDate.now()}|" +
            "${likedSnap.size}|${followedSnap.size}|" +
            "${historySnap.size}|${dislikedSnap.size}"
    // Synchronized: Home and Explore can both queue a computation,
    // and the unsynchronized cache fields raced each other.
    private fun madeForYouMixes(
            likedSnap: Set<String> = liked.toSet(),
            followedSnap: Set<String> = followed.toSet(),
            historySnap: List<String> = history.toList(),
            dislikedSnap: Set<String> = disliked.toSet()
    ): List<Pair<String, List<Song>>> = synchronized(mixLock) {
        val key = mixKey(likedSnap, followedSnap, historySnap, dislikedSnap)
        if (key == mixCacheKey && mixCache.isNotEmpty()) return mixCache
        val mixes = listOf(
            "Daily Mix" to dailyMix(likedSnap, followedSnap, historySnap, dislikedSnap),
            "Top Charts" to topChartSongs(likedSnap)) +
            moods.map { it.second + " mix" to moodSongs(it.first, dislikedSnap) }
        mixCacheKey = key; mixCache = mixes
        mixes
    }
    private fun madeForYou(l: LinearLayout) {
        // Mix computation scans/sorts the catalog several times; it
        // runs off the main thread, never blocking the tap that
        // opened Home/Explore. But the shelf itself -- section and
        // Daily Mix card included -- is on the page from the first
        // frame: the old empty holder meant a slow/dropped/failed
        // computation left no Daily Mix card in Explore at all
        // (run 52967103868), and a shelf inserting late landed
        // above wherever the listener had already scrolled.
        val gen = pageGen
        val holder = LinearLayout(this); holder.orientation = LinearLayout.VERTICAL
        l.addView(holder)
        // Snapshots taken here, on the main thread that owns them.
        val likedSnap = liked.toSet(); val followedSnap = followed.toSet()
        val historySnap = history.toList(); val dislikedSnap = disliked.toSet()
        fun buildShelf(mixes: List<Pair<String, List<Song>>>?) {
            holder.removeAllViews()
            section(holder, "Made for you", "Daily mix, mood mixes and top charts")
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
            row.setPadding(dp(DS.PAGE), 0, dp(4), dp(4))
            val hs = HorizontalScrollView(this); hs.isHorizontalScrollBarEnabled = false
            hs.overScrollMode = View.OVER_SCROLL_NEVER
            if (mixes != null && mixes.size >= 2) {
                warmSongs(mixes[0].second.take(3)); mixCard(row, "Daily Mix", "Made for you • Updated every day", mixes[0].second, "Daily Mix")
                mixCard(row, "Top Charts", "Most played and loved", mixes[1].second, "Top Charts")
                moods.forEachIndexed { i, m -> mixCard(row, m.second, "Mood mix • Updated every day", mixes[i + 2].second, "Mood mix: ${m.second}") }
            } else {
                // Placeholder cards, same size/titles: tapping one
                // computes its mix and plays it, so the card is
                // real even before the shelf fills in.
                fun computeAndPlay(index: Int) {
                    exec.execute {
                        val m = try { madeForYouMixes(likedSnap, followedSnap, historySnap, dislikedSnap) }
                            catch (e: Throwable) { emptyList() }
                        ui.post {
                            val raw = m.getOrNull(index)?.second.orEmpty()
                            val songs = raw.filter { fullSong(it) }.ifEmpty { raw }
                            if (songs.isNotEmpty()) { playQueue(songs, 0); openPlayer() }
                            else toast("No songs here yet.") } }
                }
                mixCard(row, "Daily Mix", "Made for you • Updated every day",
                    emptyList(), "Daily Mix") { computeAndPlay(0) }
                mixCard(row, "Top Charts", "Most played and loved",
                    emptyList(), "Top Charts") { computeAndPlay(1) }
            }
            hs.addView(row); holder.addView(hs)
        }
        val cached = synchronized(mixLock) { mixCache }
        val cachedKey = synchronized(mixLock) { mixCacheKey }
        if (cached.isNotEmpty()) {
            // Show the cached shelf at once, even if history/likes
            // changed since: recomputing on the main thread here
            // (the old path) blocked the Explore build itself.
            // Refresh the cache in the background for the next page;
            // never rebuild the shelf under the listener's finger.
            buildShelf(cached)
            if (cachedKey != mixKey(likedSnap, followedSnap, historySnap, dislikedSnap))
                exec.execute { try {
                    madeForYouMixes(likedSnap, followedSnap, historySnap, dislikedSnap)
                } catch (e: Throwable) {} }
        } else {
            buildShelf(null)
            fun compute(attempt: Int) {
                exec.execute {
                    val mixes = try {
                        madeForYouMixes(likedSnap, followedSnap, historySnap, dislikedSnap)
                    } catch (e: Throwable) { emptyList() }
                    ui.post {
                        if (mixes.size >= 2) {
                            if (gen == pageGen && holder.isAttachedToWindow)
                                buildShelf(mixes)
                        } else if (attempt < 2 && gen == pageGen) {
                            // One retry: a failed computation must
                            // not leave placeholder cards forever.
                            ui.postDelayed({ if (gen == pageGen) compute(attempt + 1) }, 2000)
                        } } }
            }
            compute(1)
        }
    }
    private fun showTopCharts() { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Top Charts", "Your most played, liked and newest songs")
        val songs = topChartSongs(); val counts = playCounts()
        playShuffleRow(l, songs)
        songs.forEachIndexed { i, s ->
            val plays = counts[s.id] ?: 0
            l.addView(songRow(s, songs, "#${i + 1} • ${s.artist}" + if (plays > 0) " • $plays plays" else ""))
        }
        section(l, "Top artists")
        shelf(l, Catalog.artists().take(14).map { artistCard(it) })
        section(l, "Top albums")
        shelf(l, Catalog.albums().take(12).map { albumCard(it) })
    } }
    private fun showMoodMixes() { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Mood mixes", "Made for you • Updated every day")
        val daily = dailyMix()
        section(l, "Daily Mix"); playShuffleRow(l, daily)
        daily.take(10).forEach { l.addView(songRow(it, daily)) }
        moods.forEach { m ->
            val songs = moodSongs(m.first)
            section(l, m.second, "${songs.size} songs")
            songs.take(5).forEach { l.addView(songRow(it, songs)) }
            val all = tv("Play ${m.second} mix", DS.T_TITLE, Color.WHITE, true)
            all.setPadding(dp(DS.PAGE), dp(8), dp(DS.PAGE), dp(8)); all.contentDescription = "Play ${m.second} mix"
            all.safeClick {
                exec.execute { val ids = api.mixIds(m.first)
                    val remote = ids?.mapNotNull { Catalog.byId[it] }?.filter { fullSong(it) }.orEmpty()
                    ui.post { playQueue(if (remote.size >= 10) remote else songs, 0); openPlayer() } }
            }; l.addView(all)
        }
    } }

    // ---- Notifications (derived on read; server list when live) ----
    private data class Notif(val key: String, val title: String, val sub: String,
                             val at: Long, val song: Song?, val album: Album?, val artist: String?)
    private fun derivedNotifs(): List<Notif> {
        val out = mutableListOf<Notif>()
        val cutoff = System.currentTimeMillis() - 30L * 24 * 3600 * 1000
        if (prefBool("notifAlbums", true)) {
            Catalog.albums().filter { it.recent > cutoff }.take(20).forEach { a ->
                out.add(Notif("album:" + a.key, "New album: ${a.name}", a.artist, a.recent, a.list.firstOrNull(), a, a.artist)) }
        }
        if (prefBool("notifFollowed", true) && followed.isNotEmpty()) {
            visibleSingles().filter { followed.contains(it.artist) && it.newTs > cutoff }
                .groupBy { it.artist }.forEach { (artist, songs) ->
                    val newest = songs.maxByOrNull { it.newTs }!!
                    out.add(Notif("singer:$artist:" + newest.newTs / 86400000, "New from $artist",
                        "${songs.size} new songs", newest.newTs, newest, null, artist)) }
        }
        Catalog.weddings().take(5).forEach { w ->
            val at = w.recent
            if (at > cutoff) out.add(Notif("wedding:" + w.key, "New wedding", w.name, at, w.list.firstOrNull(), null, w.artist))
        }
        return out.sortedByDescending { it.at }.take(50)
    }
    private fun unreadNotifs(): Int {
        val seen = prefs.getLong("notifSeenAt", 0L)
        return derivedNotifs().count { it.at > seen }
    }
    private fun showNotifications() {
        pushBack(); closeOverlays()
        // Render the derived list at once: the server list is not
        // merged in yet, so waiting on it only left a skeleton up
        // for as long as the request took (run24 marker never came).
        exec.execute { try { api.notifications() } catch (e: Throwable) {} }
        page { l ->
                backHeader(l, "Notifications", "New albums and singers you follow")
                val items = derivedNotifs()
                val seen = prefs.getLong("notifSeenAt", 0L)
                val mark = tv("Mark all as read", DS.T_TITLE, Color.WHITE, true)
                mark.setPadding(dp(DS.PAGE), dp(10), dp(DS.PAGE), dp(6)); mark.contentDescription = "Mark all as read"
                mark.safeClick { prefs.edit().putLong("notifSeenAt", System.currentTimeMillis()).apply()
                    exec.execute { api.postJson("/api/notifications/read", JSONObject().put("all", true)) }
                    showNotifications() }
                l.addView(mark)
                if (items.isEmpty()) l.addView(emptyState(Icon.BELL, "Nothing new yet",
                    "New albums and songs from singers you follow will appear here."))
                val todayStart = java.time.LocalDate.now().atStartOfDay(java.time.ZoneId.systemDefault())
                    .toInstant().toEpochMilli()
                var lastGroup = ""
                items.forEach { n ->
                    val group = if (n.at >= todayStart) "Today" else "Earlier"
                    if (group != lastGroup) { lastGroup = group; section(l, group) }
                    val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
                    row.gravity = Gravity.CENTER_VERTICAL; row.layoutDirection = View.LAYOUT_DIRECTION_LTR
                    row.setPadding(dp(DS.PAGE), dp(7), dp(DS.PAGE), dp(7)); row.minimumHeight = dp(68)
                    row.addView(img(n.song?.coverUrl, DS.THUMB, DS.THUMB, DS.R_THUMB, n.title, Icon.BELL))
                    val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL
                    texts.setPadding(dp(12), 0, dp(8), 0)
                    texts.addView(tv(n.title, DS.T_TITLE, Color.WHITE, n.at > seen, 2))
                    texts.addView(tv(n.sub, DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
                    row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
                    if (n.at > seen) { val dot = View(this); dot.background = bg(RED, 5)
                        dot.layoutParams = LinearLayout.LayoutParams(dp(10), dp(10)); row.addView(dot) }
                    row.foreground = ripple(); row.contentDescription = "Notification: ${n.title}"
                    row.safeClick {
                        when {
                            n.album != null -> showAlbum(n.album)
                            n.song != null -> { playSong(kidsFilter(Catalog.playable()).filter { sameKind(n.song, it) }, n.song); openPlayer() }
                        }
                    }
                    l.addView(row)
                }
                l.addView(tv("Only singers you follow get new-song alerts. Follow a singer on their page.",
                    DS.T_SUB, MUT, false, 2).apply { setPadding(dp(DS.PAGE), dp(16), dp(DS.PAGE), 0) })
        }
    }

    // ---- Follow ----
    private fun followRow(l: LinearLayout, a: Artist) {
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.setPadding(dp(DS.PAGE), dp(12), dp(DS.PAGE), dp(4))
        val following = followed.contains(a.name)
        val btn = LinearLayout(this); btn.orientation = LinearLayout.HORIZONTAL; btn.gravity = Gravity.CENTER
        btn.background = bg(if (following) Color.WHITE else RED, DS.R_PILL)
        btn.setPadding(dp(20), 0, dp(20), 0)
        btn.layoutParams = LinearLayout.LayoutParams(-2, dp(46))
        btn.addView(IconView(this, if (following) Icon.CHECK else Icon.PLUS,
            if (following) Color.BLACK else Color.WHITE, 19))
        btn.addView(tv(if (following) "  Following" else "  Follow", 15f,
            if (following) Color.BLACK else Color.WHITE, true))
        btn.contentDescription = if (following) "Following ${a.name}" else "Follow ${a.name}"
        btn.isSelected = following
        btn.safeClick {
            if (followed.contains(a.name)) followed.remove(a.name) else followed.add(a.name)
            saveSet("followed", followed); sync(); currentPage?.invoke()
        }
        row.addView(btn)
        val bell = iconBtn(Icon.BELL, 24, if (following) RED else MUT,
            desc = if (following) "New music alerts on for ${a.name}" else "New music alerts off for ${a.name}") {
            if (!followed.contains(a.name)) { followed.add(a.name); saveSet("followed", followed); sync() }
            toast("New music alerts are on for ${a.name}"); currentPage?.invoke()
        }
        row.addView(bell)
        row.addView(tv(if (following) "New music alerts are on" else "Follow for new music alerts",
            DS.T_SUB, MUT).apply { setPadding(dp(4), 0, 0, 0) })
        l.addView(row)
    }

    // ---- Sleep timer / share clip / ringtone ----
    private fun sleepLabel(): String = when {
        sleepEndOfSong -> "End of this song"
        sleepAtMs > System.currentTimeMillis() ->
            "${((sleepAtMs - System.currentTimeMillis()) / 60000).coerceAtLeast(1)} minutes left"
        else -> "Off"
    }
    private fun showSleepTimer() = sheet("Sleep timer") { body, close ->
        body.addView(tv("Music gets quieter, then stops by itself. Now: ${sleepLabel()}",
            DS.T_SUB, MUT, false, 2).apply { setPadding(0, 0, 0, dp(8)) })
        listOf(5, 10, 15, 30, 45, 60).forEach { mins ->
            sheetItem(body, Icon.MOON, if (mins == 60) "1 hour" else "$mins minutes", null, close) {
                sleepAtMs = System.currentTimeMillis() + mins * 60000L; sleepEndOfSong = false
                prefs.edit().putLong("sleepAtMs", sleepAtMs).putInt("sleepDefault", mins).apply()
                toast("Sleep timer: $mins minutes")
            }
        }
        sheetItem(body, Icon.MUSIC, "End of this song", null, close) {
            sleepEndOfSong = true; sleepAtMs = 0L; toast("Music will stop at the end of this song") }
        sheetItem(body, Icon.CLOSE, "Turn off timer", null, close) {
            sleepAtMs = 0L; sleepEndOfSong = false
            prefs.edit().remove("sleepAtMs").apply(); controller?.volume = 1f; toast("Sleep timer off") }
    }
    private fun checkSleepAndClip() {
        val c = controller ?: return
        if (sleepAtMs > 0) {
            val left = sleepAtMs - System.currentTimeMillis()
            if (left <= 0) { userPaused = true; c.pause(); c.volume = 1f; sleepAtMs = 0L
                refreshPlayer(); ui.post { refreshMini() }
                prefs.edit().remove("sleepAtMs").apply(); toast("Sleep timer finished") }
            else if (left < 10000) c.volume = (left / 10000f).coerceIn(0.05f, 1f)
        }
        if (clipEndSec > 0 && c.currentPosition >= clipEndSec * 1000L) {
            if (clipLoop) c.seekTo(maxOf(0L, (clipEndSec - 30) * 1000L))
            else { userPaused = true; c.pause(); clipEndSec = -1
                refreshPlayer(); ui.post { refreshMini() }
                toast("Clip finished — tap Play for the full song") }
        }
    }
    private fun showShareClip(s: Song, ringtone: Boolean = false) {
        val durSec = ((controller?.duration?.takeIf { it > 0 } ?: (s.duration ?: 240) * 1000) / 1000).toInt().coerceAtLeast(40)
        var start = ((controller?.currentPosition ?: 0) / 1000).toInt().coerceIn(0, durSec - 10)
        var len = if (ringtone) 20 else 30
        sheet(if (ringtone) "Ringtone maker" else "Share clip") { body, close ->
            body.addView(tv(cleanTitle(s.title) + " • " + s.artist, DS.T_TITLE, Color.WHITE, true))
            val rangeLabel = tv("", DS.T_SUB, MUT)
            fun refreshLabel() { rangeLabel.text = "Clip ${fmtMs(start * 1000L)}–${fmtMs((start + len) * 1000L)} ($len seconds)" }
            rangeLabel.setPadding(0, dp(6), 0, dp(10)); body.addView(rangeLabel); refreshLabel()
            body.addView(tv("Start", DS.T_SUB, MUT, true))
            val startBar = SeekBar(this); startBar.max = (durSec - 10).coerceAtLeast(1); startBar.progress = start
            startBar.contentDescription = "Clip start"
            startBar.progressTintList = android.content.res.ColorStateList.valueOf(RED)
            startBar.thumbTintList = android.content.res.ColorStateList.valueOf(RED)
            startBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, p: Int, u: Boolean) { start = p; refreshLabel() }
                override fun onStartTrackingTouch(sb: SeekBar?) {}
                override fun onStopTrackingTouch(sb: SeekBar?) {}
            }); body.addView(startBar)
            body.addView(tv("Length", DS.T_SUB, MUT, true).apply { setPadding(0, dp(10), 0, 0) })
            val lenBar = SeekBar(this); lenBar.max = if (ringtone) 30 else 90; lenBar.progress = len
            lenBar.contentDescription = "Clip length"
            lenBar.progressTintList = android.content.res.ColorStateList.valueOf(RED)
            lenBar.thumbTintList = android.content.res.ColorStateList.valueOf(RED)
            lenBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, p: Int, u: Boolean) { len = p.coerceAtLeast(5); refreshLabel() }
                override fun onStartTrackingTouch(sb: SeekBar?) {}
                override fun onStopTrackingTouch(sb: SeekBar?) {}
            }); body.addView(lenBar)
            val preview = bigButton("Play preview", CHIP, Color.WHITE) {
                playSong(listOf(s), s)
                ui.postDelayed({ controller?.seekTo(start * 1000L); clipEndSec = start + len; clipLoop = false }, 600)
            }
            preview.contentDescription = "Play preview"; body.addView(preview)
            if (ringtone) {
                var fadeIn = true; var fadeOut = true
                body.addView(tv("Fade in and fade out are on for a smooth ringtone.",
                    DS.T_SUB, MUT, false, 2).apply { setPadding(0, dp(10), 0, 0) })
                val save = bigButton("Save as ringtone", RED, Color.WHITE) {
                    close(); makeRingtone(s, start, start + len)
                }
                save.contentDescription = "Save as ringtone"; body.addView(save)
                sheetItem(body, Icon.SHARE, "Share file", "Send the ringtone file", close) {
                    makeRingtone(s, start, start + len, shareOnly = true) }
            } else {
                val send = bigButton("Share clip link", RED, Color.WHITE) {
                    val url = "$BASE/?song=" + android.net.Uri.encode(s.id) + "&t=$start&e=${start + len}"
                    close(); shareText("${cleanTitle(s.title)} — ${s.artist} (clip ${fmtMs(start * 1000L)}–${fmtMs((start + len) * 1000L)})\n$url",
                        "Share clip")
                }
                send.contentDescription = "Share clip link"; body.addView(send)
                sheetItem(body, Icon.CLOCK, "Copy link", null, close) {
                    val url = "$BASE/?song=" + android.net.Uri.encode(s.id) + "&t=$start&e=${start + len}"
                    val cm = getSystemService(android.content.ClipboardManager::class.java)
                    cm?.setPrimaryClip(android.content.ClipData.newPlainText("YidMusic clip", url))
                    toast("Clip link copied") }
            }
        }
    }
    private fun makeRingtone(s: Song, start: Int, end: Int, shareOnly: Boolean = false) {
        toast("Making ringtone…")
        exec.execute {
            try {
                val src = if (Downloads.has(this, s.id)) Downloads.file(this, s.id) else {
                    val tmp = File(cacheDir, "ringtone-src-${s.id.hashCode()}.media")
                    api.client.newCall(Request.Builder().url(s.streamUrl).build()).execute().use { r ->
                        if (!r.isSuccessful) throw Exception("HTTP ${r.code}")
                        tmp.outputStream().use { out -> r.body!!.byteStream().copyTo(out) } }
                    tmp
                }
                if (shareOnly) {
                    val uri = FileProvider.getUriForFile(this, "com.yidmusic.app.files", src)
                    ui.post {
                        val i = Intent(Intent.ACTION_SEND).setType("audio/*")
                            .putExtra(Intent.EXTRA_STREAM, uri)
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        try { startActivity(Intent.createChooser(i, "Share ringtone")) }
                        catch (e: Throwable) { toast("Sharing is not available on this phone.") }
                    }
                } else {
                    val msg = RingtoneMaker.make(this, src, start, end, cleanTitle(s.title), true)
                    toast(msg)
                }
            } catch (e: Throwable) { toast("Could not make the ringtone. Try again.") }
        }
    }

    // ---- Car mode ----
    private fun showCarMode() {
        val s = currentSong() ?: visibleSongSingles().firstOrNull() ?: run { toast("No songs yet."); return }
        if (currentSong() == null) playQueue(visibleSongSingles(), 0)
        val overlay = FrameLayout(this); overlay.setBackgroundColor(BG); overlay.tag = "overlay"
        overlay.layoutDirection = View.LAYOUT_DIRECTION_LTR
        overlay.contentDescription = "Car mode"
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL; l.gravity = Gravity.CENTER_HORIZONTAL
        l.setPadding(dp(24), dp(16), dp(24), dp(24))
        val top = LinearLayout(this); top.orientation = LinearLayout.HORIZONTAL; top.gravity = Gravity.CENTER_VERTICAL
        top.addView(tv("Car mode", 20f, Color.WHITE, true), LinearLayout.LayoutParams(0, -2, 1f))
        val exit = tv("Exit", 16f, Color.WHITE, true); exit.background = bg(CHIP, DS.R_PILL)
        exit.setPadding(dp(20), dp(10), dp(20), dp(10)); exit.contentDescription = "Exit car mode"
        exit.safeClick { window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON); root.removeView(overlay) }
        top.addView(exit); l.addView(top, LinearLayout.LayoutParams(-1, -2))
        l.addView(tv("Set up before driving.", DS.T_SUB, MUT).apply { setPadding(0, dp(6), 0, dp(14)) })
        val artSize = minOf(screenDp() - 96, 320)
        val art = img(s.coverUrl, artSize, artSize, 16, s.title)
        art.layoutParams = LinearLayout.LayoutParams(dp(artSize), dp(artSize))
        l.addView(art)
        l.addView(tv(cleanTitle(s.title), 24f, Color.WHITE, true, 2).apply {
            gravity = Gravity.CENTER; setPadding(0, dp(20), 0, 0) })
        l.addView(tv(s.artist, 17f, MUT).apply { gravity = Gravity.CENTER; setPadding(0, dp(6), 0, 0) })
        val controls = LinearLayout(this); controls.orientation = LinearLayout.HORIZONTAL
        controls.gravity = Gravity.CENTER; controls.setPadding(0, dp(26), 0, dp(10))
        fun big(icon: Icon, desc: String, primary: Boolean = false, click: () -> Unit): FrameLayout {
            val b = FrameLayout(this); b.background = bg(if (primary) Color.WHITE else CHIP, 44)
            b.layoutParams = LinearLayout.LayoutParams(dp(if (primary) 96 else 80), dp(if (primary) 96 else 80))
                .apply { leftMargin = dp(10); rightMargin = dp(10) }
            b.addView(IconView(this, icon, if (primary) Color.BLACK else Color.WHITE, if (primary) 44 else 36),
                FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
            b.contentDescription = desc; b.safeClick { click() }; return b
        }
        controls.addView(big(Icon.PREV, "Previous song") { seekPrevSong() })
        controls.addView(big(if (controller?.isPlaying == true) Icon.PAUSE else Icon.PLAY,
            if (controller?.isPlaying == true) "Pause" else "Play", true) {
            togglePlayback()
            ui.postDelayed({ root.removeView(overlay); showCarMode() }, 250) })
        controls.addView(big(Icon.NEXT, "Next song") { seekNextSong() })
        l.addView(controls)
        val row2 = LinearLayout(this); row2.orientation = LinearLayout.HORIZONTAL; row2.gravity = Gravity.CENTER
        fun small(icon: Icon, label: String, click: () -> Unit) {
            val b = LinearLayout(this); b.orientation = LinearLayout.VERTICAL; b.gravity = Gravity.CENTER_HORIZONTAL
            b.setPadding(dp(14), dp(10), dp(14), dp(10))
            b.addView(IconView(this, icon, Color.WHITE, 28))
            b.addView(tv(label, DS.T_SUB, Color.WHITE, true).apply { gravity = Gravity.CENTER; setPadding(0, dp(6), 0, 0) })
            b.contentDescription = label; b.safeClick { click() }; row2.addView(b)
        }
        small(Icon.HEART, "Like") { liked.add(s.id); sync(); toast("Liked") }
        small(Icon.RADIO, "Radio") { root.removeView(overlay); startRadio(s) }
        small(Icon.MIC, "Voice search") { root.removeView(overlay); voiceSearch { q -> showSearchWith(q) } }
        small(Icon.LIST, "Playlists") { root.removeView(overlay); showTab("library") }
        l.addView(row2)
        overlay.addView(l, FrameLayout.LayoutParams(-1, -1))
        root.addView(overlay, FrameLayout.LayoutParams(-1, -1))
    }

    // ---- Voice search ----
    private fun voiceSearch(done: (String) -> Unit) {
        voiceCallback = done
        try {
            val i = Intent(android.speech.RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(android.speech.RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                    android.speech.RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(android.speech.RecognizerIntent.EXTRA_PROMPT, "Say a song or singer")
            @Suppress("DEPRECATION") startActivityForResult(i, 4711)
        } catch (e: Throwable) { toast("Voice search is not available on this phone.") }
    }
    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 4711) {
            val text = data?.getStringArrayListExtra(android.speech.RecognizerIntent.EXTRA_RESULTS)
                ?.firstOrNull().orEmpty()
            if (text.isNotBlank()) voiceCallback?.invoke(text) else toast("Did not hear that. Try again.")
            voiceCallback = null
        }
    }
    private fun showSearchWith(q: String) { showSearch(); ui.postDelayed({
        val input = findSearchInput(root); input?.setText(q); input?.setSelection(q.length)
    }, 350) }
    private fun findSearchInput(v: View): EditText? {
        if (v is EditText && v.contentDescription?.toString()?.startsWith("Search songs") == true) return v
        if (v is ViewGroup) for (i in 0 until v.childCount) findSearchInput(v.getChildAt(i))?.let { return it }
        return null
    }

    // ---- Kids mode ----
    private fun showKidsHome() { page { l ->
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.setPadding(dp(DS.PAGE), dp(10), dp(DS.PAGE), dp(4))
        row.addView(tv("Kids", 26f, Color.WHITE, true), LinearLayout.LayoutParams(0, -2, 1f))
        row.addView(iconBtn(Icon.LOCK, 24, desc = "Parent PIN to exit Kids mode") { exitKids() })
        l.addView(row)
        l.addView(tv("Sing along", DS.T_SUB, MUT).apply { setPadding(dp(DS.PAGE), 0, dp(DS.PAGE), dp(8)) })
        chipsRow(l, listOf("Songs", "Sing along", "Stories", "Weddings"), "Songs") { showKidsHome() }
        val songs = visibleSongSingles()
        if (songs.isEmpty()) {
            l.addView(emptyState(Icon.SMILE, "No kids songs yet",
                "Kids songs will appear here when they are marked for kids."))
            val exit = bigButton("Exit Kids mode", CHIP, Color.WHITE) { exitKids() }
            exit.layoutParams = LinearLayout.LayoutParams(-1, dp(50)).apply {
                setMargins(dp(DS.PAGE), dp(8), dp(DS.PAGE), 0) }
            exit.contentDescription = "Exit Kids mode"; l.addView(exit)
        } else {
            section(l, "Play again")
            shelf(l, songs.take(12).map { songCard(it) })
            section(l, "Songs")
            songs.take(30).forEach { l.addView(songRow(it, songs)) }
        }
    } }
    private fun setKidsMode(on: Boolean) {
        if (on) { setPrefBool("kidsMode", true); toast("Kids mode on"); showTab("home") }
        else exitKids()
    }
    private fun exitKids() {
        val pinHash = prefs.getString("parentPinHash", null)
        if (pinHash == null) {
            setPrefBool("kidsMode", false)
            if (profiles.firstOrNull { it.id == currentProfileId }?.kind == "kid") switchProfile("main", force = true)
            toast("Kids mode off"); showTab("home"); return
        }
        textDialog("Parent PIN", "Enter parent PIN", numeric = true, okLabel = "Exit Kids mode") { pin ->
            if (sha256(pin) == pinHash) {
                setPrefBool("kidsMode", false)
                if (profiles.firstOrNull { it.id == currentProfileId }?.kind == "kid") switchProfile("main", force = true)
                toast("Kids mode off"); showTab("home")
            } else toast("Wrong PIN. Try again.")
        }
    }
    private fun setParentPin() {
        textDialog("Parent PIN to exit", "New 4-digit PIN", numeric = true) { pin ->
            if (pin.length < 4) { toast("Use at least 4 numbers."); return@textDialog }
            prefs.edit().putString("parentPinHash", sha256(pin)).apply()
            toast("Parent PIN saved"); currentPage?.invoke()
        }
    }

    // ---- Family profiles / year stats / smart downloads / EQ / premium ----
    private fun profileSnapshot(): JSONObject = JSONObject()
        .put("liked", JSONArray(liked)).put("disliked", JSONArray(disliked))
        .put("saved", JSONArray(saved)).put("followed", JSONArray(followed))
        .put("history", JSONArray(history.take(200)))
        .put("playlists", JSONArray().also { a -> playlists.forEach { a.put(it.toJson()) } })
    private fun applySnapshot(o: JSONObject?) {
        if (o == null) { liked = mutableSetOf(); disliked = mutableSetOf(); saved = mutableSetOf()
            followed = mutableSetOf(); history = mutableListOf(); playlists = mutableListOf(); return }
        fun arr(k: String) = o.optJSONArray(k)?.let { a -> (0 until a.length()).map { a.optString(it) }.toMutableSet() }
        liked = arr("liked") ?: mutableSetOf(); disliked = arr("disliked") ?: mutableSetOf()
        saved = arr("saved") ?: mutableSetOf(); followed = arr("followed") ?: mutableSetOf()
        history = (arr("history") ?: mutableSetOf()).toMutableList()
        playlists = mutableListOf()
        o.optJSONArray("playlists")?.let { a -> for (i in 0 until a.length()) playlists.add(Playlist.fromJson(a.getJSONObject(i))) }
    }
    private fun switchProfile(id: String, force: Boolean = false) {
        val target = profiles.firstOrNull { it.id == id } ?: return
        val leavingKid = profiles.firstOrNull { it.id == currentProfileId }?.kind == "kid" && target.kind != "kid"
        val pinHash = prefs.getString("parentPinHash", null)
        if (leavingKid && pinHash != null && !force) {
            textDialog("Parent PIN", "Enter parent PIN", numeric = true, okLabel = "Switch") { pin ->
                if (sha256(pin) == pinHash) switchProfile(id, force = true) else toast("Wrong PIN. Try again.") }
            return
        }
        prefs.edit().putString("profileData_$currentProfileId", profileSnapshot().toString()).apply()
        currentProfileId = id; saveProfiles()
        val snap = prefs.getString("profileData_$id", null)
        applySnapshot(snap?.let { try { JSONObject(it) } catch (e: Throwable) { null } })
        savePlaylists(); saveSet("followed", followed); sync()
        toast("Now using ${target.name}")
        showTab("home")
    }
    private fun showFamily() { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Family profiles", "Everyone gets their own liked music and playlists")
        profiles.forEach { p ->
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.setPadding(dp(DS.PAGE), dp(10), dp(DS.PAGE), dp(10)); row.minimumHeight = dp(72)
            val av = FrameLayout(this); av.background = bg(if (p.kind == "kid") RED else Color.parseColor("#7B61FF"), 28)
            av.layoutParams = LinearLayout.LayoutParams(dp(56), dp(56))
            av.addView(IconView(this, if (p.kind == "kid") Icon.SMILE else Icon.PERSON, Color.WHITE, 28),
                FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
            row.addView(av)
            val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(14), 0, dp(8), 0)
            texts.addView(tv(p.name + if (p.id == currentProfileId) " • Using now" else "", DS.T_TITLE, Color.WHITE, p.id == currentProfileId))
            texts.addView(tv(if (p.kind == "kid") "Kids profile • Kids mode" else "Parent profile",
                DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
            row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
            if (p.id != currentProfileId) row.addView(tv("Switch", DS.T_BODY, Color.WHITE, true).apply {
                background = bg(CHIP, DS.R_PILL); setPadding(dp(16), dp(9), dp(16), dp(9)) })
            row.foreground = ripple(); row.contentDescription = "Profile: ${p.name}"
            row.safeClick { if (p.id != currentProfileId) switchProfile(p.id) }
            l.addView(row)
        }
        val add = bigButton("Add family profile", Color.WHITE, Color.BLACK) {
            if (profiles.size >= 6) { toast("Up to 6 profiles."); return@bigButton }
            sheet("Add family profile") { body, close ->
                sheetItem(body, Icon.PERSON, "Parent profile", "Full music", close) {
                    textDialog("Parent profile", "Name") { n -> if (n.isNotBlank()) {
                        profiles.add(Profile("pf" + System.currentTimeMillis().toString(36), n, "parent"))
                        saveProfiles(); showFamily() } } }
                sheetItem(body, Icon.SMILE, "Kids profile", "Kids songs only, parent PIN to exit", close) {
                    textDialog("Kids profile", "Child's name") { n -> if (n.isNotBlank()) {
                        profiles.add(Profile("pf" + System.currentTimeMillis().toString(36), n, "kid"))
                        saveProfiles(); showFamily() } } }
            }
        }
        add.layoutParams = LinearLayout.LayoutParams(-1, dp(50)).apply { setMargins(dp(DS.PAGE), dp(16), dp(DS.PAGE), 0) }
        add.contentDescription = "Add family profile"; l.addView(add)
        l.addView(tv("One account for the family. Each profile keeps its own liked music, playlists, followed singers and history on this phone.",
            DS.T_SUB, MUT, false, 3).apply { setPadding(dp(DS.PAGE), dp(16), dp(DS.PAGE), 0) })
    } }
    private fun recordStats() {
        val now = System.currentTimeMillis()
        // At most every 4s: this parses the whole stats JSON, and it
        // ran on every 500ms player tick + 1s mini tick on the main
        // thread, competing with starts and taps.
        if (statsLastTick > 0 && now - statsLastTick < 4000) return
        val s = currentSong(); val playing = controller?.isPlaying == true
        if (s != null && playing && statsLastTick > 0) {
            val delta = ((now - statsLastTick) / 1000).coerceIn(0, 5)
            if (delta > 0 && !prefBool("pauseHistory", false)) {
                try {
                    val o = JSONObject(prefs.getString("stats", "{}") ?: "{}")
                    val songs = o.optJSONObject("songs") ?: JSONObject().also { o.put("songs", it) }
                    val e = songs.optJSONObject(s.id) ?: JSONObject().also { songs.put(s.id, it) }
                    e.put("s", e.optLong("s") + delta)
                    val month = java.time.LocalDate.now().toString().take(7)
                    val m = e.optJSONObject("m") ?: JSONObject().also { e.put("m", it) }
                    m.put(month, m.optLong(month) + delta)
                    if (e.optLong("s") >= 30 && e.optInt("counted") == 0) {
                        e.put("p", e.optInt("p") + 1); e.put("counted", 1) }
                    o.put("totalSec", o.optLong("totalSec") + delta)
                    if (now - statsSaveAt > 10000) { statsSaveAt = now
                        prefs.edit().putString("stats", o.toString()).apply() }
                } catch (e: Throwable) {}
            }
        }
        statsLastTick = now
    }
    private fun showYear() { pushBack(); closeOverlays(); page { l ->
        val year = java.time.LocalDate.now().year
        backHeader(l, "Your year in music", "$year")
        val o = try { JSONObject(prefs.getString("stats", "{}") ?: "{}") } catch (e: Throwable) { JSONObject() }
        val totalMin = o.optLong("totalSec") / 60
        val counts = playCounts()
        val topSongs = counts.entries.sortedByDescending { it.value }
            .mapNotNull { Catalog.byId[it.key] }.take(10)
        val topArtist = topSongs.groupBy { it.artist }.maxByOrNull { it.value.size }?.key
        fun statRow(cards: List<Pair<String, String>>) {
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
            row.setPadding(dp(DS.PAGE), dp(6), dp(DS.PAGE), dp(6))
            cards.forEach { (v, label) ->
                val card = LinearLayout(this); card.orientation = LinearLayout.VERTICAL
                card.background = bg(CARD, 14); card.setPadding(dp(16), dp(14), dp(16), dp(14))
                card.layoutParams = LinearLayout.LayoutParams(0, -2, 1f).apply { rightMargin = dp(10) }
                card.addView(tv(v, 24f, Color.WHITE, true))
                card.addView(tv(label, DS.T_SUB, MUT).apply { setPadding(0, dp(4), 0, 0) })
                row.addView(card)
            }
            l.addView(row)
        }
        statRow(listOf("$totalMin" to "Minutes listened", "${counts.values.sum()}" to "Songs played"))
        statRow(listOf("${liked.size}" to "Liked songs", "${followed.size}" to "Singers followed"))
        if (topArtist != null) { section(l, "Top artist"); l.addView(tv(topArtist, 20f, Color.WHITE, true)
            .apply { setPadding(dp(DS.PAGE), 0, dp(DS.PAGE), 0) }) }
        section(l, "Top songs")
        if (topSongs.isEmpty()) l.addView(tv("Listen to music and your year will grow here.",
            DS.T_SUB, MUT).apply { setPadding(dp(DS.PAGE), 0, dp(DS.PAGE), 0) })
        topSongs.forEachIndexed { i, s -> l.addView(songRow(s, topSongs, "#${i + 1} • ${counts[s.id] ?: 0} plays")) }
        section(l, "Listening by month")
        val months = LongArray(12)
        try {
            val songs = o.optJSONObject("songs") ?: JSONObject()
            val keys = songs.keys()
            while (keys.hasNext()) { val m = songs.optJSONObject(keys.next())?.optJSONObject("m") ?: continue
                val mk = m.keys(); while (mk.hasNext()) { val k = mk.next()
                    val mi = k.takeLast(2).toIntOrNull()?.minus(1) ?: continue
                    if (k.startsWith(year.toString()) && mi in 0..11) months[mi] += m.optLong(k) } }
        } catch (e: Throwable) {}
        val maxM = months.max().coerceAtLeast(1)
        val names = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
        months.forEachIndexed { i, sec ->
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.setPadding(dp(DS.PAGE), dp(4), dp(DS.PAGE), dp(4))
            row.addView(tv(names[i], DS.T_SUB, MUT).apply { layoutParams = LinearLayout.LayoutParams(dp(40), -2) })
            val track = FrameLayout(this); track.background = bg(DS.SURFACE2, 6)
            track.layoutParams = LinearLayout.LayoutParams(0, dp(14), 1f)
            val fill = View(this); fill.background = bg(RED, 6)
            fill.layoutParams = FrameLayout.LayoutParams(
                maxOf(dp(4), ((screenDp() - 140) * sec / maxM).toInt().let { dp(it) }), -1)
            track.addView(fill); row.addView(track)
            row.addView(tv("${sec / 60}m", DS.T_SUB, MUT).apply {
                setPadding(dp(10), 0, 0, 0); layoutParams = LinearLayout.LayoutParams(dp(52), -2) })
            l.addView(row)
        }
        val share = bigButton("Share my year", Color.WHITE, Color.BLACK) {
            shareText("My $year in music on YidMusic: $totalMin minutes, ${counts.values.sum()} songs" +
                (topArtist?.let { ", top artist $it" } ?: ""), "Share my year") }
        share.layoutParams = LinearLayout.LayoutParams(-1, dp(50)).apply { setMargins(dp(DS.PAGE), dp(18), dp(DS.PAGE), 0) }
        share.contentDescription = "Share my year"; l.addView(share)
    } }
    private fun showSmartDownloads() { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Smart downloads", "Music ready without internet, by itself")
        settingsCard(l) { card ->
            toggleRow(card, Icon.DOWNLOAD, "Smart downloads", "Download by itself in the background",
                "smartDl", false) { SmartDownloads.schedule(this) }
            cardDivider(card)
            toggleRow(card, Icon.HEART, "Liked music", "Keep liked songs on this phone", "smartDlLiked", true)
            cardDivider(card)
            toggleRow(card, Icon.CLOCK, "Recently played", "Keep recent songs ready", "smartDlRecent", true)
            cardDivider(card)
            toggleRow(card, Icon.BELL, "Followed singers", "New songs from singers you follow", "smartDlFollowed", true)
            cardDivider(card)
            toggleRow(card, Icon.REFRESH, "Wi-Fi only", "Never use mobile data for downloads", "smartDlWifi", true) {
                SmartDownloads.schedule(this) }
            cardDivider(card)
            toggleRow(card, Icon.PLAY, "Charging only", "Download only while charging", "smartDlCharging", false) {
                SmartDownloads.schedule(this) }
        }
        val used = Downloads.size(this); val capMb = prefs.getLong("smartDlCapMb", 2048)
        section(l, "Storage")
        l.addView(tv("${fmtBytes(used)} of ${fmtBytes(capMb * 1024 * 1024)} used by downloads",
            DS.T_BODY, MUT).apply { setPadding(dp(DS.PAGE), 0, dp(DS.PAGE), dp(8)) })
        val track = FrameLayout(this); track.background = bg(DS.SURFACE2, 6)
        track.layoutParams = LinearLayout.LayoutParams(-1, dp(10)).apply {
            setMargins(dp(DS.PAGE), 0, dp(DS.PAGE), dp(8)) }
        val fill = View(this); fill.background = bg(RED, 6)
        val frac = if (capMb > 0) used.toFloat() / (capMb * 1024 * 1024) else 0f
        fill.layoutParams = FrameLayout.LayoutParams(dp(((screenDp() - 32) * frac.coerceIn(0f, 1f)).toInt()), -1)
        track.addView(fill); l.addView(track)
        settingsCard(l) { card ->
            settingsRow(card, Icon.DOWNLOAD, "Storage limit", "${fmtBytes(capMb * 1024 * 1024)} for smart downloads") {
                sheet("Storage limit") { body, close ->
                    listOf(512L, 1024L, 2048L, 5120L).forEach { mb ->
                        sheetItem(body, Icon.DOWNLOAD, fmtBytes(mb * 1024 * 1024), null, close) {
                            prefs.edit().putLong("smartDlCapMb", mb).apply(); showSmartDownloads() } }
                } }
            cardDivider(card)
            settingsRow(card, Icon.PLAY, "Download now", "Run smart downloads once, now") {
                toast("Downloading…")
                exec.execute { val n = SmartDownloads.runOnce(this)
                    ui.post { toast(if (n > 0) "Downloaded $n songs" else "Nothing new to download")
                        downloaded = setOf("downloaded"); currentPage?.invoke() } } }
            cardDivider(card)
            settingsRow(card, Icon.CLOSE, "Remove played downloads", "Only auto downloads — yours stay", danger = true) {
                val auto = setOf("autoDownloaded")
                auto.forEach { Downloads.delete(this, it); downloaded.remove(it) }
                saveSet("autoDownloaded", emptySet()); sync(); toast("Auto downloads removed")
                currentPage?.invoke() }
        }
        if (playlists.isNotEmpty()) {
            section(l, "Playlists to keep downloaded")
            settingsCard(l) { card ->
                playlists.forEachIndexed { i, p ->
                    if (i > 0) cardDivider(card)
                    toggleRow(card, Icon.LIST, p.name, "${playlistSongs(p).size} songs", "smartDlPl_" + p.id, false)
                }
            }
        }
    } }
    private fun showEqualizer() { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Equalizer", "Sound for this phone's speakers")
        settingsCard(l) { card ->
            toggleRow(card, Icon.SLIDERS, "Equalizer on", "Use the settings below", "eqOn", false) { applyEq() }
            cardDivider(card)
            toggleRow(card, Icon.MUSIC, "Bass boost", "Deeper bass", "eqBassBoost", false) { applyEq() }
            cardDivider(card)
            toggleRow(card, Icon.RADIO, "Surround sound", "Wider sound", "eqSurround", false) { applyEq() }
        }
        section(l, "Presets")
        val presets = mapOf("Flat" to listOf(0, 0, 0, 0, 0), "Bass" to listOf(70, 45, 0, 0, 10),
            "Vocal" to listOf(-10, 10, 60, 45, 10), "Wedding" to listOf(55, 35, 15, 25, 40),
            "Treble" to listOf(0, 0, 10, 45, 70))
        chipsRow(l, presets.keys.toList(), prefs.getString("eqPreset", "Flat") ?: "Flat") { name ->
            prefs.edit().putString("eqPreset", name).apply()
            presets[name]?.forEachIndexed { i, v -> prefs.edit().putInt("eqBand$i", v).apply() }
            setPrefBool("eqOn", true); applyEq(); showEqualizer()
        }
        val labels = listOf("60 Hz", "230 Hz", "910 Hz", "3.6 kHz", "14 kHz")
        labels.forEachIndexed { i, label ->
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.setPadding(dp(DS.PAGE), dp(8), dp(DS.PAGE), dp(8))
            row.addView(tv(label, DS.T_SUB, MUT).apply { layoutParams = LinearLayout.LayoutParams(dp(64), -2) })
            val bar = SeekBar(this); bar.max = 200; bar.progress = prefs.getInt("eqBand$i", 0) + 100
            bar.contentDescription = "Equalizer band $label"
            bar.progressTintList = android.content.res.ColorStateList.valueOf(RED)
            bar.thumbTintList = android.content.res.ColorStateList.valueOf(RED)
            bar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, p: Int, u: Boolean) {
                    prefs.edit().putInt("eqBand$i", p - 100).apply(); if (u) applyEq() }
                override fun onStartTrackingTouch(sb: SeekBar?) {}
                override fun onStopTrackingTouch(sb: SeekBar?) {}
            })
            row.addView(bar, LinearLayout.LayoutParams(0, -2, 1f)); l.addView(row)
        }
        val reset = bigButton("Reset equalizer", CHIP, Color.WHITE) {
            for (i in 0 until 5) prefs.edit().putInt("eqBand$i", 0).apply()
            prefs.edit().putString("eqPreset", "Flat").apply(); applyEq(); showEqualizer() }
        reset.layoutParams = LinearLayout.LayoutParams(-1, dp(50)).apply { setMargins(dp(DS.PAGE), dp(16), dp(DS.PAGE), 0) }
        reset.contentDescription = "Reset equalizer"; l.addView(reset)
    } }
    private fun applyEq() {
        val session = (controller as? ExoPlayer)?.audioSessionId ?: localPlayer?.audioSessionId ?: 0
        Eq.apply(this, session)
    }
    private fun showPremium() { pushBack(); closeOverlays(); page { l ->
        backHeader(l, "Premium")
        val hero = LinearLayout(this); hero.orientation = LinearLayout.VERTICAL; hero.gravity = Gravity.CENTER_HORIZONTAL
        hero.setPadding(dp(32), dp(36), dp(32), dp(20))
        val circle = FrameLayout(this); circle.background = bg(DS.SURFACE, 44)
        circle.layoutParams = LinearLayout.LayoutParams(dp(88), dp(88))
        circle.addView(IconView(this, Icon.CROWN, RED, 42), FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        hero.addView(circle)
        hero.addView(tv("Premium is coming later", 22f, Color.WHITE, true).apply {
            gravity = Gravity.CENTER; setPadding(0, dp(20), 0, 0) })
        hero.addView(tv("Not available yet. Nothing to pay now, and nothing changes in your app today.",
            DS.T_BODY, MUT, false, 3).apply { gravity = Gravity.CENTER; setPadding(0, dp(10), 0, 0) })
        l.addView(hero)
        settingsCard(l) { card ->
            toggleRow(card, Icon.BELL, "Notify me later", "Tell me when Premium is ready", "premiumNotify", false)
        }
    } }

    // ---- Comments & likes ----
    private fun localComments(songId: String): MutableList<JSONObject> {
        val out = mutableListOf<JSONObject>()
        try {
            val a = JSONArray(prefs.getString("comments_$songId", "[]") ?: "[]")
            for (i in 0 until a.length()) out.add(a.getJSONObject(i))
        } catch (e: Throwable) {}
        return out
    }
    private fun showComments(s: Song) {
        pushBack(); closeOverlays()
        val gen = pageGen; showLoading("Loading comments…")
        exec.execute {
            val remote = api.comments(s.id)
            val remoteItems = mutableListOf<JSONObject>()
            var likeCount: Int? = null
            if (remote != null) {
                likeCount = remote.optInt("likes", -1).takeIf { it >= 0 }
                val a = remote.optJSONArray("items") ?: remote.optJSONArray("comments")
                if (a != null) for (i in 0 until a.length()) a.optJSONObject(i)?.let { remoteItems.add(it) }
            }
            val items = (remoteItems + localComments(s.id)).distinctBy {
                it.optString("text") + it.optLong("at") }.sortedByDescending { it.optLong("at") }
            ui.post { if (gen == pageGen) page { l ->
                backHeader(l, "Comments", cleanTitle(s.title) + " • " + s.artist)
                val head = LinearLayout(this); head.orientation = LinearLayout.HORIZONTAL
                head.gravity = Gravity.CENTER_VERTICAL; head.setPadding(dp(DS.PAGE), dp(8), dp(DS.PAGE), dp(8))
                head.addView(img(s.coverUrl, 64, 64, DS.R_THUMB, s.title))
                val ht = LinearLayout(this); ht.orientation = LinearLayout.VERTICAL; ht.setPadding(dp(14), 0, 0, 0)
                ht.addView(tv(cleanTitle(s.title), DS.T_TITLE, Color.WHITE, true, 2))
                ht.addView(tv(s.artist + (likeCount?.let { " • $it likes" } ?: "") +
                    " • ${items.size} comments", DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
                head.addView(ht, LinearLayout.LayoutParams(0, -2, 1f)); l.addView(head)
                val actions = LinearLayout(this); actions.orientation = LinearLayout.HORIZONTAL
                actions.setPadding(dp(DS.PAGE), dp(6), dp(DS.PAGE), dp(10))
                fun act(icon: Icon, label: String, active: Boolean, click: () -> Unit) {
                    val b = LinearLayout(this); b.orientation = LinearLayout.HORIZONTAL; b.gravity = Gravity.CENTER
                    b.background = bg(if (active) Color.WHITE else CHIP, DS.R_PILL)
                    b.setPadding(dp(16), 0, dp(16), 0)
                    b.layoutParams = LinearLayout.LayoutParams(-2, dp(44)).apply { rightMargin = dp(8) }
                    b.addView(IconView(this, icon, if (active) Color.BLACK else Color.WHITE, 19))
                    b.addView(tv("  $label", DS.T_BODY, if (active) Color.BLACK else Color.WHITE, true))
                    b.contentDescription = label; b.isSelected = active; b.safeClick { click() }; actions.addView(b)
                }
                act(if (liked.contains(s.id)) Icon.HEART_FILL else Icon.HEART,
                    if (liked.contains(s.id)) "Liked" else "Like", liked.contains(s.id)) {
                    if (liked.contains(s.id)) liked.remove(s.id) else liked.add(s.id); sync(); showComments(s) }
                act(Icon.SHARE, "Share", false) {
                    shareText("${cleanTitle(s.title)} — ${s.artist}\n$BASE/?song=" + android.net.Uri.encode(s.id), "Share song") }
                l.addView(actions)
                if (items.isEmpty()) l.addView(emptyState(Icon.CHAT, "No comments yet",
                    "Be the first to say something about this song."))
                val commentLikes = setOf("commentLikes")
                items.forEach { o ->
                    val key = s.id + ":" + o.optLong("at") + ":" + o.optString("text").hashCode()
                    val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL
                    row.setPadding(dp(DS.PAGE), dp(10), dp(DS.PAGE), dp(10))
                    val av = FrameLayout(this); av.background = bg(Color.parseColor("#7B61FF"), 20)
                    av.layoutParams = LinearLayout.LayoutParams(dp(40), dp(40))
                    av.addView(tv((o.strOr("name", "Listener").firstOrNull() ?: 'L').uppercase(),
                        15f, Color.WHITE, true).apply { gravity = Gravity.CENTER },
                        FrameLayout.LayoutParams(-1, -1))
                    row.addView(av)
                    val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL
                    texts.setPadding(dp(12), 0, dp(8), 0)
                    val whenTxt = if (o.optLong("at") > 0)
                        java.text.SimpleDateFormat("MMM d", java.util.Locale.US).format(java.util.Date(o.optLong("at"))) else ""
                    texts.addView(tv(o.strOr("name", "Listener") + if (whenTxt.isNotBlank()) " • $whenTxt" else "",
                        DS.T_SUB, MUT, true))
                    texts.addView(tv(o.optString("text"), DS.T_BODY, Color.WHITE, false, 6)
                        .apply { setPadding(0, dp(4), 0, 0) })
                    row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
                    val likeBtn = iconBtn(if (commentLikes.contains(key)) Icon.HEART_FILL else Icon.HEART, 20,
                        if (commentLikes.contains(key)) RED else MUT, desc = "Like comment") {
                        val set = setOf("commentLikes")
                        if (set.contains(key)) set.remove(key) else set.add(key)
                        saveSet("commentLikes", set); showComments(s) }
                    row.addView(likeBtn)
                    l.addView(row)
                }
                val inputRow = LinearLayout(this); inputRow.orientation = LinearLayout.HORIZONTAL
                inputRow.gravity = Gravity.CENTER_VERTICAL
                inputRow.setPadding(dp(DS.PAGE), dp(14), dp(DS.PAGE), dp(8))
                val input = EditText(this); input.hint = "Add a comment…"
                input.contentDescription = "Add a comment"; input.setHintTextColor(DS.FAINT)
                input.setTextColor(Color.WHITE); input.textSize = 15f
                input.background = bg(CARD, DS.R_PILL); input.setPadding(dp(18), dp(12), dp(18), dp(12))
                inputRow.addView(input, LinearLayout.LayoutParams(0, -2, 1f))
                val send = iconBtn(Icon.SHARE, 22, desc = "Send comment") {
                    val text = input.text.toString().trim()
                    if (text.length < 2) { toast("Write a little more first."); return@iconBtn }
                    val entry = JSONObject().put("name", user?.name ?: "Listener")
                        .put("text", text).put("at", System.currentTimeMillis())
                    val local = localComments(s.id); local.add(0, entry)
                    val a = JSONArray(); local.take(100).forEach { a.put(it) }
                    prefs.edit().putString("comments_" + s.id, a.toString()).apply()
                    exec.execute { api.postComment(s.id, text) }
                    toast("Comment posted"); showComments(s)
                }
                inputRow.addView(send); l.addView(inputRow)
            } }
        }
    }

    // ---- Wedding planner ----
    private val weddingParts = listOf("Kabbalas Panim", "Chuppah", "First Dance", "Meal", "Second Dance", "Bentching")
    private fun weddingPartIds(part: Int): MutableList<String> =
        (prefs.getString("weddingPart$part", "") ?: "").split(",").filter { it.isNotBlank() }.toMutableList()
    private fun saveWeddingPart(part: Int, ids: List<String>) =
        prefs.edit().putString("weddingPart$part", ids.joinToString(",")).apply()
    private fun addToWeddingPart(part: Int, s: Song) {
        val ids = weddingPartIds(part); if (!ids.contains(s.id)) ids.add(s.id); saveWeddingPart(part, ids)
    }
    private fun showWeddingPlanner() { pushBack(); closeOverlays(); page { l ->
        val ready = weddingParts.indices.count { weddingPartIds(it).isNotEmpty() }
        backHeader(l, "Wedding planner", "$ready of 6 parts ready")
        val all = weddingParts.indices.flatMap { weddingPartIds(it) }.mapNotNull { Catalog.byId[it] }
        playShuffleRow(l, all)
        val share = tv("Share with band", DS.T_TITLE, Color.WHITE, true)
        share.setPadding(dp(DS.PAGE), dp(8), dp(DS.PAGE), dp(8)); share.contentDescription = "Share with band"
        share.safeClick {
            val text = buildString {
                append("Wedding music plan\n")
                weddingParts.forEachIndexed { i, name ->
                    append("\n${i + 1}. $name\n")
                    weddingPartIds(i).mapNotNull { Catalog.byId[it] }.forEach { s ->
                        append("• ${cleanTitle(s.title)} — ${s.artist}\n") }
                }
            }
            shareText(text, "Wedding planner")
        }
        l.addView(share)
        weddingParts.forEachIndexed { i, name ->
            val songs = weddingPartIds(i).mapNotNull { Catalog.byId[it] }
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.layoutDirection = View.LAYOUT_DIRECTION_LTR
            row.setPadding(dp(DS.PAGE), dp(9), dp(DS.PAGE), dp(9)); row.minimumHeight = dp(72)
            row.addView(fourCover(songs, 56, name))
            val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(14), 0, dp(8), 0)
            texts.addView(tv("${i + 1}. $name", DS.T_TITLE, Color.WHITE, true))
            texts.addView(tv(if (songs.isEmpty()) "Add songs" else "${songs.size} songs • Ready",
                DS.T_SUB, if (songs.isEmpty()) MUT else RED).apply { setPadding(0, dp(3), 0, 0) })
            row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
            row.addView(IconView(this, Icon.CHEVRON_RIGHT, MUT, 22))
            row.foreground = ripple(); row.contentDescription = "Wedding part: $name"
            row.safeClick { showWeddingPart(i) }; l.addView(row)
        }
    } }
    private fun showWeddingPart(part: Int) { pushBack(); closeOverlays(); page { l ->
        val name = weddingParts[part]
        val songs = weddingPartIds(part).mapNotNull { Catalog.byId[it] }
        backHeader(l, name, "Part ${part + 1} of 6 • Playlist for this part only")
        val hero = fourCover(songs, minOf(screenDp() - DS.PAGE * 2, 300), name)
        hero.layoutParams = LinearLayout.LayoutParams(dp(minOf(screenDp() - DS.PAGE * 2, 300)),
            dp(minOf(screenDp() - DS.PAGE * 2, 300))).apply {
            gravity = Gravity.CENTER_HORIZONTAL; setMargins(dp(DS.PAGE), dp(8), dp(DS.PAGE), 0) }
        l.addView(hero)
        l.addView(tv(if (songs.isEmpty()) "Add songs for this part" else "Ready • ${songs.size} songs",
            DS.T_SUB, if (songs.isEmpty()) MUT else RED, true).apply {
            gravity = Gravity.CENTER; setPadding(dp(DS.PAGE), dp(12), dp(DS.PAGE), 0) })
        // Play this part, then roll straight into the next parts.
        val rest = (part until 6).flatMap { weddingPartIds(it) }.mapNotNull { Catalog.byId[it] }
        playShuffleRow(l, rest)
        val add = tv("Add songs", DS.T_TITLE, Color.WHITE, true)
        add.setPadding(dp(DS.PAGE), dp(10), dp(DS.PAGE), dp(6)); add.contentDescription = "Add songs to $name"
        add.safeClick { showAddSongs(Playlist("wedding$part", name), weddingPart = part) }; l.addView(add)
        songs.forEachIndexed { i, s ->
            val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
            row.addView(songRow(s, songs, "${i + 1} • ${s.artist}"), LinearLayout.LayoutParams(0, -2, 1f))
            val up = iconBtn(Icon.CHEVRON_DOWN, 20, MUT, desc = "Move up ${cleanTitle(s.title)}") {
                val ids = weddingPartIds(part)
                if (i > 0) { val t = ids[i - 1]; ids[i - 1] = ids[i]; ids[i] = t; saveWeddingPart(part, ids) }
                showWeddingPart(part) }
            up.rotation = 180f; row.addView(up)
            row.addView(iconBtn(Icon.CLOSE, 20, MUT, desc = "Remove ${cleanTitle(s.title)}") {
                val ids = weddingPartIds(part); ids.remove(s.id); saveWeddingPart(part, ids)
                showWeddingPart(part) })
            l.addView(row)
        }
        if (part < 5) l.addView(tv("Next part: ${weddingParts[part + 1]} — starts when $name ends",
            DS.T_SUB, MUT, false, 2).apply { setPadding(dp(DS.PAGE), dp(16), dp(DS.PAGE), 0) })
    } }

    // ---- Settings additions ----
    private fun additionsSettings(l: LinearLayout) {
        section(l, "Notifications")
        settingsCard(l) { card ->
            toggleRow(card, Icon.BELL, "New albums", "When a new album comes out", "notifAlbums", true)
            cardDivider(card)
            toggleRow(card, Icon.PERSON, "Followed singers", "New songs from singers you follow", "notifFollowed", true)
            cardDivider(card)
            toggleRow(card, Icon.SHARE, "Playlist shares", "When a friend shares a playlist", "notifShares", false)
            cardDivider(card)
            settingsRow(card, Icon.BELL, "Notifications", "New albums and followed singers") { showNotifications() }
        }
        section(l, "Music for you")
        settingsCard(l) { card ->
            settingsRow(card, Icon.STAR, "Daily Mix", "Made for you, updated every day") { showMoodMixes() }
            cardDivider(card)
            settingsRow(card, Icon.CHART, "Top Charts", "Most played and loved") { showTopCharts() }
            cardDivider(card)
            settingsRow(card, Icon.FLAME, "Mood mixes", "Relax, Workout, Wedding and more") { showMoodMixes() }
            cardDivider(card)
            settingsRow(card, Icon.CLOCK, "Your year in music", "Minutes, top songs and top artist") { showYear() }
            cardDivider(card)
            settingsRow(card, Icon.RINGS, "Wedding planner", "A playlist for every part of the wedding") { showWeddingPlanner() }
            cardDivider(card)
            settingsRow(card, Icon.DOWNLOAD, "Import playlist", "Paste a playlist link") { importPlaylistDialog() }
        }
        section(l, "Playback")
        settingsCard(l) { card ->
            toggleRow(card, Icon.DOWNLOAD, "Data saver", "Smaller covers, no video preloading, Wi-Fi downloads",
                "dataSaver", false)
            cardDivider(card)
            toggleRow(card, Icon.STAR, "High quality", "Best sound and covers (uses more data)", "highQuality", true)
            cardDivider(card)
            toggleRow(card, Icon.REFRESH, "Gapless playback", "Next song starts with no gap", "gapless", true)
            cardDivider(card)
            settingsRow(card, Icon.SLIDERS, "Equalizer", "Presets, bass boost and surround") { showEqualizer() }
            cardDivider(card)
            settingsRow(card, Icon.MOON, "Sleep timer", "Now: ${sleepLabel()}") { showSleepTimer() }
            cardDivider(card)
            settingsRow(card, Icon.SCISSORS, "Ringtone maker", "Make a ringtone from a song") {
                val s = currentSong() ?: visibleSongSingles().firstOrNull()
                if (s != null) showShareClip(s, ringtone = true) else toast("No songs yet.") }
        }
        section(l, "Kids & family")
        settingsCard(l) { card ->
            toggleRow(card, Icon.SMILE, "Kids mode", "Simple, safe songs for kids", "kidsMode", false) { v ->
                if (v) { toast("Kids mode on"); showTab("home") } else exitKids() }
            cardDivider(card)
            settingsRow(card, Icon.LOCK, "Parent PIN to exit",
                if (prefs.getString("parentPinHash", null) != null) "PIN is set" else "Needed to leave Kids mode") {
                setParentPin() }
            cardDivider(card)
            settingsRow(card, Icon.USERS, "Family profiles", "Parent and kids profiles") { showFamily() }
        }
        section(l, "Car")
        settingsCard(l) { card ->
            settingsRow(card, Icon.CAR, "Open car mode", "Big buttons for driving") { showCarMode() }
            cardDivider(card)
            toggleRow(card, Icon.CAR, "Start car mode automatically", "When connected to the car", "carAuto", false)
            cardDivider(card)
            toggleRow(card, Icon.CAR, "Android Auto", "Play in the car with Android Auto", "autoService", false) { v ->
                setAutoService(v) }
        }
        section(l, "Downloads")
        settingsCard(l) { card ->
            settingsRow(card, Icon.DOWNLOAD, "Smart downloads", "Liked and followed music, ready by itself") {
                showSmartDownloads() }
        }
        section(l, "Premium")
        settingsCard(l) { card ->
            settingsRow(card, Icon.CROWN, "Premium", "Coming later — nothing to pay now") { showPremium() }
        }
    }
    private fun setAutoService(on: Boolean) {
        try {
            prefs.edit().putBoolean("serviceBroken", false).apply()
            val comp = ComponentName(this, PlaybackService::class.java)
            packageManager.setComponentEnabledSetting(comp,
                if (on) PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                else PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                PackageManager.DONT_KILL_APP)
            toast(if (on) "Android Auto on — it starts next time you open YidMusic."
                  else "Android Auto off. Music keeps playing in the app.")
        } catch (e: Throwable) { toast("Could not change Android Auto. Music keeps playing in the app.") }
    }

    // ---- Instant start / new music / health ----
    private fun refreshCatalogInstant(force: Boolean = false) {
        val now = System.currentTimeMillis()
        if (!force && now - lastCatalogAt < 120000) return
        lastCatalogAt = now
        val genAtStart = pageGen
        exec.execute {
            try {
                val before = Catalog.songs.size
                val fresh = api.loadSongs()
                val added = fresh.size - before
                if (added != 0 || Catalog.songs.isEmpty()) {
                    Catalog.songs = fresh; Catalog.precompute() }
                ui.post {
                    if (user == null) return@post
                    if (added > 0) {
                        toast("$added new songs just added")
                        // Never rebuild under a listener who navigated
                        // while this loaded: a rebuild mid-tap eats
                        // the tap (QA runs 24-26). Next navigation
                        // renders the fresh catalog.
                        if (playerOverlay == null && backStack.isEmpty() &&
                            pageGen == genAtStart) showTab(tab)
                    }
                }
            } catch (e: Throwable) { /* keep playing from the saved catalog */ }
        }
    }
    override fun onResume() {
        super.onResume()
        if (user != null && Catalog.songs.isNotEmpty()) refreshCatalogInstant()
        SmartDownloads.schedule(this)
    }
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent); setIntent(intent); handleIntent(intent)
    }
    private fun handleIntent(intent: Intent?) {
        val action = intent?.action ?: return
        when (action) {
            "com.yidmusic.PLAY_PAUSE" -> togglePlayback()
            "com.yidmusic.NEXT" -> seekNextSong()
            "com.yidmusic.OPEN_PLAYER" -> if (currentSong() != null) openPlayer()
            Intent.ACTION_VIEW -> {
                val uri = intent.data ?: return
                val pl = uri.getQueryParameter("pl")
                val songId = uri.getQueryParameter("song")
                ui.postDelayed({
                    when {
                        pl != null -> importPlaylistDialog()
                        songId != null -> Catalog.byId[songId]?.let { s ->
                            playSong(kidsFilter(Catalog.playable()).filter { sameKind(s, it) }, s)
                            val t = uri.getQueryParameter("t")?.toIntOrNull()
                            val e = uri.getQueryParameter("e")?.toIntOrNull()
                            if (t != null) ui.postDelayed({
                                controller?.seekTo(t * 1000L)
                                if (e != null) { clipEndSec = e; toast("Clip ${fmtMs(t * 1000L)}–${fmtMs(e * 1000L)}") }
                            }, 700)
                            openPlayer()
                        }
                    }
                }, 600)
            }
        }
    }
    private fun updateWidgetSnapshot(s: Song?) {
        try {
            val e = prefs.edit()
                .putString("widgetTitle", s?.let { cleanTitle(it.title) })
                .putString("widgetArtist", s?.artist)
                .putBoolean("widgetPlaying", controller?.isPlaying == true)
            e.apply()
            YidWidget.refresh(this)
        } catch (e: Throwable) {}
    }

}
