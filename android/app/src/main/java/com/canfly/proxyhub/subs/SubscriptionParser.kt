package com.canfly.proxyhub.subs

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject
import java.net.URLDecoder
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

class SubscriptionException(message: String) : Exception(message)

/** Узел в том же виде, что и на десктопе: Xray-outbound как JSON-объект. */
data class ProxyNode(
    val tag: String,
    val protocol: String?,
    val server: String?,
    val port: Int?,
    val outbound: JsonObject,
)

/**
 * Порт app/subscriptions.py: разбор Xray JSON-конфигов, base64-списков и ссылок
 * vmess://, vless://, trojan://, ss://.
 */
object SubscriptionParser {
    const val HAPP_UA = "Happ/2.0"
    private val WARN_MARKERS = listOf("не поддерживает", "Используйте приложение", "⚠")
    private val SKIP_PROTOCOLS = setOf("freedom", "blackhole", "dns", "loopback", "api")
    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    fun parse(text: String): List<ProxyNode> {
        val trimmed = text.trim()
        if (trimmed.isEmpty()) throw SubscriptionException("пустой ответ подписки")

        if (trimmed[0] == '{' || trimmed[0] == '[') {
            val element = try {
                json.parseToJsonElement(trimmed)
            } catch (_: Exception) {
                null
            }
            if (element != null) {
                val configs = when (element) {
                    is JsonObject -> listOf(element)
                    is JsonArray -> element.filterIsInstance<JsonObject>()
                    else -> emptyList()
                }
                if (configs.isNotEmpty() && configs[0].containsKey("outbounds")) {
                    return parseXrayConfigs(configs)
                }
            }
        }

        if (trimmed.startsWith("<")) {
            throw SubscriptionException("подписка вернула HTML вместо конфига (нужны заголовки клиента)")
        }

        var lines = trimmed.lines()
        if (lines.size == 1 && !trimmed.contains("://")) {
            try {
                val decoded = base64Decode(trimmed).decodeToString()
                lines = decoded.lines()
            } catch (_: Exception) {
                // не base64 — просто ищем ссылки в строках
            }
        }

        val nodes = mutableListOf<ProxyNode>()
        for (raw in lines) {
            val line = raw.trim()
            if (!line.contains("://")) continue
            val node = try {
                parseUri(line)
            } catch (_: Exception) {
                null
            }
            if (node != null) nodes.add(node)
        }
        if (nodes.isEmpty()) throw SubscriptionException("в ответе подписки не найдено ни одного узла")
        return nodes
    }

    private fun parseXrayConfigs(configs: List<JsonObject>): List<ProxyNode> {
        val nodes = mutableListOf<ProxyNode>()
        val warnings = mutableListOf<String>()
        val seen = mutableSetOf<Triple<String?, Int?, String>>()
        val usedTags = mutableSetOf<String>()

        for (cfg in configs) {
            val remarks = cfg.str("remarks")?.trim().orEmpty()
            val outbounds = (cfg["outbounds"] as? JsonArray)
                ?.mapNotNull { it as? JsonObject }
                ?.filter { it.str("protocol") !in SKIP_PROTOCOLS }
                .orEmpty()
            val low = remarks.lowercase()
            if (outbounds.isEmpty() || WARN_MARKERS.any { low.contains(it.lowercase()) }) {
                if (remarks.isNotEmpty()) warnings.add(remarks)
                continue
            }
            for (ob in outbounds) {
                var tag = ob.str("tag")?.trim().orEmpty().ifEmpty { "node-${nodes.size + 1}" }
                val (server, port) = outboundAddr(ob)
                val key = Triple(server, port, tag)
                if (!seen.add(key)) continue
                val base = tag
                var n = 2
                while (tag in usedTags) {
                    tag = "$base #$n"
                    n++
                }
                usedTags.add(tag)
                val outbound = JsonObject(ob.toMutableMap().apply { put("tag", JsonPrimitive(tag)) })
                nodes.add(ProxyNode(tag, ob.str("protocol"), server, port, outbound))
            }
        }

        if (nodes.isEmpty() && warnings.isNotEmpty()) {
            throw SubscriptionException("провайдер вернул сообщение вместо узлов: " + warnings.joinToString("; "))
        }
        if (nodes.isEmpty()) throw SubscriptionException("в конфиге нет узлов")
        return nodes
    }

