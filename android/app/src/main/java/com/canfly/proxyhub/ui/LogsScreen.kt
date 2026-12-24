package com.canfly.proxyhub.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.canfly.proxyhub.core.LogLine
import com.canfly.proxyhub.core.VpnState
import com.canfly.proxyhub.ui.theme.TextMuted
import com.canfly.proxyhub.ui.theme.TextMain

@Composable
fun LogsScreen(onMessage: (String) -> Unit) {
    val logs by VpnState.logs.collectAsState()
    var level by remember { mutableStateOf("all") }
    var paused by remember { mutableStateOf(false) }
    var frozen by remember { mutableStateOf<List<LogLine>>(emptyList()) }
    LaunchedEffect(logs, paused) {
        if (!paused) frozen = logs
    }
    val source = if (paused) frozen else logs
    val shown = source.filter { level == "all" || it.level == level }
    val clipboard = LocalClipboardManager.current

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                "Логи",
                style = MaterialTheme.typography.headlineMedium,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = {
                val text = shown.joinToString("\n") { "${fmtTime(it.ts)} [${it.level}] ${it.msg}" }
                clipboard.setText(AnnotatedString(text))
                onMessage("Логи скопированы")
            }) { Text("Копировать") }
            TextButton(onClick = {
                VpnState.clearLogs()
                frozen = emptyList()
            }) { Text("Очистить") }
        }

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            val levels = listOf(
                "all" to "Все",
                "error" to "Ошибки",
                "warn" to "Предупреждения",
                "info" to "Инфо",
                "debug" to "Отладка",
            )
            levels.forEach { (key, label) ->
                FilterChip(
                    selected = level == key,
                    onClick = { level = key },
                    label = { Text(label) },
                )
            }
        }

        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Пауза", color = TextMuted, fontSize = 12.sp)
            Spacer(Modifier.width(8.dp))
            Switch(checked = paused, onCheckedChange = { paused = it })
            Spacer(Modifier.weight(1f))
            Text("${shown.size} записей", color = TextMuted, fontSize = 12.sp)
        }

        if (shown.isEmpty()) {
            Text("Логов пока нет", color = TextMuted)
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            itemsIndexed(shown) { _, line ->
                Row {
                    Text(
                        fmtTime(line.ts),
                        color = TextMuted,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(
                        line.msg,
                        color = levelColor(line.level),
                        fontSize = 12.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
        }
    }
}
