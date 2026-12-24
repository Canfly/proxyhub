package com.canfly.proxyhub.monitor

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Проверяет выбранный узел (как supervisor.auto_switch на десктопе):
 * первый сбой — быстрая повторная проверка, после threshold сбоев подряд
 * проверяет резерв и переключается на быстрейший живой узел.
 */
class HealthMonitor(
    private val scope: CoroutineScope,
    private val probeNode: suspend (String) -> Int?,
    private val switchNode: suspend (String) -> Boolean,
    private val nodeTags: () -> List<String>,
    private val selectedTag: () -> String,
    private val autoSwitchEnabled: () -> Boolean,
    private val reserveCandidates: () -> List<String>,
    private val onLatency: (String, Int?) -> Unit,
    private val onLog: (String, String) -> Unit,
    private val onSwitched: (String) -> Unit,
    private val intervalMs: Long = 12_000,
    private val threshold: Int = 2,
    private val reserveCount: Int = 3,
) {
    private val policy = AutoSwitchPolicy(threshold)
    private var job: Job? = null

    fun start() {
        job?.cancel()
        policy.reset()
        job = scope.launch { loop() }
    }

    fun stop() {
        job?.cancel()
        job = null
        policy.reset()
    }

    private suspend fun loop() {
        delay(2500)
        while (currentCoroutineContext().isActive) {
            val tag = selectedTag()
            if (tag.isBlank()) {
                delay(intervalMs)
                continue
            }
            val delay = probeNode(tag)
            onLatency(tag, delay)
            if (delay != null) {
                policy.reset()
                delay(intervalMs)
                continue
            }
            if (!autoSwitchEnabled()) {
                onLog("warn", "узел $tag: нет ответа (авторезерв выключен)")
                delay(intervalMs)
                continue
            }
            val ready = policy.record(false)
            onLog("warn", "узел $tag: нет ответа (${policy.failures}/$threshold)")
            if (!ready) {
                delay(3000)
                continue
            }
            val newTag = tryFailover(tag)
            if (newTag != null && switchNode(newTag)) {
                policy.reset()
                onSwitched(newTag)
                onLog("info", "автопереключение: $tag → $newTag")
            } else {
                onLog("warn", "резервные узлы не ответили — остаёмся на $tag")
                policy.reset()
            }
            delay(intervalMs)
        }
    }

    /** Проверить резерв (до reserveCount узлов) и вернуть самый быстрый живой. */
    suspend fun tryFailover(current: String): String? {
        val candidates = reserveCandidates()
            .filter { it != current }
            .take(reserveCount)
        if (candidates.isEmpty()) return null
        val results = coroutineScope {
            candidates.map { tag ->
                async {
                    val delay = probeNode(tag)
                    onLatency(tag, delay)
                    tag to delay
                }
            }.awaitAll()
        }
        return AutoSwitchPolicy.pickBest(results)?.first
    }
}
