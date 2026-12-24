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
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.canfly.proxyhub.BuildConfig
import com.canfly.proxyhub.core.VpnState
import com.canfly.proxyhub.storage.AppRepository
import com.canfly.proxyhub.ui.theme.TextMuted
import io.nekohasekai.libbox.Libbox

@Composable
fun SettingsScreen(
    repo: AppRepository,
    onMessage: (String) -> Unit,
) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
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
            Text("О приложении", fontWeight = FontWeight.SemiBold)
            Text("ProxyHub ${BuildConfig.VERSION_NAME}", fontSize = 13.sp)
            Text("Ядро: sing-box $coreVersion", fontSize = 13.sp)
            Text("Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})", fontSize = 13.sp)
            Text("${Build.MANUFACTURER} ${Build.MODEL}", fontSize = 13.sp)
            Spacer(Modifier.width(4.dp))
            Text(
                "Лицензия Android-версии: GPL-3.0. Исходный код: github.com/Canfly/proxyhub",
                color = TextMuted,
                fontSize = 12.sp,
            )
        }

        PanelCard {
            Text("Диагностика", fontWeight = FontWeight.SemiBold)
            TextButton(onClick = {
                val lines = VpnState.logs.value
                val text = lines.joinToString("\n") { "${fmtTime(it.ts)} [${it.level}] ${it.msg}" }
                clipboard.setText(AnnotatedString(text))
                onMessage("Логи скопированы (${lines.size})")
            }) { Text("Скопировать все логи") }
        }
    }
}
