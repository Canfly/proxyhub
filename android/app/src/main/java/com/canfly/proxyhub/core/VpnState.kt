package com.canfly.proxyhub.core

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

enum class VpnStatus { DISCONNECTED, CONNECTING, CONNECTED, DISCONNECTING, ERROR }

data class TrafficInfo(
    val up: Long = 0,
    val down: Long = 0,
    val upTotal: Long = 0,
    val downTotal: Long = 0,
)

data class LogLine(
    val ts: Long,
    val level: String,
    val msg: String,
)

data class LatencyInfo(
    val delayMs: Int?,
    val ok: Boolean,
    val ts: Long,
)

/** Общее состояние VPN и логов для UI и сервиса (один процесс). */
object VpnState {
    private const val MAX_LOGS = 2000

    val status = MutableStateFlow(VpnStatus.DISCONNECTED)
    val statusText = MutableStateFlow("Отключено")
    val traffic = MutableStateFlow(TrafficInfo())
    val currentTag = MutableStateFlow("")
    val connectedSince = MutableStateFlow(0L)
    val logs = MutableStateFlow<List<LogLine>>(emptyList())
    val latencies = MutableStateFlow<Map<String, LatencyInfo>>(emptyMap())

    fun setStatus(value: VpnStatus, text: String) {
        status.value = value
        statusText.value = text
        if (value != VpnStatus.CONNECTED) {
            traffic.value = TrafficInfo()
            if (value == VpnStatus.DISCONNECTED || value == VpnStatus.ERROR) {
                connectedSince.value = 0L
            }
        }
    }

    fun log(level: String, message: String) {
        val text = message.trim()
        if (text.isEmpty()) return
        synchronized(this) {
            val next = logs.value + LogLine(System.currentTimeMillis(), level, text)
            logs.value = if (next.size > MAX_LOGS) next.takeLast(MAX_LOGS) else next
        }
    }

    fun clearLogs() {
        logs.value = emptyList()
    }

    fun setLatency(tag: String, delay: Int?) {
        latencies.value = latencies.value + (tag to LatencyInfo(delay, delay != null, System.currentTimeMillis()))
    }

    fun resetLatencies() {
        latencies.value = emptyMap()
    }

    fun lineCount(): StateFlow<List<LogLine>> = logs
}

/** Уровень лога sing-box (0 panic … 6 trace) → строка для UI. */
fun singBoxLogLevel(level: Int): String = when (level) {
    0, 1, 2 -> "error"
    3 -> "warn"
    4 -> "info"
    else -> "debug"
}