    private fun outboundAddr(ob: JsonObject): Pair<String?, Int?> {
        val settings = ob["settings"] as? JsonObject ?: return null to null
        val vnext = settings["vnext"] as? JsonArray
        if (vnext != null && vnext.isNotEmpty()) {
            val v = vnext[0] as? JsonObject ?: return null to null
            return v.str("address") to v.int("port")
        }
        val servers = settings["servers"] as? JsonArray
        if (servers != null && servers.isNotEmpty()) {
            val s = servers[0] as? JsonObject ?: return null to null
            return s.str("address") to s.int("port")
        }
        return null to null
    }

    fun parseUri(uri: String): ProxyNode? {
        val scheme = uri.substringBefore("://", "").lowercase()
        return when (scheme) {
            "vmess" -> parseVmess(uri)
            "vless" -> parseVless(uri)
            "trojan" -> parseTrojan(uri)
            "ss" -> parseShadowsocks(uri)
            else -> null
        }
    }

    private data class UriParts(
        val userInfo: String,
        val host: String,
        val port: Int,
        val query: Map<String, String>,
        val fragment: String,
    )

    private fun parseUriParts(uri: String, defaultPort: Int): UriParts {
        val afterScheme = uri.substringAfter("://")
        val hashIndex = afterScheme.indexOf('#')
        val fragmentRaw = if (hashIndex >= 0) afterScheme.substring(hashIndex + 1) else ""
        val beforeHash = if (hashIndex >= 0) afterScheme.substring(0, hashIndex) else afterScheme
        val queryIndex = beforeHash.indexOf('?')
        val queryRaw = if (queryIndex >= 0) beforeHash.substring(queryIndex + 1) else ""
        val authority = (if (queryIndex >= 0) beforeHash.substring(0, queryIndex) else beforeHash).trimEnd('/')

        val atIndex = authority.lastIndexOf('@')
        val userInfo = if (atIndex >= 0) authority.substring(0, atIndex) else ""
        val hostPort = if (atIndex >= 0) authority.substring(atIndex + 1) else authority

        val host: String
        val port: Int
        if (hostPort.startsWith("[")) {
            val end = hostPort.indexOf(']')
            host = if (end > 0) hostPort.substring(1, end) else hostPort
            val rest = if (end > 0) hostPort.substring(end + 1) else ""
            port = rest.removePrefix(":").toIntOrNull() ?: defaultPort
        } else {
            val colon = hostPort.lastIndexOf(':')
            if (colon > 0 && hostPort.indexOf(':') == colon) {
                host = hostPort.substring(0, colon)
                port = hostPort.substring(colon + 1).toIntOrNull() ?: defaultPort
            } else {
                host = hostPort
                port = defaultPort
            }
        }
        return UriParts(
            userInfo = userInfo,
            host = host,
            port = port,
            query = parseQuery(queryRaw),
            fragment = percentDecode(fragmentRaw, plusAsSpace = false),
        )
    }

    private fun parseQuery(raw: String): Map<String, String> {
        if (raw.isEmpty()) return emptyMap()
        val result = linkedMapOf<String, String>()
        for (pair in raw.split('&')) {
            if (pair.isEmpty()) continue
            val eq = pair.indexOf('=')
            val key = percentDecode(if (eq >= 0) pair.substring(0, eq) else pair, plusAsSpace = true)
            val value = if (eq >= 0) percentDecode(pair.substring(eq + 1), plusAsSpace = true) else ""
            if (!result.containsKey(key)) result[key] = value
        }
        return result
    }

    private fun percentDecode(value: String, plusAsSpace: Boolean): String {
        val normalized = if (plusAsSpace) value else value.replace("+", "%2B")
        return try {
            URLDecoder.decode(normalized, "UTF-8")
        } catch (_: Exception) {
            normalized
        }
    }

    @OptIn(ExperimentalEncodingApi::class)
    private fun base64Decode(input: String): ByteArray {
        val clean = input.filterNot { it.isWhitespace() }
        val padded = clean + "=".repeat((4 - clean.length % 4) % 4)
        return Base64.Default.decode(padded)
    }

