package com.canfly.proxyhub.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.canfly.proxyhub.storage.AppRepository
import com.canfly.proxyhub.storage.SubEntity
import com.canfly.proxyhub.ui.theme.Green
import com.canfly.proxyhub.ui.theme.Red
import com.canfly.proxyhub.ui.theme.TextMuted
import kotlinx.coroutines.launch

@Composable
fun SubsScreen(
    repo: AppRepository,
    subs: List<SubEntity>,
    onMessage: (String) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var url by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var adding by remember { mutableStateOf(false) }
    var busyId by remember { mutableStateOf<Long?>(null) }
    var pendingDelete by remember { mutableStateOf<SubEntity?>(null) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Подписки", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
        PanelCard {
            Text("Добавить подписку", fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = url,
                onValueChange = { url = it },
                modifier = Modifier.fillMaxWidth(),
                label = { Text("Ссылка или конфигурация подписки") },
                placeholder = { Text("https://… или vless://… или Xray JSON") },
                minLines = 3,
                maxLines = 6,
            )
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = name,
                onValueChange = { name = it },
                modifier = Modifier.fillMaxWidth(),
                singleLine = true,
                label = { Text("Название (необязательно)") },
            )
            Spacer(Modifier.height(10.dp))
            Button(
                onClick = {
                    if (url.isBlank()) {
                        onMessage("Введите ссылку или конфигурацию подписки")
                        return@Button
                    }
                    adding = true
                    scope.launch {
                        try {
                            val result = repo.addSubscription(url, name)
                            url = ""
                            name = ""
                            onMessage("Загружено узлов: ${result.nodes}")
                        } catch (e: Exception) {
                            onMessage("Не удалось загрузить подписку: ${e.message ?: "неизвестная ошибка"}")
                        } finally {
                            adding = false
                        }
                    }
                },
                enabled = !adding,
                modifier = Modifier.fillMaxWidth(),
            ) {
                if (adding) {
                    CircularProgressIndicator(modifier = Modifier.width(18.dp).height(18.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(8.dp))
                    Text("Загрузка…")
                } else {
                    Text("Добавить")
                }
            }
        }

        if (subs.isEmpty()) {
            Text("Подписок пока нет", color = TextMuted)
        }

        subs.forEach { sub ->
            PanelCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(sub.name, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        Text(
                            repo.maskUrl(sub.url),
                            color = TextMuted,
                            fontSize = 12.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Spacer(Modifier.height(2.dp))
                        Text(
                            "узлов: ${sub.nodeCount} · ${if (sub.enabled) "включена" else "отключена"}",
                            color = if (sub.enabled) Green else TextMuted,
                            fontSize = 12.sp,
                        )
                    }
                    if (busyId == sub.id) {
                        CircularProgressIndicator(modifier = Modifier.width(20.dp).height(20.dp), strokeWidth = 2.dp)
                    }
                }
                Spacer(Modifier.height(6.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton(
                        enabled = busyId == null,
                        onClick = {
                            busyId = sub.id
                            scope.launch {
                                try {
                                    val count = repo.refreshSubscription(sub)
                                    onMessage("Обновлено, узлов: $count")
                                } catch (e: Exception) {
                                    onMessage("Не удалось обновить: ${e.message ?: "ошибка"}")
                                } finally {
                                    busyId = null
                                }
                            }
                        },
                    ) { Text("Обновить") }
                    TextButton(
                        enabled = busyId == null,
                        onClick = {
                            busyId = sub.id
                            scope.launch {
                                try {
                                    repo.setSubEnabled(sub.id, !sub.enabled)
                                    onMessage(if (sub.enabled) "Подписка отключена" else "Подписка включена")
                                } catch (e: Exception) {
                                    onMessage("Ошибка: ${e.message}")
                                } finally {
                                    busyId = null
                                }
                            }
                        },
                    ) { Text(if (sub.enabled) "Отключить" else "Включить") }
                    TextButton(
                        enabled = busyId == null,
                        onClick = { pendingDelete = sub },
                    ) { Text("Удалить", color = Red) }
                }
            }
        }
    }

    pendingDelete?.let { sub ->
        AlertDialog(
            onDismissRequest = { pendingDelete = null },
            title = { Text("Удалить подписку?") },
            text = { Text("Подписка «${sub.name}» и её узлы будут удалены.") },
            confirmButton = {
                TextButton(
                    onClick = {
                        pendingDelete = null
                        busyId = sub.id
                        scope.launch {
                            try {
                                repo.deleteSubscription(sub.id)
                                onMessage("Подписка удалена")
                            } catch (e: Exception) {
                                onMessage("Ошибка: ${e.message}")
                            } finally {
                                busyId = null
                            }
                        }
                    },
                ) { Text("Удалить", color = Red) }
            },
            dismissButton = {
                TextButton(onClick = { pendingDelete = null }) { Text("Отмена") }
            },
        )
    }
}
