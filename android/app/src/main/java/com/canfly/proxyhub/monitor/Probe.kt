package com.canfly.proxyhub.monitor

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.InetSocketAddress
import java.net.Proxy
import java.util.concurrent.TimeUnit

/**
 * Проверка узла через его локальный SOCKS-порт (probe-* в конфиге sing-box):
 * HTTPS GET https://www.gstatic.com/generate_204, успех — код 204.
 */
object Probe {
    private const val TEST_URL = "https://www.gstatic.com/generate_204"

    suspend fun probe(
        port: Int,
        timeoutMs: Long = 5000,
        url: String = TEST_URL,
        expectedStatus: Int = 204,
    ): Int? = withContext(Dispatchers.IO) {
        val client = OkHttpClient.Builder()
            .proxy(Proxy(Proxy.Type.SOCKS, InetSocketAddress("127.0.0.1", port)))
            .connectTimeout(timeoutMs, TimeUnit.MILLISECONDS)
            .readTimeout(timeoutMs, TimeUnit.MILLISECONDS)
            .callTimeout(timeoutMs, TimeUnit.MILLISECONDS)
            .retryOnConnectionFailure(false)
            .followRedirects(false)
            .followSslRedirects(false)
            .build()
        val started = System.nanoTime()
        try {
            val request = Request.Builder().url(url).build()
            client.newCall(request).execute().use { response ->
                if (response.code == expectedStatus) {
                    ((System.nanoTime() - started) / 1_000_000).toInt()
                } else {
                    null
                }
            }
        } catch (_: Exception) {
            null
        } finally {
            client.dispatcher.executorService.shutdown()
            client.connectionPool.evictAll()
        }
    }
}