    private fun streamSettings(
        netRaw: String?,
        securityRaw: String?,
        sni: String?,
        fp: String?,
        host: String?,
        path: String?,
        mode: String? = null,
        reality: Map<String, String>? = null,
        insecure: Boolean = false,
    ): JsonObject = buildJsonObject {
        var net = (netRaw ?: "tcp").lowercase()
        if (net == "splithttp") net = "xhttp"
        put("network", net)
        val sec = (securityRaw ?: "none").lowercase()
        if (sec == "reality") {
            put("security", "reality")
            putJsonObject("realitySettings") {
                put("serverName", sni ?: "")
                put("fingerprint", fp?.takeIf { it.isNotEmpty() } ?: "chrome")
                put("publicKey", reality?.get("pbk") ?: "")
                put("shortId", reality?.get("sid") ?: "")
                put("spiderX", reality?.get("spx") ?: "")
            }
        } else if (sec == "tls" || sec == "xtls") {
            put("security", "tls")
            putJsonObject("tlsSettings") {
                put("serverName", sni ?: "")
                put("allowInsecure", insecure)
                if (!fp.isNullOrEmpty()) put("fingerprint", fp)
            }
        }
        when (net) {
            "ws" -> putJsonObject("wsSettings") {
                put("path", path?.takeIf { it.isNotEmpty() } ?: "/")
                if (!host.isNullOrEmpty()) {
                    putJsonObject("headers") { put("Host", host) }
                }
            }
            "grpc" -> putJsonObject("grpcSettings") {
                put("serviceName", path ?: "")
            }
            "h2", "http" -> putJsonObject("httpSettings") {
                put("path", path?.takeIf { it.isNotEmpty() } ?: "/")
                putJsonArray("host") { if (!host.isNullOrEmpty()) add(JsonPrimitive(host)) }
            }
            "httpupgrade" -> putJsonObject("httpupgradeSettings") {
                put("path", path?.takeIf { it.isNotEmpty() } ?: "/")
                put("host", host ?: "")
            }
            "xhttp" -> putJsonObject("xhttpSettings") {
                put("path", path?.takeIf { it.isNotEmpty() } ?: "/")
                put("mode", mode?.takeIf { it.isNotEmpty() } ?: "auto")
                if (!host.isNullOrEmpty()) put("host", host)
            }
        }
    }

    private fun parseVless(uri: String): ProxyNode {
        val p = parseUriParts(uri, 443)
        val server = p.host
        val port = p.port
        val tag = p.fragment.ifEmpty { "$server:$port" }
        val q = p.query
        val security = q["security"] ?: "none"
        val net = q["type"] ?: "tcp"
        var path = q["path"]
        if (net == "grpc") path = q["serviceName"] ?: path
        val reality = if (security == "reality") {
            mapOf("pbk" to (q["pbk"] ?: ""), "sid" to (q["sid"] ?: ""), "spx" to (q["spx"] ?: ""))
        } else {
            null
        }
        val ss = streamSettings(
            net, security,
            q["sni"] ?: server,
            q["fp"],
            q["host"],
            path,
            q["mode"],
            reality,
            (q["allowInsecure"] ?: "0") == "1",
        )
        val userId = percentDecode(p.userInfo, plusAsSpace = false)
        val flow = q["flow"] ?: ""
        val outbound = buildJsonObject {
            put("tag", tag)
            put("protocol", "vless")
            putJsonObject("settings") {
                putJsonArray("vnext") {
                    add(buildJsonObject {
                        put("address", server)
                        put("port", port)
                        putJsonArray("users") {
                            add(buildJsonObject {
                                put("id", userId)
                                put("encryption", "none")
                                put("flow", flow)
                            })
                        }
                    })
                }
            }
            put("streamSettings", ss)
        }
        return ProxyNode(tag, "vless", server, port, outbound)
    }

    private fun parseVmess(uri: String): ProxyNode {
        val raw = uri.substringAfter("://")
        val body = raw.substringBefore('#')
        val data = json.parseToJsonElement(base64Decode(body).decodeToString()).jsonObject
        val server = data.str("add") ?: ""
        val port = data.int("port") ?: 443
        val tag = data.str("ps")?.takeIf { it.isNotEmpty() } ?: "$server:$port"
        val tls = data.str("tls")
        val ss = streamSettings(
            data.str("net"),
            if (tls.isNullOrEmpty() || tls == "none") "none" else "tls",
            data.str("sni") ?: data.str("host") ?: server,
            data.str("fp"),
            data.str("host"),
            data.str("path"),
        )
        val outbound = buildJsonObject {
            put("tag", tag)
            put("protocol", "vmess")
            putJsonObject("settings") {
                putJsonArray("vnext") {
                    add(buildJsonObject {
                        put("address", server)
                        put("port", port)
                        putJsonArray("users") {
                            add(buildJsonObject {
                                put("id", data.str("id") ?: "")
                                put("alterId", data.int("aid") ?: 0)
                                put("security", data.str("scy")?.takeIf { it.isNotEmpty() } ?: "auto")
                            })
                        }
                    })
                }
            }
            put("streamSettings", ss)
        }
        return ProxyNode(tag, "vmess", server, port, outbound)
    }

