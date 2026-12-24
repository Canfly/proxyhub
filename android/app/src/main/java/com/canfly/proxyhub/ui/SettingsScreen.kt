package com.canfly.proxyhub.ui

import android.net.VpnService
import android.os.Build
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.canfly.proxyhub.BuildConfig
import com.canfly.proxyhub.core.ConfigBuilder
import com.canfly.proxyhub.core.VpnStatus
import com.canfly.proxyhub.monitor.Probe
import com.canfly.proxyhub.core.VpnState
import com.canfly.proxyhub.storage.AppRepository
import com.canfly.proxyhub.ui.theme.TextMuted
import com.canfly.proxyhub.updates.UpdateChecker
import io.nekohasekai.libbox.Libbox
import kotlinx.coroutines.launch

@Composable
fun SettingsScreen(
    repo: AppRepository,
    updates: UpdateChecker,
    onMessage: (String) -> Unit,
) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val links = LocalUriHandler.current
    val scope = rememberCoroutineScope()
    val updateEnabled by updates.enabled.collectAsState()
    val updateResult by updates.result.collectAsState()
    var checkingUpdates by remember { mutableStateOf(false) }
    var checking by remember { mutableStateOf(false) }
    var diagnosis by remember { mutableStateOf("") }
    val autoSwitch by repo.autoSwitch.collectAsState()
    var hwid by remember { mutableStateOf(repo.prefs.hwid) }
    var vpnPrepared by remember { mutableStateOf(VpnService.prepare(context) == null) }
    val coreVersion = remember { runCatching { Libbox.version() }.getOrNull() ?: "неизвестно" }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Настройки", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)

        PanelCard {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Авторезерв", fontWeight = FontWeight.SemiBold)
                    Text(
                        "Переключать узел на лучший живой после двух сбоев подряд",
                        color = TextMuted,
                        fontSize = 12.sp,
                    )
                }
                Spacer(Modifier.width(10.dp))
                Switch(checked = autoSwitch, onCheckedChange = { repo.setAutoSwitch(it) })
            }
        }

        PanelCard {
            Text("HWID", fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.width(4.dp))
            Text(hwid, fontFamily = FontFamily.Monospace, fontSize = 12.sp)
            Text(
                "Отправляется в заголовке x-hwid при загрузке подписок",
                color = TextMuted,
                fontSize = 12.sp,
            )
            Row {
                TextButton(onClick = {
                    clipboard.setText(AnnotatedString(hwid))
                    onMessage("HWID скопирован")
                }) { Text("Копировать") }
                TextButton(onClick = {
                    hwid = repo.prefs.resetHwid()
                    onMessage("HWID сброшен")
                }) { Text("Сбросить") }
            }
        }

        PanelCard {
            Text("VPN", fontWeight = FontWeight.SemiBold)
            Text(
                if (vpnPrepared) "Разрешение VPN выдано" else "Разрешение VPN будет запрошено при первом подключении",
                color = TextMuted,
                fontSize = 12.sp,
            )
            TextButton(onClick = {
                val intent = VpnService.prepare(context)
                if (intent != null) {
                    runCatching { context.startActivity(intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
                } else {
                    vpnPrepared = true
                    onMessage("Разрешение VPN уже выдано")
                }
            }) { Text("Запросить разрешение") }
        }

        PanelCard {
            val version = "ProxyHub ${BuildConfig.VERSION_NAME} (сборка ${BuildConfig.VERSION_CODE})"
            val system = "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})"
            Text("О программе", fontWeight = FontWeight.SemiBold)
            Text(version, fontSize = 13.sp)
            Text("Ядро — sing-box $coreVersion", fontSize = 13.sp)
            Text(system, fontSize = 13.sp)
            Text("${Build.MANUFACTURER} ${Build.MODEL}", fontSize = 13.sp)
            Text("Лицензия GPL-3.0", color = TextMuted, fontSize = 12.sp)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Проверять обновления автоматически", modifier = Modifier.weight(1f))
                Switch(checked = updateEnabled, onCheckedChange = updates::setEnabled)
            }
            TextButton(enabled = !checkingUpdates, onClick = {
                checkingUpdates = true
                scope.launch {
                    try {
                        updates.check(manual = true)
                    } finally {
                        checkingUpdates = false
                    }
                }
            }) { Text("Проверить обновления") }
            if (checkingUpdates) Text("Проверяем обновления…", fontSize = 13.sp)
            updateResult?.let { result ->
                val summary = when (result.status) {
                    "available" -> "Доступен ProxyHub ${result.tag.removePrefix("v")}."
                    "current" -> "Новой версии ProxyHub нет."
                    "no_release" -> "Опубликованного выпуска пока нет."
                    else -> "Не удалось проверить обновления."
                }
                Text("$summary Последняя проверка ${fmtTime(result.checkedAt)}.", fontSize = 13.sp)
                result.url?.let { url ->
                    TextButton(onClick = { links.openUri(url) }) { Text("Открыть выпуск") }
                }
                if (result.status == "available" && result.notes.isNotBlank()) {
                    Text(result.notes, fontSize = 12.sp)
                }
            }
            TextButton(onClick = { links.openUri("https://github.com/Canfly/proxyhub") }) {
                Text("Исходный код")
            }
            TextButton(onClick = { links.openUri("https://github.com/Canfly/proxyhub/releases") }) {
                Text("История выпусков")
            }
            TextButton(onClick = {
                val permission = if (VpnService.prepare(context) == null) "Разрешение VPN выдано" else "Разрешение VPN не выдано"
                clipboard.setText(AnnotatedString(listOf(version, system, "sing-box $coreVersion", permission).joinToString("\n")))
                onMessage("Сведения скопированы")
            }) { Text("Скопировать сведения") }
        }

        PanelCard {
            Text("Диагностика", fontWeight = FontWeight.SemiBold)
            TextButton(enabled = !checking, onClick = {
                checking = true
                diagnosis = "Проверяем подключение…"
                scope.launch {
                    try {
                        val tag = VpnState.currentTag.value
                        val session = VpnState.connectedSince.value
                        val active = VpnState.status.value == VpnStatus.CONNECTED
                        val permission = VpnService.prepare(context) == null
                        val primary = if (active && tag.isNotBlank()) Probe.probe(ConfigBuilder.SOCKS_PORT) else null
                        val secondary = if (active && tag.isNotBlank() && primary == null) {
                            Probe.probe(ConfigBuilder.SOCKS_PORT, url = "https://www.cloudflare.com/cdn-cgi/trace", expectedStatus = 200)
                        } else null
                        val result = when {
                            !permission -> "Разрешите VPN и подключитесь."
                            !active -> "Подключитесь, чтобы проверить доступность адресов."
                            tag.isBlank() -> "Выберите узел."
                            tag != VpnState.currentTag.value || session != VpnState.connectedSince.value ->
                                "Подключение изменилось. Повторите проверку."
                            primary != null -> "Текущий узел ответил за $primary мс."
                            secondary != null -> "Дополнительный адрес ответил за $secondary мс. Основной адрес недоступен."
                            else -> "Оба адреса недоступны. Проверьте резервный узел."
                        }
                        diagnosis = "sing-box $coreVersion\n$result"
                    } finally {
                        checking = false
                    }
                }
            }) { Text("Проверить подключение") }
            if (diagnosis.isNotEmpty()) Text(diagnosis, fontSize = 13.sp)
            TextButton(onClick = {
                val lines = VpnState.logs.value
                val text = lines.joinToString("\n") { "${fmtTime(it.ts)} [${it.level}] ${it.msg}" }
                clipboard.setText(AnnotatedString(text))
                onMessage("Логи скопированы (${lines.size})")
            }) { Text("Скопировать все логи") }
        }
    }
}
