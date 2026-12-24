package com.canfly.proxyhub.storage

import androidx.room.withTransaction
import com.canfly.proxyhub.core.BuiltConfig
import com.canfly.proxyhub.core.ConfigBuilder
import com.canfly.proxyhub.core.VpnState
import com.canfly.proxyhub.subs.ProxyNode
import com.canfly.proxyhub.subs.SubscriptionException
import com.canfly.proxyhub.subs.SubscriptionFetcher
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow

class SubAddResult(val id: Long, val nodes: Int, val name: String)

class AppRepository(
    private val db: AppDatabase,
    val prefs: Prefs,
) {
    private val subDao = db.subDao()
    private val nodeDao = db.nodeDao()
    private val latencyDao = db.latencyDao()
    private val eventDao = db.eventDao()
    private val fetcher = SubscriptionFetcher(prefs)

    val subs: Flow<List<SubEntity>> = subDao.all()
    val nodes: Flow<List<NodeEntity>> = nodeDao.activeFlow()

    val selectedTag = MutableStateFlow(prefs.selectedTag)
    val autoSwitch = MutableStateFlow(prefs.autoSwitch)

    fun isRemoteUrl(url: String): Boolean = fetcher.isRemoteUrl(url)

    fun maskUrl(url: String): String = fetcher.maskUrl(url)

    suspend fun addSubscription(url: String, name: String): SubAddResult {
        val trimmed = url.trim()
        if (trimmed.isEmpty()) throw SubscriptionException("пустой URL")
        val nodes = fetcher.fetch(trimmed)
        var subName = name.trim()
        if (subName.isEmpty()) {
            subName = if (isRemoteUrl(trimmed)) {
                runCatching { okhttp3.HttpUrl.Companion.run { trimmed.toHttpUrlOrNull() }?.host }.getOrNull() ?: "Подписка"
            } else {
                nodes.firstOrNull()?.tag?.take(80).orEmpty().ifEmpty { "локальный конфиг" }
            }
        }
        val now = System.currentTimeMillis()
        val result = db.withTransaction {
            val existing = subDao.findByUrl(trimmed)
            val id = if (existing != null) {
                subDao.update(existing.copy(name = subName, updatedAt = now, enabled = true))
                existing.id
            } else {
                subDao.insert(SubEntity(url = trimmed, name = subName, updatedAt = now, enabled = true))
            }
            val count = replaceNodesLocked(id, nodes, now)
            subDao.updateCount(id, count, now)
            SubAddResult(id, count, subName)
        }
        ensureSelection()
        addEvent("info", "подписка ${result.name}: загружено узлов — ${result.nodes}")
        return result
    }

    suspend fun refreshSubscription(sub: SubEntity): Int {
        val nodes = fetcher.fetch(sub.url)
        val now = System.currentTimeMillis()
        val count = db.withTransaction {
            val allowed = replaceNodesLocked(sub.id, nodes, now)
            subDao.updateCount(sub.id, allowed, now)
            allowed
        }
        ensureSelection()
        addEvent("info", "подписка ${sub.name}: обновлено, узлов — $count")
        return count
    }

    private suspend fun replaceNodesLocked(subId: Long, nodes: List<ProxyNode>, now: Long): Int {
        nodeDao.deleteBySub(subId)
        val taken = nodeDao.tagsExcept(subId).toMutableSet()
        val rows = mutableListOf<NodeEntity>()
        for (node in nodes) {
            val base = node.tag
            var tag = base
            var n = 2
            while (tag in taken) {
                tag = "$base #$n"
                n++
            }
            taken.add(tag)
            rows.add(
                NodeEntity(
                    subId = subId,
                    tag = tag,
                    protocol = node.protocol,
                    server = node.server,
                    port = node.port,
                    outboundJson = node.outbound.toString(),
                    addedAt = now,
                ),
            )
        }
        if (rows.isNotEmpty()) nodeDao.insertAll(rows)
        return rows.size
    }

    suspend fun setSubEnabled(subId: Long, enabled: Boolean) {
        subDao.setEnabled(subId, enabled)
        ensureSelection()
    }

    suspend fun deleteSubscription(subId: Long) {
        db.withTransaction {
            nodeDao.deleteBySub(subId)
            subDao.findById(subId)?.let { subDao.delete(it) }
        }
        ensureSelection()
    }

    /** Выбрать первый доступный узел, если текущий выбранный больше не существует. */
    suspend fun ensureSelection() {
        val active = activeNodes()
        val tags = active.map { it.tag }
        if (tags.isEmpty()) {
            updateSelection("")
            return
        }
        if (selectedTag.value !in tags) {
            updateSelection(tags.first())
        }
    }

    suspend fun activeNodes(): List<NodeEntity> {
        val disabled = subDao.list().filter { !it.enabled }.map { it.id }.toSet()
        return nodeDao.list().filter { it.subId == null || it.subId !in disabled }
    }

    fun selectNode(tag: String) {
        updateSelection(tag)
    }

    private fun updateSelection(tag: String) {
        selectedTag.value = tag
        prefs.selectedTag = tag
    }

    fun setAutoSwitch(enabled: Boolean) {
        autoSwitch.value = enabled
        prefs.autoSwitch = enabled
    }

    suspend fun buildConfig(): BuiltConfig {
        val active = activeNodes()
        val cfg = ConfigBuilder.build(active, selectedTag.value)
        if (cfg.selectedTag != selectedTag.value) updateSelection(cfg.selectedTag)
        cfg.skipped.forEach { (tag, reason) ->
            VpnState.log("warn", "узел $tag пропущен: $reason")
        }
        return cfg
    }

    suspend fun recordLatency(tag: String, delay: Int?) {
        VpnState.setLatency(tag, delay)
        runCatching {
            latencyDao.insert(
                LatencyEntity(ts = System.currentTimeMillis(), tag = tag, delayMs = delay, ok = delay != null),
            )
        }
    }

    suspend fun addEvent(level: String, msg: String) {
        VpnState.log(level, msg)
        runCatching {
            eventDao.insert(EventEntity(ts = System.currentTimeMillis(), level = level, msg = msg))
        }
    }

    suspend fun recentEvents(limit: Int = 100): List<EventEntity> = eventDao.recent(limit)
}
