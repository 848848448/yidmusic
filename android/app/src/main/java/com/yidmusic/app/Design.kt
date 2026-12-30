package com.yidmusic.app

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.recyclerview.widget.RecyclerView

// ---- YidMusic design system (YouTube Music proportions) ----
// One spacing scale, one type scale, one radius scale, one icon set.
// Every screen builds from these tokens only — no ad-hoc sizes.
object DS {
    val BG = Color.parseColor("#030303")
    val SURFACE = Color.parseColor("#1D1D1D")
    val SURFACE2 = Color.parseColor("#272727")
    val DIVIDER = Color.parseColor("#2A2A2A")
    val TEXT = Color.WHITE
    val MUTED = Color.parseColor("#AAAAAA")
    val FAINT = Color.parseColor("#717171")
    val RED = Color.parseColor("#FF0033")
    val ERROR = Color.parseColor("#FF6B81")

    // spacing (dp): 4 / 8 / 12 / 16 / 20 / 24 / 32
    const val PAGE = 16          // page side padding
    const val GAP = 12           // between cards in a shelf/grid
    const val SECTION_TOP = 24   // above a section header
    const val SECTION_BOT = 12   // below a section header

    // type (sp)
    const val T_DISPLAY = 28f
    const val T_SECTION = 20f
    const val T_TITLE = 15f
    const val T_BODY = 14f
    const val T_SUB = 13f
    const val T_CAPTION = 12f
    const val T_NAV = 11f

    // radii (dp)
    const val R_CARD = 10
    const val R_THUMB = 8
    const val R_CHIP = 8
    const val R_PILL = 24
    const val R_SHEET = 16

    const val ROW_H = 64         // song row height
    const val THUMB = 52         // song row thumbnail
    const val NAV_H = 64
    const val MINI_H = 64
}

enum class Icon {
    HOME, SAMPLES, COMPASS, LIBRARY, SEARCH, MORE_VERT, HEART, HEART_FILL,
    THUMB_DOWN, DOWNLOAD, PLUS, CHECK, PERSON, DISC, BACK, CLOSE,
    CHEVRON_DOWN, CHEVRON_RIGHT, SHUFFLE, PREV, NEXT, REPEAT, REPEAT_ONE,
    PAUSE, PLAY, CLOCK, MUSIC, GEAR, EYE, EYE_OFF, BOOKMARK, BOOKMARK_FILL,
    VIDEO, RINGS, CHAT, SHIELD, LOGOUT, REFRESH, INFO, ALERT, RADIO, LIST,
    BELL, CAR, MOON, SHARE, MIC, LOCK, SMILE, CROWN, CHART, SLIDERS, STAR, FLAME, SCISSORS, USERS
}

