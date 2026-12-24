package com.canfly.proxyhub.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val Bg = Color(0xFF0C0E12)
val Panel = Color(0xFF14171D)
val Panel2 = Color(0xFF1A1E26)
val Panel3 = Color(0xFF242A35)
val Line = Color(0xFF272C35)
val TextMain = Color(0xFFF1F4F8)
val TextMuted = Color(0xFFA1AAB8)
val Accent = Color(0xFF78ADFF)
val Green = Color(0xFF46D6A0)
val Amber = Color(0xFFEFBD74)
val Red = Color(0xFFFF8989)

private val colors = darkColorScheme(
    primary = Accent,
    onPrimary = Color(0xFF0A1220),
    primaryContainer = Panel3,
    onPrimaryContainer = TextMain,
    secondary = Green,
    onSecondary = Color(0xFF062015),
    background = Bg,
    onBackground = TextMain,
    surface = Panel,
    onSurface = TextMain,
    surfaceVariant = Panel2,
    onSurfaceVariant = TextMuted,
    outline = Line,
    error = Red,
    onError = Color(0xFF2A0707),
)

@Composable
fun ProxyHubTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = colors, content = content)
}
