package com.canfly.proxyhub.core

import com.canfly.proxyhub.storage.NodeEntity
import com.canfly.proxyhub.subs.bool
import com.canfly.proxyhub.subs.int
import com.canfly.proxyhub.subs.str
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject

class ConfigException(message: String) : Exception(message)

data class BuiltConfig(
    val json: String,
    val nodeTags: List<String>,
    val internalTags: List<String>,
    val ports: List<Int>,
    val selectedTag: String,
    val skipped: Map<String, String>,
) {
    val selectedInternalTag: String
        get() = internalTags[nodeTags.indexOf(selectedTag).coerceAtLeast(0)]

    val internalByTag: Map<String, String>
        get() = nodeTags.zip(internalTags).toMap()

    val portByTag: Map<String, Int>
        get() = nodeTags.zip(ports).toMap()

    val tagByInternal: Map<String, String>
        get() = internalTags.zip(nodeTags).toMap()
}

/**
 * Генерация конфигурации sing-box из Xray-outbound'ов наших подписок.
 *
 * Каждому узлу выделяется отдельный SOCKS-порт для проб (как probe-* на десктопе),
 * а трафик по умолчанию идёт через selector "proxy", что позволяет переключать
 * узел без перезапуска сервиса.
 */
object ConfigBuilder {
    const val SOCKS_PORT = 2080
    const val PROBE_BASE = 21000
    const val SELECTOR_TAG = "proxy"
    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    /** Причина, по которой узел нельзя отдать текущему ядру (или null, если поддерживается). */
    fun unsupportedReason(outbound: JsonObject): String? {
        val ss = outbound["streamSettings"] as? JsonObject ?: return null
        val net = (ss.str("network") ?: "tcp").lowercase()
        if (net == "xhttp" || net == "splithttp") {
            return "транспорт XHTTP не поддерживается ядром sing-box 1.14"
        }
        val protocol = (outbound.str("protocol") ?: "").lowercase()
        if (protocol !in setOf("vless", "vmess", "trojan", "shadowsocks")) {
            return "протокол $protocol не поддерживается"
        }
        return null
    }

    fun parseXrayOutbound(node: NodeEntity): JsonObject? =
        runCatching { json.parseToJsonElement(node.outboundJson).jsonObject }.getOrNull()

