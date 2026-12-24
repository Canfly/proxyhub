package com.canfly.proxyhub.ui

import android.app.Activity
import android.content.Context
import android.net.VpnService
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.canfly.proxyhub.core.ConfigBuilder
import com.canfly.proxyhub.core.VpnState
import com.canfly.proxyhub.core.VpnStatus
import com.canfly.proxyhub.storage.AppRepository
import com.canfly.proxyhub.storage.NodeEntity
import com.canfly.proxyhub.ui.theme.Accent
import com.canfly.proxyhub.ui.theme.Amber
import com.canfly.proxyhub.ui.theme.Green
import com.canfly.proxyhub.ui.theme.Panel
import com.canfly.proxyhub.ui.theme.Panel2
import com.canfly.proxyhub.ui.theme.Red
import com.canfly.proxyhub.ui.theme.TextMain
import com.canfly.proxyhub.ui.theme.TextMuted
import com.canfly.proxyhub.vpn.ProxyVpnService

@Composable
fun ConnectionScreen(
    repo: AppRepository,
    nodes: List<NodeEntity>,
    onMessage: (String) -> Unit,
) {
    val context = LocalContext.current
    val status by VpnState.status.collectAsState()
    val statusText by VpnState.statusText.collectAsState()
    val traffic by VpnState.traffic.collectAsState()
    val currentTag by VpnState.currentTag.collectAsState()
    val selectedTag by repo.selectedTag.collectAsState()
    val autoSwitch by repo.autoSwitch.collectAsState()
    val activeTag = if (status == VpnStatus.CONNECTED && currentTag.isNotEmpty()) currentTag else selectedTag
    val selectedNode = nodes.firstOrNull { it.tag == selectedTag }
    val unsupported = selectedNode?.let { node ->
        ConfigBuilder.parseXrayOutbound(node)?.let { ConfigBuilder.unsupportedReason(it) }
    }

    val startVpn: () -> Unit = {
        if (nodes.isEmpty()) {
            onMessage("Сначала добавьте подписку с узлами")
        } else {
            ProxyVpnService.start(context)
        }
    }
    val permissionLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        if (result.resultCode == Activity.RESULT_OK) startVpn() else onMessage("Разрешение VPN не выдано")
    }

    val onPower: () -> Unit = {
        when (status) {
            VpnStatus.CONNECTED, VpnStatus.CONNECTING -> ProxyVpnService.stop(context)
            else -> {
                if (nodes.isEmpty()) {
                    onMessage("Сначала добавьте подписку с узлами")
                } else {
                    val intent = VpnService.prepare(context)
                    if (intent != null) permissionLauncher.launch(intent) else startVpn()
                }
            }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text("Подключение", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
        PanelCard {
            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                val connected = status == VpnStatus.CONNECTED
                val busy = status == VpnStatus.CONNECTING || status == VpnStatus.DISCONNECTING
                val buttonColor = when (status) {
                    VpnStatus.CONNECTED -> Green
                    VpnStatus.CONNECTING -> Amber
                    VpnStatus.ERROR -> Red
                    else -> Panel2
                }
                Button(
                    onClick = onPower,
                    modifier = Modifier.size(180.dp),
                    shape = CircleShape,
                    colors = ButtonDefaults.buttonColors(containerColor = buttonColor),
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("⏻", fontSize = 44.sp, color = if (connected) Color(0xFF062015) else TextMain)
                        Spacer(Modifier.height(4.dp))
                        Text(
                            when (status) {
                                VpnStatus.CONNECTED -> "Отключить"
                                VpnStatus.CONNECTING -> "Подключение…"
                                VpnStatus.DISCONNECTING -> "Отключение…"
                                VpnStatus.ERROR -> "Повторить"
                                VpnStatus.DISCONNECTED -> "Подключить"
                            },
                            fontWeight = FontWeight.SemiBold,
                            color = if (connected) Color(0xFF062015) else TextMain,
                            textAlign = TextAlign.Center,
                        )
                        if (busy) {
                            Spacer(Modifier.height(2.dp))
                            Text("подождите", fontSize = 11.sp, color = if (connected) Color(0xFF062015) else TextMuted)
                        }
                    }
                }
            }
            Spacer(Modifier.height(14.dp))
            Text(
                statusText,
                modifier = Modifier.fillMaxWidth(),
                textAlign = TextAlign.Center,
                color = when (status) {
                    VpnStatus.CONNECTED -> Green
                    VpnStatus.ERROR -> Red
                    VpnStatus.CONNECTING -> Amber
                    else -> TextMuted
                },
                fontWeight = FontWeight.Medium,
            )
            if (status == VpnStatus.CONNECTED) {
                Spacer(Modifier.height(12.dp))
                Row(Modifier.fillMaxWidth()) {
                    Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("↓ Скачивание", color = TextMuted, fontSize = 12.sp)
                        Text(fmtRate(traffic.down), fontWeight = FontWeight.SemiBold)
                    }
                    Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("↑ Отдача", color = TextMuted, fontSize = 12.sp)
                        Text(fmtRate(traffic.up), fontWeight = FontWeight.SemiBold)
                    }
                }
            }
            if (unsupported != null) {
                Spacer(Modifier.height(10.dp))
                Text("Выбранный узел не поддерживается: $unsupported", color = Amber, fontSize = 12.sp)
            }
        }

        PanelCard {
            Text("Выбранный узел", color = TextMuted, fontSize = 12.sp)
            Spacer(Modifier.height(4.dp))
            Text(
                if (selectedNode != null) selectedNode.tag else "Узел не выбран",
                fontWeight = FontWeight.SemiBold,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            if (selectedNode != null) {
                Text(
                    "${selectedNode.protocol.orEmpty()} · ${selectedNode.server.orEmpty()}:${selectedNode.port ?: ""}",
                    color = TextMuted,
                    fontSize = 12.sp,
                )
            }
            if (status == VpnStatus.CONNECTED && activeTag.isNotEmpty() && activeTag != selectedTag) {
                Spacer(Modifier.height(4.dp))
                Text("Фактически активен: $activeTag", color = Accent, fontSize = 12.sp)
            }
        }

        PanelCard {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Авторезерв", fontWeight = FontWeight.SemiBold)
                    Text(
                        "Проверять выбранный узел каждые 12 секунд и переключаться на лучший живой при двух сбоях подряд",
                        color = TextMuted,
                        fontSize = 12.sp,
                    )
                }
                Spacer(Modifier.width(10.dp))
                Switch(checked = autoSwitch, onCheckedChange = { repo.setAutoSwitch(it) })
            }
        }

        PanelCard {
            Text("Как подключить приложения", fontWeight = FontWeight.SemiBold)
            Text(
                "После подключения весь трафик устройства идёт через выбранный узел. Отключить VPN можно этой же кнопкой или из уведомления.",
                color = TextMuted,
                fontSize = 12.sp,
            )
        }
    }
}
