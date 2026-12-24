package com.canfly.proxyhub.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.canfly.proxyhub.ui.theme.Line
import com.canfly.proxyhub.ui.theme.Panel
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@Composable
fun PanelCard(
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {
    Column(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(Panel)
            .border(1.dp, Line, RoundedCornerShape(16.dp))
            .padding(16.dp),
        content = content,
    )
}

fun fmtRate(bytesPerSecond: Long): String {
    val n = bytesPerSecond.coerceAtLeast(0)
    return when {
        n >= 1_000_000_000 -> String.format(Locale.US, "%.2f ГБ/с", n / 1e9)
        n >= 1_000_000 -> String.format(Locale.US, "%.1f МБ/с", n / 1e6)
        n >= 1_000 -> "${n / 1000} КБ/с"
        else -> "$n Б/с"
    }
}

fun fmtTime(ts: Long): String = SimpleDateFormat("HH:mm:ss", Locale("ru")).format(Date(ts))

fun levelColor(level: String): Color = when (level) {
    "error" -> Color(0xFFFF8989)
    "warn" -> Color(0xFFEFBD74)
    "debug" -> Color(0xFF909BAA)
    else -> Color(0xFFF1F4F8)
}