    private fun parseTrojan(uri: String): ProxyNode {
        val p = parseUriParts(uri, 443)
        val server = p.host
        val port = p.port
        val tag = p.fragment.ifEmpty { "$server:$port" }
        val q = p.query
        val ss = streamSettings(
            q["type"] ?: "tcp",
            "tls",
            q["sni"] ?: q["peer"] ?: server,
            q["fp"],
            q["host"],
            q["path"],
            insecure = (q["allowInsecure"] ?: "0") == "1",
        )
        val password = percentDecode(p.userInfo, plusAsSpace = false)
        val outbound = buildJsonObject {
            put("tag", tag)
            put("protocol", "trojan")
            putJsonObject("settings") {
                putJsonArray("servers") {
                    add(buildJsonObject {
                        put("address", server)
                        put("port", port)
                        put("password", password)
                    })
                }
            }
            put("streamSettings", ss)
        }
        return ProxyNode(tag, "trojan", server, port, outbound)
    }

    private fun parseShadowsocks(uri: String): ProxyNode {
        var body = uri.substringAfter("://")
        var frag = ""
        if (body.contains('#')) {
            frag = body.substringAfter('#')
            body = body.substringBefore('#')
        }
        body = body.substringBefore('?')

        var method: String
        var password: String
        val hostPort: String
        if (body.contains('@')) {
            val idx = body.lastIndexOf('@')
            val userInfo = body.substring(0, idx)
            hostPort = body.substring(idx + 1)
            try {
                val decoded = base64Decode(userInfo).decodeToString()
                val colon = decoded.indexOf(':')
                method = decoded.substring(0, colon)
                password = decoded.substring(colon + 1)
            } catch (_: Exception) {
                val decoded = percentDecode(userInfo, plusAsSpace = false)
                method = decoded.substringBefore(':')
                password = decoded.substringAfter(':')
            }
        } else {
            val decoded = base64Decode(body).decodeToString()
            val idx = decoded.lastIndexOf('@')
            val userInfo = decoded.substring(0, idx)
            hostPort = decoded.substring(idx + 1)
            method = userInfo.substringBefore(':')
            password = userInfo.substringAfter(':')
        }

        val host: String
        val port: Int
        if (hostPort.startsWith("[")) {
            val end = hostPort.indexOf(']')
            host = hostPort.substring(1, end)
            port = hostPort.substring(end + 2).toIntOrNull() ?: 443
        } else {
            val colon = hostPort.lastIndexOf(':')
            host = hostPort.substring(0, colon)
            port = hostPort.substring(colon + 1).toIntOrNull() ?: 443
        }
        val tag = percentDecode(frag, plusAsSpace = false).ifEmpty { "$host:$port" }
        val outbound = buildJsonObject {
            put("tag", tag)
            put("protocol", "shadowsocks")
            putJsonObject("settings") {
                putJsonArray("servers") {
                    add(buildJsonObject {
                        put("address", host)
                        put("port", port)
                        put("method", method)
                        put("password", password)
                    })
                }
            }
        }
        return ProxyNode(tag, "shadowsocks", host, port, outbound)
    }
}

internal fun JsonObject.str(key: String): String? {
    val el = this[key] ?: return null
    if (el is JsonNull) return null
    return (el as? JsonPrimitive)?.contentOrNull ?: el.toString()
}

internal fun JsonObject.int(key: String): Int? {
    val el = this[key] as? JsonPrimitive ?: return null
    return el.intOrNull ?: el.contentOrNull?.toIntOrNull()
}

internal fun JsonObject.bool(key: String): Boolean? {
    val el = this[key] as? JsonPrimitive ?: return null
    return el.booleanOrNull
}
