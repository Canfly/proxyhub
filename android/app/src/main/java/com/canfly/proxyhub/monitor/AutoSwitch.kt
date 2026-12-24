package com.canfly.proxyhub.monitor

/** Чистая логика авторезерва: 2 сбоя подряд → переключение на лучший живой узел. */
class AutoSwitchPolicy(private val threshold: Int = 2) {
    var failures: Int = 0
        private set

    fun reset() {
        failures = 0
    }

    /** Вернуть true, если после этого результата пора проверять резерв и переключаться. */
    fun record(success: Boolean): Boolean {
        if (success) {
            failures = 0
            return false
        }
        failures += 1
        return failures >= threshold
    }

    companion object {
        /** Быстрейший из ответивших кандидатов; null, если живых нет. */
        fun pickBest(results: List<Pair<String, Int?>>): Pair<String, Int>? =
            results.filter { it.second != null }
                .minByOrNull { it.second!! }
                ?.let { it.first to it.second!! }
    }
}