// Modern line icons drawn on a 24-unit grid, 1.8-unit stroke, round caps —
// the same visual language on every screen (no unicode glyphs, whose size
// and baseline wander from font to font).
class IconView(ctx: Context, var icon: Icon, var color: Int = DS.TEXT, sizeDp: Int = 24) : View(ctx) {
    private val sizePx = (sizeDp * ctx.resources.displayMetrics.density).toInt()
    private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
    }
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    init { layoutDirection = LAYOUT_DIRECTION_LTR }
    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(sizePx, sizePx)
    fun set(icon: Icon, color: Int = this.color) { this.icon = icon; this.color = color; invalidate() }

    override fun onDraw(c: Canvas) {
        val s = width / 24f
        fun x(v: Float) = v * s
        stroke.color = color; stroke.strokeWidth = 1.8f * s
        fill.color = color
        fun line(x1: Float, y1: Float, x2: Float, y2: Float) = c.drawLine(x(x1), x(y1), x(x2), x(y2), stroke)
        fun circle(cx: Float, cy: Float, r: Float, p: Paint = stroke) = c.drawCircle(x(cx), x(cy), x(r), p)
        fun rect(l: Float, t: Float, r: Float, b: Float, rad: Float, p: Paint = stroke) =
            c.drawRoundRect(RectF(x(l), x(t), x(r), x(b)), x(rad), x(rad), p)
        fun path(p: Paint = stroke, block: Path.() -> Unit) {
            val path = Path(); path.block(); c.drawPath(path, p)
        }
        fun Path.m(xv: Float, yv: Float) = moveTo(x(xv), x(yv))
        fun Path.l(xv: Float, yv: Float) = lineTo(x(xv), x(yv))
        fun Path.q(cx: Float, cy: Float, xv: Float, yv: Float) = quadTo(x(cx), x(cy), x(xv), x(yv))
        fun playTriangle(cx: Float, cy: Float, r: Float) = path(fill) {
            m(cx - r * 0.62f, cy - r); l(cx + r * 0.95f, cy); l(cx - r * 0.62f, cy + r); close()
        }
        fun heart(filled: Boolean) = path(if (filled) fill else stroke) {
            m(12f, 20f)
            q(4f, 14.5f, 4f, 9.2f); q(4f, 5.5f, 7.6f, 5.5f); q(10.4f, 5.5f, 12f, 8f)
            q(13.6f, 5.5f, 16.4f, 5.5f); q(20f, 5.5f, 20f, 9.2f); q(20f, 14.5f, 12f, 20f); close()
        }
        when (icon) {
            Icon.HOME -> path { m(4f, 11f); l(12f, 4f); l(20f, 11f); m(6f, 9.5f); l(6f, 20f); l(18f, 20f); l(18f, 9.5f) }
            Icon.SAMPLES -> { rect(5f, 3.5f, 19f, 20.5f, 4f); playTriangle(12f, 12f, 3.4f) }
            Icon.COMPASS -> { circle(12f, 12f, 8.5f); path { m(15.5f, 8.5f); l(13.2f, 13.2f); l(8.5f, 15.5f); l(10.8f, 10.8f); close() } }
            Icon.LIBRARY -> path { m(5f, 4f); l(5f, 20f); m(10f, 4f); l(10f, 20f); m(14.5f, 5f); l(18.5f, 19.5f) }
            Icon.SEARCH -> { circle(11f, 11f, 6.5f); line(16f, 16f, 20.5f, 20.5f) }
            Icon.MORE_VERT -> { circle(12f, 5.5f, 1.35f, fill); circle(12f, 12f, 1.35f, fill); circle(12f, 18.5f, 1.35f, fill) }
            Icon.HEART -> heart(false)
            Icon.HEART_FILL -> heart(true)
            Icon.THUMB_DOWN -> path {
                m(7f, 11f); l(7f, 20f); m(7f, 12.5f); l(3.5f, 12.5f); l(3.5f, 20f); l(7f, 20f)
                m(7f, 11f); q(9f, 5f, 11f, 4f); q(13f, 4f, 12.6f, 8f); l(12.3f, 10f); l(18f, 10f)
                q(20f, 10f, 19.4f, 12.4f); l(17.8f, 18.2f); q(17.4f, 20f, 15.6f, 20f); l(7f, 20f)
            }
            Icon.DOWNLOAD -> path { m(12f, 4f); l(12f, 15f); m(7f, 10.5f); l(12f, 15.5f); l(17f, 10.5f); m(4.5f, 19.5f); l(19.5f, 19.5f) }
            Icon.PLUS -> path { m(12f, 5f); l(12f, 19f); m(5f, 12f); l(19f, 12f) }
            Icon.CHECK -> path { m(5f, 12.5f); l(10f, 17.5f); l(19f, 6.5f) }
            Icon.PERSON -> { circle(12f, 8f, 3.8f); path { m(5f, 20f); q(5.5f, 14.5f, 12f, 14.5f); q(18.5f, 14.5f, 19f, 20f) } }
            Icon.DISC -> { circle(12f, 12f, 8.5f); circle(12f, 12f, 2.6f) }
            Icon.BACK -> path { m(19f, 12f); l(5f, 12f); m(11f, 6f); l(5f, 12f); l(11f, 18f) }
            Icon.CLOSE -> path { m(6f, 6f); l(18f, 18f); m(18f, 6f); l(6f, 18f) }
            Icon.CHEVRON_DOWN -> path { m(6f, 9f); l(12f, 15f); l(18f, 9f) }
            Icon.CHEVRON_RIGHT -> path { m(9f, 6f); l(15f, 12f); l(9f, 18f) }
            Icon.SHUFFLE -> path {
                m(4f, 7f); l(8f, 7f); q(11f, 7f, 13f, 10f); q(15f, 13f, 17.5f, 13f); l(20f, 13f)
                m(17f, 10f); l(20f, 13f); l(17f, 16f)
                m(4f, 17f); l(8f, 17f); q(11f, 17f, 13f, 14f)
                m(15.5f, 11f); q(16.5f, 10f, 17.5f, 10f); l(20f, 10f)
                m(17f, 7f); l(20f, 10f); l(17f, 13f)
            }
            Icon.PREV -> { path(fill) { m(18f, 6f); l(9f, 12f); l(18f, 18f); close() }; line(6f, 6f, 6f, 18f) }
            Icon.NEXT -> { path(fill) { m(6f, 6f); l(15f, 12f); l(6f, 18f); close() }; line(18f, 6f, 18f, 18f) }
            Icon.REPEAT, Icon.REPEAT_ONE -> {
                path {
                    m(17f, 4.5f); l(20f, 7.5f); l(17f, 10.5f)
                    m(20f, 7.5f); l(8f, 7.5f); q(5f, 7.5f, 5f, 11f); l(5f, 13f)
                    m(7f, 13.5f); l(4f, 16.5f); l(7f, 19.5f)
                    m(4f, 16.5f); l(16f, 16.5f); q(19f, 16.5f, 19f, 13f); l(19f, 11f)
                }
                if (icon == Icon.REPEAT_ONE) {
                    val tp = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = color; textSize = x(7f); textAlign = Paint.Align.CENTER
                        typeface = android.graphics.Typeface.DEFAULT_BOLD
                    }
                    c.drawText("1", x(12f), x(14.6f), tp)
                }
            }
            Icon.PAUSE -> { rect(6.5f, 5f, 10f, 19f, 1.2f, fill); rect(14f, 5f, 17.5f, 19f, 1.2f, fill) }
            Icon.PLAY -> playTriangle(12.5f, 12f, 6.5f)
            Icon.CLOCK -> { circle(12f, 12f, 8.5f); path { m(12f, 7.5f); l(12f, 12f); l(15.5f, 14f) } }
            Icon.MUSIC -> path {
                m(9f, 18.5f); l(9f, 6f); l(19f, 4f); l(19f, 16.5f)
                m(9f, 9f); l(19f, 7f)
            }.also { circle(6.6f, 18.5f, 2.5f); circle(16.6f, 16.5f, 2.5f) }
            Icon.GEAR -> {
                circle(12f, 12f, 3.2f)
                for (i in 0 until 8) {
                    val a = Math.toRadians(i * 45.0)
                    line(12f + 6.2f * Math.cos(a).toFloat(), 12f + 6.2f * Math.sin(a).toFloat(),
                         12f + 8.6f * Math.cos(a).toFloat(), 12f + 8.6f * Math.sin(a).toFloat())
                }
            }
            Icon.EYE -> { path { m(3f, 12f); q(7f, 5.5f, 12f, 5.5f); q(17f, 5.5f, 21f, 12f); q(17f, 18.5f, 12f, 18.5f); q(7f, 18.5f, 3f, 12f); close() }; circle(12f, 12f, 3f) }
            Icon.EYE_OFF -> {
                path { m(4f, 5f); q(8f, 6f, 12f, 6f); q(17f, 6f, 21f, 12f); q(17.5f, 17f, 13.5f, 18.2f)
                       m(10.5f, 18.2f); q(6.5f, 17.5f, 3f, 12f); q(4.5f, 9.5f, 6.5f, 7.8f) }
                line(4f, 20f, 20f, 4f)
            }
            Icon.BOOKMARK, Icon.BOOKMARK_FILL -> path(if (icon == Icon.BOOKMARK_FILL) fill else stroke) {
                m(7f, 4f); l(17f, 4f); l(17f, 20f); l(12f, 15.5f); l(7f, 20f); close()
            }
            Icon.VIDEO -> { rect(3.5f, 6f, 20.5f, 18f, 3f); playTriangle(12f, 12f, 3f) }
            Icon.RINGS -> { circle(9.5f, 14f, 5.5f); circle(15.5f, 10f, 5.5f) }
            Icon.CHAT -> path { m(4f, 5f); l(20f, 5f); q(21f, 5f, 21f, 6f); l(21f, 15f); q(21f, 16f, 20f, 16f); l(9f, 16f); l(4.5f, 20f); l(4.5f, 6f); q(4.5f, 5f, 4f, 5f); close() }
            Icon.SHIELD -> path { m(12f, 3.5f); l(19f, 6f); l(19f, 12f); q(19f, 17.5f, 12f, 20.5f); q(5f, 17.5f, 5f, 12f); l(5f, 6f); close() }
            Icon.LOGOUT -> path { m(15f, 5f); l(19f, 5f); q(20f, 5f, 20f, 6f); l(20f, 18f); q(20f, 19f, 19f, 19f); l(15f, 19f)
                                  m(11f, 8f); l(7f, 12f); l(11f, 16f); m(7f, 12f); l(16f, 12f) }
            Icon.REFRESH -> path {
                m(19.5f, 12f); q(19f, 5.5f, 12.5f, 5f); q(6f, 4.5f, 4.8f, 10f)
                m(4.5f, 5f); l(4.8f, 10f); l(9.5f, 9.5f)
                m(4.5f, 12f); q(5f, 18.5f, 11.5f, 19f); q(18f, 19.5f, 19.2f, 14f)
                m(19.5f, 19f); l(19.2f, 14f); l(14.5f, 14.5f)
            }
            Icon.INFO -> { circle(12f, 12f, 8.5f); line(12f, 11f, 12f, 16.5f); circle(12f, 8f, 1.1f, fill) }
            Icon.ALERT -> { circle(12f, 12f, 8.5f); line(12f, 7.5f, 12f, 13.5f); circle(12f, 16.5f, 1.1f, fill) }
            Icon.RADIO -> { circle(12f, 12f, 1.6f, fill)
                path { m(8.5f, 15.5f); q(6f, 12f, 8.5f, 8.5f); m(15.5f, 8.5f); q(18f, 12f, 15.5f, 15.5f)
                       m(6f, 18f); q(2.5f, 12f, 6f, 6f); m(18f, 6f); q(21.5f, 12f, 18f, 18f) } }

            Icon.BELL -> { path { m(6f, 16f); q(6f, 7f, 12f, 7f); q(18f, 7f, 18f, 16f); l(19.5f, 18f); l(4.5f, 18f); close()
                                  m(12f, 7f); l(12f, 4.5f) }; path { m(10f, 20.5f); q(12f, 22f, 14f, 20.5f) } }
            Icon.CAR -> { path { m(4f, 16f); l(5.5f, 10f); q(6f, 8f, 8.5f, 8f); l(15.5f, 8f); q(18f, 8f, 18.5f, 10f); l(20f, 16f)
                                 m(3.5f, 16f); l(20.5f, 16f); l(20.5f, 19f); l(17.5f, 19f); m(6.5f, 19f); l(3.5f, 19f); l(3.5f, 16f)
                                 m(7f, 12.5f); l(17f, 12.5f) }; circle(7f, 16.8f, 1.1f, fill); circle(17f, 16.8f, 1.1f, fill) }
            Icon.MOON -> path { m(20f, 14.5f); q(16.5f, 19f, 11.5f, 19f); q(5f, 18.5f, 5f, 12f); q(5f, 5.5f, 11.5f, 5f); q(8f, 9f, 10.5f, 12f); q(13.5f, 15f, 20f, 14.5f); close() }
            Icon.SHARE -> { path { m(12f, 15f); l(12f, 4f); m(7.5f, 8f); l(12f, 3.5f); l(16.5f, 8f)
                                   m(5f, 12f); l(5f, 19f); q(5f, 20f, 6f, 20f); l(18f, 20f); q(19f, 20f, 19f, 19f); l(19f, 12f) } }
            Icon.MIC -> { rect(9.5f, 3.5f, 14.5f, 14f, 2.5f); path { m(6f, 11f); q(6f, 17f, 12f, 17f); q(18f, 17f, 18f, 11f); m(12f, 17f); l(12f, 20.5f); m(8.5f, 20.5f); l(15.5f, 20.5f) } }
            Icon.LOCK -> { rect(5.5f, 10.5f, 18.5f, 20f, 2f); path { m(8.5f, 10.5f); l(8.5f, 8f); q(8.5f, 4.5f, 12f, 4.5f); q(15.5f, 4.5f, 15.5f, 8f); l(15.5f, 10.5f) }; circle(12f, 15f, 1.4f, fill) }
            Icon.SMILE -> { circle(12f, 12f, 8.5f); circle(9f, 10f, 1f, fill); circle(15f, 10f, 1f, fill)
                            path { m(8f, 14.5f); q(12f, 17.5f, 16f, 14.5f) } }
            Icon.CROWN -> path { m(4f, 18f); l(3f, 8f); l(8.5f, 12f); l(12f, 5.5f); l(15.5f, 12f); l(21f, 8f); l(20f, 18f); close(); m(4.5f, 20.5f); l(19.5f, 20.5f) }
            Icon.CHART -> path { m(4f, 20f); l(20f, 20f); m(7f, 20f); l(7f, 13f); m(12f, 20f); l(12f, 8f); m(17f, 20f); l(17f, 11f) }
            Icon.SLIDERS -> { path { m(5f, 7f); l(19f, 7f); m(5f, 12f); l(19f, 12f); m(5f, 17f); l(19f, 17f) }
                              circle(15f, 7f, 2.2f); circle(9f, 12f, 2.2f); circle(16f, 17f, 2.2f) }
            Icon.STAR -> path { m(12f, 4f); l(14.6f, 9.6f); l(20.5f, 10.3f); l(16.2f, 14.2f); l(17.5f, 20f); l(12f, 17f); l(6.5f, 20f); l(7.8f, 14.2f); l(3.5f, 10.3f); l(9.4f, 9.6f); close() }
            Icon.FLAME -> path { m(12f, 3.5f); q(16f, 8f, 17.5f, 12f); q(18.5f, 16.5f, 15.5f, 19.5f); q(12f, 21.5f, 8.5f, 19.5f); q(5.5f, 16.5f, 7f, 12.5f); q(8f, 10f, 10f, 8f); q(10.5f, 11f, 12f, 12f); q(11.5f, 7.5f, 12f, 3.5f); close() }
            Icon.SCISSORS -> { circle(6.5f, 7f, 2.8f); circle(6.5f, 17f, 2.8f)
                               path { m(8.8f, 8.8f); l(20f, 18f); m(8.8f, 15.2f); l(20f, 6f) } }
            Icon.USERS -> { circle(9f, 8.5f, 3.4f); path { m(3f, 20f); q(3.5f, 14.8f, 9f, 14.8f); q(14.5f, 14.8f, 15f, 20f)
                            m(15.5f, 5.8f); q(18.5f, 6.5f, 18.5f, 9.5f); m(17.5f, 15.2f); q(20.5f, 16f, 21f, 20f) } }
            Icon.LIST -> path { m(9f, 6f); l(20f, 6f); m(9f, 12f); l(20f, 12f); m(9f, 18f); l(20f, 18f)
                                m(4.5f, 6f); l(4.6f, 6f); m(4.5f, 12f); l(4.6f, 12f); m(4.5f, 18f); l(4.6f, 18f) }
        }
    }
}

// Lazy list adapter: only visible rows are built, so long lists
// (albums / artists / weddings / samples) scroll smoothly.
class SimpleAdapter(
    private val count: Int,
    private val create: (Context) -> View,
    private val bind: (View, Int) -> Unit
) : RecyclerView.Adapter<SimpleAdapter.Holder>() {
    class Holder(val box: FrameLayout) : RecyclerView.ViewHolder(box)
    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): Holder {
        val box = FrameLayout(parent.context)
        box.layoutParams = RecyclerView.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        box.layoutDirection = View.LAYOUT_DIRECTION_LTR
        return Holder(box)
    }
    override fun onBindViewHolder(holder: Holder, position: Int) {
        try {
            holder.box.removeAllViews()
            val v = create(holder.box.context)
            holder.box.addView(v, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            bind(v, position)
        } catch (e: Throwable) {
            try { holder.box.removeAllViews() } catch (_: Throwable) {}
        }
    }
    override fun getItemCount() = count
}