    fun build(nodes: List<NodeEntity>, selectedTag: String?): BuiltConfig {
        val supported = mutableListOf<Triple<NodeEntity, JsonObject, JsonObject>>()
        val skipped = linkedMapOf<String, String>()
        for (node in nodes) {
            val xray = parseXrayOutbound(node)
            if (xray == null) {
                skipped[node.tag] = "некорректный outbound"
                continue
            }
            val reason = unsupportedReason(xray)
            if (reason != null) {
                skipped[node.tag] = reason
                continue
            }
            val internalTag = "out-${supported.size}"
            val singBox = convertOutbound(xray, internalTag)
            if (singBox == null) {
                skipped[node.tag] = "не удалось преобразовать узел"
                continue
            }
            supported.add(Triple(node, singBox, xray))
        }
        if (supported.isEmpty()) {
            val why = skipped.values.firstOrNull()
            throw ConfigException(if (why != null) "Нет поддерживаемых узлов: $why" else "Сначала добавьте подписку с узлами")
        }

        val tags = supported.map { it.first.tag }
        val internalTags = supported.mapIndexed { i, _ -> "out-$i" }
        val ports = supported.indices.map { PROBE_BASE + it }
        val chosenTag = selectedTag?.takeIf { it in tags } ?: tags.first()
        val chosenInternal = internalTags[tags.indexOf(chosenTag)]

        val outbounds = buildJsonArray {
            add(buildJsonObject {
                put("type", "selector")
                put("tag", SELECTOR_TAG)
                putJsonArray("outbounds") { internalTags.forEach { add(JsonPrimitive(it)) } }
                put("default", chosenInternal)
            })
            for ((_, singBox, _) in supported) add(singBox)
            add(buildJsonObject {
                put("type", "direct")
                put("tag", "direct")
            })
        }

        val inbounds = buildJsonArray {
            add(buildJsonObject {
                put("type", "tun")
                put("tag", "tun-in")
                putJsonArray("address") { add(JsonPrimitive("172.19.0.1/30")) }
                put("mtu", 9000)
                put("auto_route", true)
                put("strict_route", true)
                put("stack", "system")
            })
            add(buildJsonObject {
                put("type", "socks")
                put("tag", "socks-in")
                put("listen", "127.0.0.1")
                put("listen_port", SOCKS_PORT)
            })
            for ((index, node) in supported.withIndex()) {
                add(buildJsonObject {
                    put("type", "socks")
                    put("tag", "probe-$index")
                    put("listen", "127.0.0.1")
                    put("listen_port", PROBE_BASE + index)
                })
            }
        }

        val rules = buildJsonArray {
            add(buildJsonObject { put("action", "sniff") })
            for ((index, node) in supported.withIndex()) {
                add(buildJsonObject {
                    putJsonArray("inbound") { add(JsonPrimitive("probe-$index")) }
                    put("outbound", internalTags[index])
                })
            }
            add(buildJsonObject {
                put("protocol", "dns")
                put("action", "hijack-dns")
            })
            add(buildJsonObject {
                put("ip_is_private", true)
                put("outbound", "direct")
            })
        }

        val config = buildJsonObject {
            putJsonObject("log") { put("level", "warn") }
            putJsonObject("dns") {
                putJsonArray("servers") {
                    add(buildJsonObject {
                        put("type", "local")
                        put("tag", "local")
                    })
                    add(buildJsonObject {
                        put("type", "udp")
                        put("tag", "remote")
                        put("server", "1.1.1.1")
                        put("detour", SELECTOR_TAG)
                    })
                }
                putJsonArray("rules") {
                    add(buildJsonObject {
                        putJsonArray("domain_suffix") {
                            add(JsonPrimitive("lan"))
                            add(JsonPrimitive("local"))
                            add(JsonPrimitive("home.arpa"))
                        }
                        put("server", "local")
                    })
                }
                put("final", "remote")
                put("strategy", "ipv4_only")
            }
            put("inbounds", inbounds)
            put("outbounds", outbounds)
            putJsonObject("route") {
                put("auto_detect_interface", true)
                put("default_domain_resolver", "local")
                put("final", SELECTOR_TAG)
                put("rules", rules)
            }
        }

        return BuiltConfig(
            json = config.toString(),
            nodeTags = tags,
            internalTags = internalTags,
            ports = ports,
            selectedTag = chosenTag,
            skipped = skipped,
        )
    }

    // --- Xray outbound -> sing-box outbound ---------------------------------

