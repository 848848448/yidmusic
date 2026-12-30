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
    private val imgExec = Executors.newFixedThreadPool(4)
    private val ui = Handler(Looper.getMainLooper())
    private var user: User? = null
    private lateinit var root: FrameLayout
    private lateinit var content: FrameLayout
    private lateinit var mini: LinearLayout
    private lateinit var bottomBar: LinearLayout
    private lateinit var topBar: LinearLayout
    private var tab = "home"
    private var controller: ExoPlayer? = null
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
    private var retriedId: String? = null
    private var miniProgress: View? = null
    private var miniTicker: Runnable? = null
    private val backStack = mutableListOf<() -> Unit>()
    private var currentPage: (() -> Unit)? = null
    private var pageGen = 0
    private var searchDebounce: Runnable? = null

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
        if (!url.isNullOrBlank()) loadImg(url, iv, dp(w), dp(h))
        return frame
    }
    fun loadImg(url: String, iv: ImageView, targetW: Int = 400, targetH: Int = 400) {
        val key = "$url@$targetW"
        imgCache.get(key)?.let { iv.setImageBitmap(it); return }
        iv.tag = key
        imgExec.execute {
            try {
                val dir = File(cacheDir, "img").apply { mkdirs() }
                val disk = File(dir, Integer.toHexString(url.hashCode()) + ".jpg")
                val bytes = if (disk.exists() && disk.length() > 0) disk.readBytes() else {
                    val b = api.client.newCall(Request.Builder().url(url).build()).execute().use { r ->
                        if (!r.isSuccessful) null else r.body?.bytes() } ?: return@execute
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
                    BitmapFactory.Options().apply { inSampleSize = sample }) ?: return@execute
                imgCache.put(key, bmp)
                ui.post {
                    if (iv.tag == key) {
                        iv.alpha = 0f; iv.setImageBitmap(bmp)
                        iv.animate().alpha(1f).setDuration(180).start()
                    }
                }
            } catch (e: Exception) {}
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
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 7)
        root = FrameLayout(this); root.setBackgroundColor(BG)
        root.layoutDirection = View.LAYOUT_DIRECTION_LTR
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
        root.requestApplyInsets()
        val cachedName = prefs.getString("userName", null)
        val cachedEmail = prefs.getString("userEmail", null)
        if (cachedName != null && cachedEmail != null && api.cookieHeader().isNotBlank()) {
            user = User(cachedName, cachedEmail, null, null)
            enterApp()
        } else showSplash()
        initPlayer()
        exec.execute {
            try {
                var (u, data, _) = api.me()
                if (u == null && api.cookieHeader().isNotBlank()) { Thread.sleep(1500); val r = api.me(); u = r.first; data = r.second }
                ui.post {
                    if (u == null) { if (user != null || cachedName == null) {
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
    override fun onDestroy() { try { controller?.release() } catch (e: Throwable) {}; controller = null; super.onDestroy() }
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
    }
    private fun sync() {
        saveSet("liked", liked); saveSet("disliked", disliked); saveSet("saved", saved); saveSet("downloaded", downloaded)
        prefs.edit().putString("history", history.take(200).joinToString(",")).apply()
        exec.execute { api.syncData(JSONObject()
            .put("liked", JSONArray(liked)).put("disliked", JSONArray(disliked))
            .put("history", JSONArray(history.take(200))).put("savedLib", JSONArray(saved))) }
    }
    // Playback runs in this screen with a plain player. The separate
    // service/controller/notification path kept throwing the listener out
    // of the app when a song was tapped, so it is gone: every step here is
    // guarded and a failure shows a message instead of closing the app.
    private fun initPlayer() {
        if (controller != null) return
        try {
            val factory = DefaultDataSource.Factory(this, OwnHttpDataSource.Factory { api.cookieHeader() })
            val player = ExoPlayer.Builder(this)
                .setMediaSourceFactory(DefaultMediaSourceFactory(factory))
                .setLoadControl(DefaultLoadControl.Builder()
                    .setBufferDurationsMs(8000, 30000, 500, 1000).build())
                .setWakeMode(C.WAKE_MODE_NETWORK)
                .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
                .setHandleAudioBecomingNoisy(true)
                .build()
            player.addListener(object : Player.Listener {
                override fun onMediaItemTransition(item: MediaItem?, reason: Int) {
                    try {
                        val id = item?.mediaId; queueIndex = queue.indexOfFirst { it.id == id }; if (pendingSong?.id == id) pendingSong = null
                        if (id != null) { history.remove(id); history.add(0, id); sync() }
                        extendWindow(); refreshMini(); refreshPlayer()
                    } catch (e: Throwable) {}
                }
                override fun onIsPlayingChanged(isPlaying: Boolean) {
                    try { refreshMini(); refreshPlayer() } catch (e: Throwable) {}
                }
                override fun onPlayerError(error: PlaybackException) {
                    try {
                        val c = controller ?: return
                        val id = c.currentMediaItem?.mediaId
                        if (id != null && retriedId != id) { retriedId = id; c.prepare(); c.play() }
                        else if (c.hasNextMediaItem()) { toast("This song could not play. Skipping\u2026"); c.seekToNextMediaItem() }
                        else toast("This song could not play.")
                    } catch (e: Throwable) { toast("This song could not play.") }
                }
            })
            controller = player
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
            this.hint = hint; contentDescription = hint
            setHintTextColor(DS.FAINT); setTextColor(Color.WHITE); textSize = 15f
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
                ui.post { if (u != null) { user = u; rememberUser(u); enterApp() } else showSignIn(err, create) }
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
                    ui.post { if (u != null) { user = u; rememberUser(u); enterApp() } else showSignIn(err) }
                } else ui.post { showSignIn("Google sign-in did not finish. Try email sign-in.") }
            } catch (e: GetCredentialException) {
                ui.post { showSignIn("Google sign-in is not ready on this phone yet. Sign in with email for now.") }
            } catch (e: Exception) { ui.post { showSignIn("Google sign-in failed. Try email sign-in.") } }
        }
    }

    private fun enterApp() {
        root.removeAllViews(); backStack.clear()
        val main = LinearLayout(this); main.orientation = LinearLayout.VERTICAL
        main.layoutDirection = View.LAYOUT_DIRECTION_LTR
        topBar = LinearLayout(this); topBar.orientation = LinearLayout.HORIZONTAL; topBar.gravity = Gravity.CENTER_VERTICAL
        topBar.setPadding(dp(DS.PAGE), dp(8), dp(8), dp(4))
        topBar.addView(logo(30), LinearLayout.LayoutParams(0, -2, 1f))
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
        sendSavedCrash()
        Thread {
            val cached = if (hadSongs) Catalog.songs else api.loadSongsCached()
            if (!cached.isNullOrEmpty() && Catalog.songs.isEmpty()) {
                Catalog.songs = cached
                // Show the saved catalog at once; never sit on the skeleton
                // while derived lists warm up behind it.
                ui.post { if (user != null) showTab(tab) }
            }
            try {
                val fresh = api.loadSongs()
                ui.post {
                    if (user == null) return@post
                    val changed = fresh.size != Catalog.songs.size
                    Catalog.songs = fresh
                    if (changed || cached.isNullOrEmpty()) showTab(tab)
                    checkUpdates(false)
                }
            } catch (e: Api.AuthException) { ui.post { if (user != null) { user = null; prefs.edit().remove("userName").remove("userEmail").apply(); showSignIn() } } }
            catch (e: Exception) {
                if (cached.isNullOrEmpty()) ui.post { showError("Could not load songs", "Check your connection and try again.") { enterApp() } }
            }
        }.start()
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
            pill.addView(IconView(this, icon, if (active) Color.WHITE else MUT, 23),
                FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
            l.addView(pill)
            l.addView(tv(label, DS.T_NAV, if (active) Color.WHITE else MUT, active)
                .apply { gravity = Gravity.CENTER; setPadding(0, dp(3), 0, 0) })
            l.foreground = ripple(true); l.contentDescription = label; l.isSelected = active
            l.safeClick { if (tab != key || backStack.isNotEmpty()) showTab(key) }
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
        val alpha = android.animation.ObjectAnimator.ofFloat(l, "alpha", 0.45f, 1f)
        alpha.duration = 700; alpha.repeatMode = android.animation.ValueAnimator.REVERSE
        alpha.repeatCount = android.animation.ValueAnimator.INFINITE; alpha.start()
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
        content.alpha = 0f; content.animate().alpha(1f).setDuration(140).start()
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
        content.alpha = 0f; content.animate().alpha(1f).setDuration(140).start()
      } catch (e: Throwable) { toast("Something went wrong. Try again.") }
    }
    private fun pushBack() { currentPage?.let { b -> backStack.add(b) } }
    private fun goBack() {
        closeOverlays()
        val prev = if (backStack.isEmpty()) null else backStack.removeAt(backStack.size - 1)
        if (prev != null) prev() else showTab(tab)
    }
    private fun closeOverlays() {
        val toRemove = (0 until root.childCount).map { root.getChildAt(it) }.filter { it.tag == "overlay" }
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
            c.setPadding(dp(14), 0, dp(14), 0)
            c.layoutParams = LinearLayout.LayoutParams(-2, dp(40)).apply { rightMargin = dp(8) }
            c.contentDescription = label; c.isSelected = sel
            c.safeClick { if (!sel) click(label) }; row.addView(c)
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
    fun cleanTitle(t: String) = t.replace(Regex("^\\s*\\d{1,3}\\s*[-.–—]\\s*"), "").trim().ifBlank { t }
    private fun songCard(s: Song, w: Int = shelfCardW()): LinearLayout {
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        l.layoutParams = LinearLayout.LayoutParams(dp(w), -2).apply { rightMargin = dp(DS.GAP) }
        if (s.isVideo) {
            val wide = shelfWideW()
            l.layoutParams = LinearLayout.LayoutParams(dp(wide), -2).apply { rightMargin = dp(DS.GAP) }
            l.addView(img(s.coverUrl, wide, wide * 9 / 16, DS.R_CARD, s.title, Icon.VIDEO))
        } else l.addView(img(s.coverUrl, w, w, DS.R_CARD, s.title))
        cardTexts(l, cleanTitle(s.title), "${if (s.isVideo) "Video" else "Song"} • ${s.artist}")
        l.contentDescription = "${if (s.isVideo) "Video" else "Song"}: ${cleanTitle(s.title)} by ${s.artist}"
        l.safeClick { val list = Catalog.singles(); playSong(list, s); openPlayer() }; return l
    }
    private fun songRow(s: Song, list: List<Song>, sub: String? = null, inset: Int = DS.PAGE): LinearLayout {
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
        texts.addView(tv(cleanTitle(s.title), DS.T_TITLE, Color.WHITE, playing))
        texts.addView(tv(sub ?: "${if (s.isVideo) "Video" else "Song"} • ${s.artist}", DS.T_SUB, MUT)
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
            "${if (s.isVideo) "Video" else "Song"}: ") + "${cleanTitle(s.title)} by ${s.artist}"
        row.isSelected = playing
        row.safeClick { playSong(list, s); openPlayer() }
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
    private fun showTab(t: String) {
        try {
            tab = t; backStack.clear(); buildBottomBar()
            when (t) { "home" -> showHome(); "samples" -> showSamples(); "explore" -> showExplore(); else -> showLibrary() }
        } catch (e: Throwable) { toast("Something went wrong. Try again.") }
    }
    private fun showHome(): Unit = page { l ->
        if (homeChip != "All" && homeChip != "New releases") homeChip = "All"
        chipsRow(l, listOf("All", "New releases", "Albums", "Weddings", "Artists"), homeChip) { c ->
            homeChip = c
            when (c) { "Albums" -> showAlbums(); "Weddings" -> showWeddings(); "Artists" -> showArtists(); else -> showHome() }
        }
        val albums = Catalog.albums(); val singles = Catalog.singles()
        val weddings = Catalog.weddings(); val artists = Catalog.artists()
        section(l, "New releases", "${albums.size} albums • newest first") { showAlbums() }
        shelf(l, albums.take(12).map { albumCard(it) })
        section(l, "Quick picks", "Start radio based on a song")
        singles.take(6).forEach { l.addView(songRow(it, singles)) }
        val hist = history.mapNotNull { Catalog.byId[it] }.filter { !it.wedding }
        section(l, "Listen again", user?.name)
        shelf(l, (hist.ifEmpty { singles }).take(12).map { songCard(it) })
        section(l, "Weddings", "${weddings.size} weddings • each wedding separate") { showWeddings() }
        shelf(l, weddings.take(10).map { weddingCard(it) })
        section(l, "Artists", "${artists.size} artists") { showArtists() }
        shelf(l, artists.take(14).map { artistCard(it) })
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
            val videos = Catalog.singles().filter { it.isVideo }
            showSongList("Samples", videos, push = false)
        }
    }
    private fun showSamplesInner() {
        pageGen++; currentPage = { showSamples() }
        content.removeAllViews()
        val videos = Catalog.singles().filter { it.isVideo }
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
                val s = videos[i]; val card = v as FrameLayout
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
                card.safeClick { videoMode = true; playQueue(videos, i); openPlayer() }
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
                val songs = Catalog.songSingles()
                section(l, "Top songs", "${songs.size} songs")
                songs.take(20).forEach { l.addView(songRow(it, songs)) }
                val artists = Catalog.artists()
                section(l, "Top artists", "${artists.size} artists") { showArtists() }
                shelf(l, artists.take(16).map { artistCard(it) })
                section(l, "Top music videos")
                shelf(l, Catalog.singles().filter { it.isVideo }.take(14).map { songCard(it) })
            }
            else -> {
                val albums = Catalog.albums(); val singles = Catalog.singles()
                section(l, "Albums", "${albums.size} albums") { showAlbums() }
                shelf(l, albums.take(12).map { albumCard(it) })
                section(l, "New releases", "By date, newest first")
                singles.take(20).forEach { l.addView(songRow(it, singles)) }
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
        section(l, "Songs", "By date, newest first")
        if (songs.isEmpty()) l.addView(tv("No songs yet.", DS.T_SUB, MUT).apply { setPadding(dp(DS.PAGE), 0, 0, 0) })
        songs.take(60).forEach { l.addView(songRow(it, songs)) }
        val vids = a.list.filter { !it.wedding && it.isVideo }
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

    fun norm(s: String) = s.lowercase().replace(Regex("[^\\p{L}\\p{N} ]"), " ").replace(Regex("\\s+"), " ").trim()
    private val aliases = mapOf("hershy bleich" to "הערשי בלייך", "הערשי בלייך" to "hershy bleich",
        "avraham fried" to "אברהם פריד", "yaakov shwekey" to "יעקב שוואקי", "shmuel" to "שמואל")
    private fun matches(q: String, vararg fields: String?): Boolean {
        val nq = norm(q); val alt = aliases[nq]
        return fields.any { f -> f != null && (norm(f).contains(nq) || (alt != null && norm(f).contains(norm(alt)))) }
    }
    private fun showSearch() {
        val overlay = FrameLayout(this); overlay.setBackgroundColor(BG); overlay.tag = "overlay"
        overlay.layoutDirection = View.LAYOUT_DIRECTION_LTR
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
        val bar = LinearLayout(this); bar.orientation = LinearLayout.HORIZONTAL; bar.gravity = Gravity.CENTER_VERTICAL
        bar.setPadding(dp(4), dp(10), dp(12), dp(8))
        bar.addView(iconBtn(Icon.BACK, desc = "Back") { root.removeView(overlay) })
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
        l.addView(bar)
        val results = LinearLayout(this); results.orientation = LinearLayout.VERTICAL
        results.setPadding(0, 0, 0, dp(28))
        val scroll = ScrollView(this); scroll.overScrollMode = View.OVER_SCROLL_NEVER
        scroll.addView(results); l.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        fun run() {
            val q = input.text.toString().trim(); results.removeAllViews()
            clear.visibility = if (q.isEmpty()) View.GONE else View.VISIBLE
            if (q.isBlank()) {
                results.addView(emptyState(Icon.SEARCH, "Search all your music",
                    "Songs, albums, artists and weddings."))
                return
            }
            val songs = Catalog.singles().filter { matches(q, it.title, it.artist, it.album) }
            val albums = Catalog.albums().filter { matches(q, it.name, it.artist) }
            val artists = Catalog.artists().filter { matches(q, it.name) }
            val weds = Catalog.weddings().filter { matches(q, it.name, it.artist) }
            if (songs.isEmpty() && albums.isEmpty() && artists.isEmpty() && weds.isEmpty()) {
                results.addView(emptyState(Icon.SEARCH, "No results for \"$q\"",
                    "Check the spelling, or try the singer's name."))
                return
            }
            artists.firstOrNull()?.let { a ->
                section(results, "Top result")
                val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
                row.setPadding(dp(DS.PAGE), dp(6), dp(DS.PAGE), dp(6)); row.minimumHeight = dp(80)
                row.addView(circleImg(a.cover, 64, a.name))
                val t = LinearLayout(this); t.orientation = LinearLayout.VERTICAL; t.setPadding(dp(14), 0, 0, 0)
                t.addView(tv(a.name, 17f, Color.WHITE, true))
                t.addView(tv("Artist • ${a.songs} songs", DS.T_SUB, MUT).apply { setPadding(0, dp(3), 0, 0) })
                row.addView(t, LinearLayout.LayoutParams(0, -2, 1f))
                row.foreground = ripple(); row.contentDescription = "Artist: ${a.name}"
                row.safeClick { root.removeView(overlay); showArtist(a) }; results.addView(row)
            }
            if (songs.isNotEmpty()) { section(results, "Songs"); songs.take(25).forEach { results.addView(songRow(it, songs)) } }
            if (albums.isNotEmpty()) { section(results, "Albums"); shelf(results, albums.take(12).map { albumCard(it) }) }
            if (artists.isNotEmpty()) { section(results, "Artists"); shelf(results, artists.take(14).map { artistCard(it) }) }
            if (weds.isNotEmpty()) { section(results, "Weddings"); shelf(results, weds.take(10).map { weddingCard(it) }) }
        }
        run()
        input.setOnEditorActionListener { _, _, _ -> run(); true }
        input.addTextChangedListener(object : android.text.TextWatcher {
            override fun afterTextChanged(t: android.text.Editable?) {
                searchDebounce?.let { ui.removeCallbacks(it) }
                searchDebounce = Runnable { run() }
                ui.postDelayed(searchDebounce!!, 160)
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
        texts.addView(tv(title, DS.T_TITLE, if (danger) DS.ERROR else Color.WHITE))
        if (sub != null) texts.addView(tv(sub, DS.T_SUB, MUT, false, 2).apply { setPadding(0, dp(3), 0, 0) })
        r.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        if (click != null) {
            r.addView(IconView(this, Icon.CHEVRON_RIGHT, MUT, 20))
            r.foreground = ripple(); r.contentDescription = title; r.safeClick { click() }
        }
        card.addView(r)
    }
    private fun cardDivider(card: LinearLayout) =
        card.addView(divider().apply { (layoutParams as LinearLayout.LayoutParams).setMargins(dp(62), 0, 0, 0) })
    private fun showSettings(push: Boolean = true) { if (push) pushBack(); closeOverlays(); page { l ->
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
                    controller?.stop(); controller?.clearMediaItems(); queue = emptyList(); refreshMini()
                    presenceTimer?.let { ui.removeCallbacks(it) }
                    exec.execute { api.signOut() }; user = null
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
        if (i >= 0) playQueue(list, i) else playQueue(listOf(s) + list, 0)
    }
    private var playRetries = 0
    private fun playQueue(list: List<Song>, start: Int) {
        if (list.isEmpty() || start !in list.indices) return
        try {
            closeOverlays()
            queue = list; queueIndex = start; pendingSong = list[start]; videoMode = list[start].isVideo; retriedId = null
            val c = controller ?: run { initPlayer()
                if (playRetries++ < 3) ui.postDelayed({ playQueue(list, start) }, 800)
                else { playRetries = 0; toast("Player could not start. Close and reopen the app.") }; return }
            playRetries = 0
            // Small window only: handing the player 70 items at once on a
            // small phone can kill the app before the song even starts.
            windowStart = maxOf(0, start - 3); windowEnd = minOf(list.size, start + 12)
            c.setMediaItems(list.subList(windowStart, windowEnd).map { mediaItem(it) }, start - windowStart, 0)
            c.shuffleModeEnabled = shuffleOn; c.repeatMode = repeatMode
            c.volume = 1f; c.prepare(); c.play(); refreshMini()
        } catch (e: Throwable) {
            toast("This song could not play. Try again.")
        }
    }
    private fun extendWindow() {
        val c = controller ?: return
        if (queue.isEmpty()) return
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
        val s = currentSong()
        if (s == null || playerOverlay != null) { mini.visibility = View.GONE; return }
        mini.visibility = View.VISIBLE; mini.removeAllViews(); mini.translationY = 0f; mini.alpha = 1f
        mini.contentDescription = "Now playing: ${cleanTitle(s.title)} by ${s.artist}" +
            if (controller?.isPlaying == true) " (playing)" else " (paused)"
        val progTrack = FrameLayout(this); progTrack.setBackgroundColor(DS.DIVIDER)
        progTrack.layoutParams = LinearLayout.LayoutParams(-1, dp(2))
        val prog = View(this); prog.setBackgroundColor(RED)
        prog.layoutParams = FrameLayout.LayoutParams(0, -1)
        progTrack.addView(prog); miniProgress = prog
        mini.addView(progTrack)
        val row = LinearLayout(this); row.orientation = LinearLayout.HORIZONTAL; row.gravity = Gravity.CENTER_VERTICAL
        row.layoutDirection = View.LAYOUT_DIRECTION_LTR
        row.setPadding(dp(10), dp(7), dp(4), dp(7)); row.minimumHeight = dp(DS.MINI_H)
        row.contentDescription = "Now playing: ${cleanTitle(s.title)} by ${s.artist}"
        row.addView(img(s.coverUrl, 48, 48, DS.R_THUMB, s.title, if (s.isVideo) Icon.VIDEO else Icon.MUSIC))
        val texts = LinearLayout(this); texts.orientation = LinearLayout.VERTICAL; texts.setPadding(dp(11), 0, dp(4), 0)
        texts.addView(tv(cleanTitle(s.title), DS.T_TITLE, Color.WHITE))
        texts.addView(tv(s.artist, DS.T_SUB, MUT).apply { setPadding(0, dp(2), 0, 0) })
        row.addView(texts, LinearLayout.LayoutParams(0, -2, 1f))
        val playing = controller?.isPlaying == true
        row.addView(iconBtn(if (playing) Icon.PAUSE else Icon.PLAY, 26,
            desc = if (playing) "Pause" else "Play") {
            if (controller?.isPlaying == true) controller?.pause() else { controller?.volume = 1f; controller?.play() }
            ui.postDelayed({ refreshMini() }, 120)
        })
        row.addView(iconBtn(Icon.NEXT, 24, desc = "Next song") { controller?.seekToNextMediaItem() })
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
                                    controller?.stop(); controller?.clearMediaItems()
                                    queue = emptyList(); mini.translationY = 0f; mini.alpha = 1f; refreshMini()
                                }.start() }
                        dx < -dp(64) -> { mini.translationY = 0f; controller?.seekToNextMediaItem() }
                        dx > dp(64) -> { mini.translationY = 0f; controller?.seekToPreviousMediaItem() }
                        else -> mini.animate().translationY(0f).setDuration(160).start()
                    }
                    true }
                else -> true
            }
        }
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
                        val lp = prog.layoutParams
                        lp.width = (parentW * c.currentPosition / c.duration).toInt()
                        prog.layoutParams = lp
                    }
                }
                if (mini.visibility == View.VISIBLE) ui.postDelayed(this, 500)
            }
        }
        ui.post(miniTicker!!)
    }

    private var playerViews: MutableMap<String, View> = mutableMapOf()
    private var playerTickGen = 0
    private fun matchingVideo(s: Song): Song? =
        if (s.isVideo) s else Catalog.songs.firstOrNull { it.isVideo && norm(it.title) == norm(s.title) && norm(it.artist) == norm(s.artist) }
    private fun openPlayer(animate: Boolean = true) {
        val s = currentSong() ?: return
        playerOverlay?.let { root.removeView(it) }
        val overlay = FrameLayout(this); overlay.setBackgroundColor(BG); playerOverlay = overlay
        overlay.contentDescription = "Player: ${cleanTitle(s.title)} by ${s.artist}"
        overlay.layoutDirection = View.LAYOUT_DIRECTION_LTR
        val scroll = ScrollView(this); scroll.overScrollMode = View.OVER_SCROLL_NEVER
        val l = LinearLayout(this); l.orientation = LinearLayout.VERTICAL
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
                        (dy > dp(110) || (dy > dp(48) && vy > 900)) && abs(dy) > abs(dx) ->
                            overlay.animate().translationY(overlay.height.toFloat()).alpha(0.2f).setDuration(180)
                                .withEndAction {
                                    playerOverlay = null; root.removeView(overlay); refreshMini()
                                }.start()
                        dx < -dp(64) && abs(dx) > abs(dy) -> {
                            art.animate().translationX(-dp(60).toFloat()).alpha(0.3f).setDuration(140)
                                .withEndAction { art.translationX = 0f; art.alpha = 1f }.start()
                            controller?.seekToNextMediaItem() }
                        dx > dp(64) && abs(dx) > abs(dy) -> {
                            art.animate().translationX(dp(60).toFloat()).alpha(0.3f).setDuration(140)
                                .withEndAction { art.translationX = 0f; art.alpha = 1f }.start()
                            controller?.seekToPreviousMediaItem() }
                        abs(dx) < dp(12) && abs(dy) < dp(12) -> {
                            val wasPlaying = controller?.isPlaying == true
                            if (wasPlaying) controller?.pause() else { controller?.volume = 1f; controller?.play() }
                            flashIcon.set(if (wasPlaying) Icon.PAUSE else Icon.PLAY, Color.WHITE)
                            flash.alpha = 1f; flash.scaleX = 0.85f; flash.scaleY = 0.85f
                            flash.animate().alpha(0f).scaleX(1.15f).scaleY(1.15f).setDuration(420).start()
                            ui.postDelayed({ refreshPlayer() }, 120) }
                        else -> {
                            overlay.animate().translationY(0f).alpha(1f).setDuration(170).start()
                            art.animate().translationX(0f).setDuration(170).start() }
                    }; true }
                else -> true
            }
        }
        art.contentDescription = "Cover: ${cleanTitle(s.title)}"
        l.addView(art)
        val title = tv(cleanTitle(s.title), 20f, Color.WHITE, true, 2).apply {
            setPadding(0, dp(22), 0, 0); gravity = Gravity.START or Gravity.TOP }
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
            else { disliked.add(s.id); liked.remove(s.id); sync(); controller?.seekToNextMediaItem() } }
        action(if (saved.contains(s.id)) Icon.BOOKMARK_FILL else Icon.BOOKMARK,
            if (saved.contains(s.id)) "Saved" else "Save", saved.contains(s.id)) {
            if (saved.contains(s.id)) saved.remove(s.id) else saved.add(s.id); sync(); openPlayer(false) }
        action(Icon.DOWNLOAD, if (downloaded.contains(s.id) && Downloads.has(this, s.id)) "Downloaded" else "Download",
            downloaded.contains(s.id)) { downloadSong(s) }
        actions.addView(arow); l.addView(actions)
        val seek = SeekBar(this); seek.max = 1000; seek.contentDescription = "Seek"
        seek.setPadding(0, dp(18), 0, 0)
        seek.progressTintList = android.content.res.ColorStateList.valueOf(Color.WHITE)
        seek.progressBackgroundTintList = android.content.res.ColorStateList.valueOf(Color.parseColor("#4D4D4D"))
        seek.thumbTintList = android.content.res.ColorStateList.valueOf(Color.WHITE)
        val times = LinearLayout(this); times.orientation = LinearLayout.HORIZONTAL
        times.setPadding(0, dp(6), 0, 0)
        val pos = tv("0:00", DS.T_CAPTION, MUT).apply { contentDescription = "Playback position" }
        val dur = tv("--:--", DS.T_CAPTION, MUT).apply { contentDescription = "Song duration" }
        times.addView(pos, LinearLayout.LayoutParams(0, -2, 1f)); times.addView(dur)
        l.addView(seek); l.addView(times)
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
        controls.addView(iconBtn(Icon.PREV, 32, desc = "Previous song") { controller?.seekToPreviousMediaItem() },
            LinearLayout.LayoutParams(0, -2, 1f))
        val playBox = FrameLayout(this); playBox.background = bg(Color.WHITE, 36)
        playBox.layoutParams = LinearLayout.LayoutParams(dp(72), dp(72))
        val playIcon = IconView(this, if (controller?.isPlaying == true) Icon.PAUSE else Icon.PLAY, Color.BLACK, 34)
        playBox.addView(playIcon, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        playBox.contentDescription = if (controller?.isPlaying == true) "Pause" else "Play"
        playBox.safeClick {
            if (controller?.isPlaying == true) controller?.pause()
            else { controller?.volume = 1f; controller?.play() }
            ui.postDelayed({ refreshPlayer() }, 120)
        }
        controls.addView(playBox); playerViews["playIcon"] = playIcon; playerViews["playBox"] = playBox
        controls.addView(iconBtn(Icon.NEXT, 32, desc = "Next song") { controller?.seekToNextMediaItem() },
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
        section(l, "Up next", inset = 0)
        val upNext = queue.drop(queueIndex + 1).take(20)
        if (upNext.isEmpty()) l.addView(tv("Nothing up next", DS.T_BODY, MUT).apply { setPadding(dp(2), 0, 0, 0) })
        upNext.forEach { l.addView(songRow(it, queue, it.artist, inset = 0)) }
        scroll.addView(l); overlay.addView(scroll, FrameLayout.LayoutParams(-1, -1))
        root.addView(overlay, FrameLayout.LayoutParams(-1, -1))
        if (animate) {
            overlay.translationY = dp(600).toFloat()
            overlay.animate().translationY(0f).setDuration(240)
                .setInterpolator(android.view.animation.DecelerateInterpolator()).start()
        }
        refreshMini(); tickPlayer()
    }
    private fun closePlayer() {
        val o = playerOverlay ?: return
        playerOverlay = null
        o.animate().translationY(o.height.toFloat()).setDuration(200)
            .withEndAction { root.removeView(o); refreshMini() }.start()
    }
    private fun fmtMs(ms: Long): String { if (ms <= 0) return "0:00"; val s = ms / 1000; return "%d:%02d".format(s / 60, s % 60) }
    private fun tickPlayer() {
        val gen = ++playerTickGen
        tickPlayerLoop(gen)
    }
    private fun tickPlayerLoop(gen: Int) {
        if (playerOverlay == null || gen != playerTickGen) return
        val c = controller
        (playerViews["seek"] as? SeekBar)?.let { if (c != null && c.duration > 0 && !it.isPressed)
            it.progress = (c.currentPosition * 1000 / c.duration).toInt() }
        (playerViews["pos"] as? TextView)?.text = fmtMs(c?.currentPosition ?: 0)
        val durMs = if (c != null && c.duration > 0) c.duration else (currentSong()?.duration?.times(1000) ?: 0)
        (playerViews["dur"] as? TextView)?.text = if (durMs > 0) fmtMs(durMs) else "--:--"
        ui.postDelayed({ tickPlayerLoop(gen) }, 500)
    }
    private fun refreshPlayer() {
        if (playerOverlay == null) return
        val s = currentSong() ?: return
        (playerViews["playIcon"] as? IconView)?.set(
            if (controller?.isPlaying == true) Icon.PAUSE else Icon.PLAY, Color.BLACK)
        playerViews["playBox"]?.contentDescription =
            if (controller?.isPlaying == true) "Pause" else "Play"
        if ((playerViews["title"] as? TextView)?.text != cleanTitle(s.title)) openPlayer(false)
    }
    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        val overlay = (0 until root.childCount).map { root.getChildAt(it) }.lastOrNull { it.tag == "overlay" }
        when {
            overlay != null -> root.removeView(overlay)
            playerOverlay != null -> closePlayer()
            backStack.isNotEmpty() -> goBack()
            tab != "home" -> showTab("home")
            else -> super.onBackPressed()
        }
    }
    private fun checkUpdates(manual: Boolean) {
        // Debug/QA builds must not pop the update dialog over the UI under
        // test; a manual check from Settings still works in every build.
        if (!manual && BuildConfig.DEBUG) return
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
}
