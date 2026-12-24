package com.canfly.proxyhub.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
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
import com.canfly.proxyhub.ui.theme.TextMuted
import com.canfly.proxyhub.vpn.ProxyVpnService

@Composable
fun NodesScreen(
    repo: AppRepository,
    nodes: List<NodeEntity>,
    onMessage: (String) -> Unit,
) {
    val context = LocalContext.current
    val status by VpnState.status.collectAsState()
    val latencies by VpnState.latencies.collectAsState()
    val selectedTag by repo.selectedTag.collectAsState()
    var query by remember { mutableStateOf("") }
    var sortByDelay by remember { mutableStateOf(false) }
    var onlyFavorites by remember { mutableStateOf(false) }
    var favoritesVersion by remember { mutableIntStateOf(0) }
    val favorites = remember(favoritesVersion) { repo.prefs.favorites }

    val filtered = remember(nodes, query, sortByDelay, onlyFavorites, favoritesVersion) {
        nodes.filter { node ->
            val matches = query.isBlank() ||
                node.tag.contains(query, ignoreCase = true) ||
                (node.server?.contains(query, ignoreCase = true) == true)
            val favOk = !onlyFavorites || node.tag in favorites
            matches && favOk
        }.let { list ->
            if (sortByDelay) {
                list.sortedWith(compareBy({ latencies[it.tag]?.delayMs ?: Int.MAX_VALUE }, { it.tag }))
            } else {
                list.sortedBy { it.tag.lowercase() }
            }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                "Узлы${if (nodes.isNotEmpty()) " (${filtered.size}/${nodes.size})" else ""}",
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.weight(1f),
            )
            Button(
                onClick = {
                    ProxyVpnService.probeAll(context)
                    onMessage("Проверка запущена")
                },
                enabled = status == VpnStatus.CONNECTED,
            ) { Text("Проверить все") }
        }
        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            placeholder = { Text("Поиск по названию или серверу…") },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = !sortByDelay,
                onClick = { sortByDelay = false },
                label = { Text("По названию") },
            )
            FilterChip(
                selected = sortByDelay,
                onClick = { sortByDelay = true },
                label = { Text("По задержке") },
            )
            FilterChip(
                selected = onlyFavorites,
                onClick = { onlyFavorites = !onlyFavorites },
                label = { Text("Избранные") },
            )
        }

        if (filtered.isEmpty()) {
            Text(
                if (nodes.isEmpty()) "Узлов пока нет. Добавьте подписку на вкладке «Подписки»." else "Ничего не найдено",
                color = TextMuted,
                modifier = Modifier.padding(top = 16.dp),
            )
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(filtered, key = { it.id }) { node ->
                val latency = latencies[node.tag]
                val isSelected = node.tag == selectedTag
                val unsupported = ConfigBuilder.parseXrayOutbound(node)?.let { ConfigBuilder.unsupportedReason(it) }
                val isFavorite = node.tag in favorites
                PanelCard(
                    modifier = Modifier.clickable {
                        if (unsupported != null) {
                            onMessage("Узел не поддерживается: $unsupported")
                        } else {
                            repo.selectNode(node.tag)
                            if (status == VpnStatus.CONNECTED) ProxyVpnService.select(context, node.tag)
                            onMessage("Выбран узел: ${node.tag}")
                        }
                    },
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(
                                node.tag,
                                fontWeight = if (isSelected) FontWeight.Bold else FontWeight.Normal,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Spacer(Modifier.height(2.dp))
                            Text(
                                "${node.protocol.orEmpty()} · ${node.server.orEmpty()}:${node.port ?: ""}",
                                color = TextMuted,
                                fontSize = 12.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (unsupported != null) {
                                Text(
                                    "не поддерживается: $unsupported",
                                    color = Amber,
                                    fontSize = 11.sp,
                                )
                            }
                        }
                        Spacer(Modifier.width(8.dp))
                        Column(horizontalAlignment = Alignment.End) {
                            when {
                                latency?.ok == true -> Text("${latency.delayMs} мс", color = Green, fontSize = 12.sp)
                                latency != null -> Text("нет ответа", color = Amber, fontSize = 12.sp)
                                else -> Text("—", color = TextMuted, fontSize = 12.sp)
                            }
                            if (isSelected) {
                                Text("выбран", color = Accent, fontSize = 11.sp)
                            }
                        }
                        TextButton(
                            onClick = {
                                if (isFavorite) repo.prefs.removeFavorite(node.tag)
                                else repo.prefs.addFavorite(node.tag)
                                favoritesVersion++
                            },
                        ) {
                            Text(if (isFavorite) "★" else "☆", fontSize = 20.sp, color = Amber)
                        }
                    }
                }
            }
        }
    }
}
