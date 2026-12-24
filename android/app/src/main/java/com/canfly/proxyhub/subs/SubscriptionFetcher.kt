package com.canfly.proxyhub.subs

import android.os.Build
import com.canfly.proxyhub.storage.Prefs
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit

/** Загрузка подписки с заголовками Happ и разбор ответа. */
class SubscriptionFetcher(
    private val prefs: Prefs,
    private val baseClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .build(),
) {
    fun isRemoteUrl(value: String): Boolean {
        val low = value.trim().lowercase()
        return low.startsWith("http://") || low.startsWith("https://")
    }

    suspend fun fetch(url: String): List<ProxyNode> = withContext(Dispatchers.IO) {
        val trimmed = url.trim()
        if (!isRemoteUrl(trimmed)) {
            return@withContext SubscriptionParser.parse(trimmed)
        }
        val request = Request.Builder()
            .url(trimmed)
            .header("User-Agent", SubscriptionParser.HAPP_UA)
            .header("x-hwid", prefs.hwid)
            .header("x-device-os", "Android")
            .header("x-ver-os", Build.VERSION.RELEASE ?: "")
            .header("x-device-model", "${Build.MANUFACTURER} ${Build.MODEL}".trim().ifEmpty { "Android" })
            .build()
        baseClient.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw SubscriptionException("сервер подписки ответил ${response.code}")
            }
            val text = response.body?.string().orEmpty()
            SubscriptionParser.parse(text)
        }
    }

    /** URL для показа в интерфейсе: только схема и хост. */
    fun maskUrl(url: String): String {
        val trimmed = url.trim()
        if (!isRemoteUrl(trimmed)) return "локальный конфиг"
        return try {
            val parsed = trimmed.toHttpUrlOrNull()
            if (parsed == null) "…" else {
                val defaultPort = (parsed.scheme == "http" && parsed.port == 80) || (parsed.scheme == "https" && parsed.port == 443)
                val portPart = if (defaultPort) "" else ":${parsed.port}"
                "${parsed.scheme}://${parsed.host}$portPart/…"
            }
        } catch (_: Exception) {
            "…"
        }
    }
}
