package com.canfly.proxyhub.updates

import android.content.Context
import com.canfly.proxyhub.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.util.concurrent.TimeUnit

data class UpdateResult(
    val status: String,
    val checkedAt: Long,
    val tag: String = "",
    val notes: String = "",
) {
    val url: String?
        get() = if (tag.isEmpty()) null else "https://github.com/Canfly/proxyhub/releases/tag/$tag"
}

class UpdateChecker(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("proxyhub_updates", Context.MODE_PRIVATE)
    private val client = OkHttpClient.Builder().callTimeout(8, TimeUnit.SECONDS).build()
    private val checkLock = Mutex()
    private val _enabled = MutableStateFlow(prefs.getBoolean("enabled", true))
    val enabled = _enabled.asStateFlow()
    private val _result = MutableStateFlow(readResult())
    val result = _result.asStateFlow()

    fun setEnabled(enabled: Boolean) {
        prefs.edit().putBoolean("enabled", enabled).apply()
        _enabled.value = enabled
    }

    private fun readResult(): UpdateResult? {
        val checkedAt = prefs.getLong("checked_at", 0)
        if (checkedAt == 0L) return null
        return UpdateResult(
            prefs.getString("status", "error") ?: "error",
            checkedAt,
            prefs.getString("tag", "").orEmpty(),
            prefs.getString("notes", "").orEmpty(),
        )
    }

    suspend fun check(manual: Boolean = false): UpdateResult? = checkLock.withLock {
        val now = System.currentTimeMillis()
        if (!manual && (!_enabled.value || now - prefs.getLong("checked_at", 0) < TimeUnit.DAYS.toMillis(1))) {
            return@withLock _result.value
        }
        prefs.edit().putLong("checked_at", now).apply()
        val found = withContext(Dispatchers.IO) {
            runCatching { fetch(now) }.getOrElse { UpdateResult("error", now) }
        }
        prefs.edit().putString("status", found.status).putString("tag", found.tag)
            .putString("notes", found.notes).apply()
        _result.value = found
        found
    }

    fun shouldNotify(result: UpdateResult): Boolean {
        if (result.status != "available" || prefs.getString("notified_tag", "") == result.tag) return false
        prefs.edit().putString("notified_tag", result.tag).apply()
        return true
    }

    private fun fetch(now: Long): UpdateResult {
        val request = Request.Builder()
            .url("https://api.github.com/repos/Canfly/proxyhub/releases/latest")
            .header("Accept", "application/vnd.github+json")
            .build()
        client.newCall(request).execute().use { response ->
            if (response.code == 404) return UpdateResult("no_release", now)
            if (!response.isSuccessful) return UpdateResult("error", now)
            val payload = JSONObject(response.body?.string().orEmpty())
            val tag = payload.optString("tag_name")
            val remote = parseVersion(tag) ?: return UpdateResult("error", now)
            val local = parseVersion(BuildConfig.VERSION_NAME) ?: return UpdateResult("error", now)
            if (payload.optBoolean("draft") || payload.optBoolean("prerelease")) return UpdateResult("error", now)
            val difference = remote.zip(local).firstOrNull { (a, b) -> a != b }
            val status = if (difference != null && difference.first > difference.second) "available" else "current"
            return UpdateResult(status, now, tag, payload.optString("body").take(1200))
        }
    }

    private fun parseVersion(value: String): List<Int>? {
        val match = VERSION.matchEntire(value) ?: return null
        return match.groupValues.drop(1).map(String::toInt)
    }

    private companion object {
        val VERSION = Regex("v?([0-9]{1,9})\\.([0-9]{1,9})\\.([0-9]{1,9})")
    }
}