    private fun convertOutbound(xray: JsonObject, internalTag: String): JsonObject? {
        val protocol = (xray.str("protocol") ?: "").lowercase()
        val settings = xray["settings"] as? JsonObject
        val ss = xray["streamSettings"] as? JsonObject
        return when (protocol) {
            "vless" -> {
                val vnext = (settings?.get("vnext") as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
                val user = (vnext["users"] as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
                buildJsonObject {
                    put("type", "vless")
                    put("tag", internalTag)
                    put("server", vnext.str("address") ?: return null)
                    put("server_port", vnext.int("port") ?: 443)
                    put("uuid", user.str("id") ?: "")
                    val flow = user.str("flow")?.takeIf { it.isNotEmpty() }
                    if (flow != null) put("flow", flow)
                    applyTls(this, ss)
                    applyTransport(this, ss)
                }
            }
            "vmess" -> {
                val vnext = (settings?.get("vnext") as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
                val user = (vnext["users"] as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
                buildJsonObject {
                    put("type", "vmess")
                    put("tag", internalTag)
                    put("server", vnext.str("address") ?: return null)
                    put("server_port", vnext.int("port") ?: 443)
                    put("uuid", user.str("id") ?: "")
                    put("alter_id", user.int("alterId") ?: 0)
                    put("security", user.str("security")?.takeIf { it.isNotEmpty() } ?: "auto")
                    applyTls(this, ss)
                    applyTransport(this, ss)
                }
            }
            "trojan" -> {
                val server = (settings?.get("servers") as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
                buildJsonObject {
                    put("type", "trojan")
                    put("tag", internalTag)
                    put("server", server.str("address") ?: return null)
                    put("server_port", server.int("port") ?: 443)
                    put("password", server.str("password") ?: "")
                    applyTls(this, ss, trojan = true)
                    applyTransport(this, ss)
                }
            }
            "shadowsocks" -> {
                val server = (settings?.get("servers") as? JsonArray)?.firstOrNull() as? JsonObject ?: return null
                buildJsonObject {
                    put("type", "shadowsocks")
                    put("tag", internalTag)
                    put("server", server.str("address") ?: return null)
                    put("server_port", server.int("port") ?: 443)
                    put("method", server.str("method") ?: "")
                    put("password", server.str("password") ?: "")
                }
            }
            else -> null
        }
    }

    private fun applyTls(builder: kotlinx.serialization.json.JsonObjectBuilder, ss: JsonObject?, trojan: Boolean = false) {
        val security = (ss?.str("security") ?: "none").lowercase()
        val tlsSettings = ss?.get("tlsSettings") as? JsonObject
        val realitySettings = ss?.get("realitySettings") as? JsonObject
        val enabled = trojan || security == "tls" || security == "xtls" || security == "reality"
        if (!enabled) return
        val isReality = security == "reality"
        val serverName = if (isReality) realitySettings?.str("serverName")
        else tlsSettings?.str("serverName")
        val fingerprint = if (isReality) realitySettings?.str("fingerprint")
        else tlsSettings?.str("fingerprint")
        val insecure = if (isReality) false else (tlsSettings?.bool("allowInsecure") ?: false)
        builder.putJsonObject("tls") {
            put("enabled", true)
            if (!serverName.isNullOrEmpty()) put("server_name", serverName)
            if (insecure) put("insecure", true)
            val fp = fingerprint?.takeIf { it.isNotEmpty() }
            if (isReality) {
                putJsonObject("utls") {
                    put("enabled", true)
                    put("fingerprint", fp ?: "chrome")
                }
                putJsonObject("reality") {
                    put("enabled", true)
                    put("public_key", realitySettings?.str("publicKey") ?: "")
                    put("short_id", realitySettings?.str("shortId") ?: "")
                }
            } else if (fp != null) {
                putJsonObject("utls") {
                    put("enabled", true)
                    put("fingerprint", fp)
                }
            }
        }
    }

    private fun applyTransport(builder: kotlinx.serialization.json.JsonObjectBuilder, ss: JsonObject?) {
        if (ss == null) return
        when ((ss.str("network") ?: "tcp").lowercase()) {
            "ws" -> {
                val ws = ss["wsSettings"] as? JsonObject
                builder.putJsonObject("transport") {
                    put("type", "ws")
                    put("path", ws?.str("path")?.takeIf { it.isNotEmpty() } ?: "/")
                    val headers = ws?.get("headers") as? JsonObject
                    val host = headers?.str("Host") ?: headers?.str("host")
                    if (!host.isNullOrEmpty()) {
                        putJsonObject("headers") { put("Host", host) }
                    }
                }
            }
            "grpc" -> {
                val grpc = ss["grpcSettings"] as? JsonObject
                builder.putJsonObject("transport") {
                    put("type", "grpc")
                    put("service_name", grpc?.str("serviceName") ?: "")
                }
            }
            "h2", "http" -> {
                val http = ss["httpSettings"] as? JsonObject
                builder.putJsonObject("transport") {
                    put("type", "http")
                    put("path", http?.str("path")?.takeIf { it.isNotEmpty() } ?: "/")
                    val hosts = http?.get("host") as? JsonArray
                    if (hosts != null && hosts.isNotEmpty()) {
                        putJsonArray("host") { hosts.forEach { add(it) } }
                    }
                }
            }
            "httpupgrade" -> {
                val hu = ss["httpupgradeSettings"] as? JsonObject
                builder.putJsonObject("transport") {
                    put("type", "httpupgrade")
                    put("path", hu?.str("path")?.takeIf { it.isNotEmpty() } ?: "/")
                    val host = hu?.str("host")
                    if (!host.isNullOrEmpty()) put("host", host)
                }
            }
            "quic" -> builder.putJsonObject("transport") { put("type", "quic") }
            else -> {
                // tcp/raw — транспорт не нужен
            }
        }
    }
}
