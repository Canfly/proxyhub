package com.canfly.proxyhub

import com.canfly.proxyhub.core.ConfigBuilder
import com.canfly.proxyhub.core.ConfigException
import com.canfly.proxyhub.storage.NodeEntity
import com.canfly.proxyhub.subs.SubscriptionParser
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class ConfigBuilderTest {
    private val json = Json { ignoreUnknownKeys = true }

    private fun node(tag: String, uri: String): NodeEntity {
        val parsed = SubscriptionParser.parseUri(uri)!!
        return NodeEntity(
            tag = tag,
            protocol = parsed.protocol,
            server = parsed.server,
            port = parsed.port,
            outboundJson = parsed.outbound.toString(),
        )
    }

    private val vlessReality =
        "vless://11111111-1111-1111-1111-111111111111@example.com:443" +
            "?security=reality&type=tcp&flow=xtls-rprx-vision&sni=example.com&fp=chrome" +
            "&pbk=u5ZjiAzYZhICuKVDOdL2lpkS0shyj5kOFq_fKi2FgSs&sid=401a986bf141590d&spx=%2F#Reality"

    private val trojanWs =
        "trojan://pass@example.org:443?type=ws&path=%2Fws&sni=example.org&security=tls#Trojan"

    private val xhttp =
        "vless://11111111-1111-1111-1111-111111111111@example.com:8443" +
            "?type=xhttp&security=tls&sni=cdn.example.com&path=%2Ftest#Xhttp"

    @Test
    fun buildsSelectorWithAllNodesAndProbes() {
        val nodes = listOf(node("Reality", vlessReality), node("Trojan", trojanWs))
        val cfg = ConfigBuilder.build(nodes, "Trojan")
        val root = json.parseToJsonElement(cfg.json).jsonObject

        val outbounds = root["outbounds"]!!.jsonArray
        val selector = outbounds[0].jsonObject
        assertEquals("selector", selector["type"]!!.jsonPrimitive.content)
        assertEquals("proxy", selector["tag"]!!.jsonPrimitive.content)
        assertEquals("out-1", selector["default"]!!.jsonPrimitive.content)
        assertEquals(listOf("out-0", "out-1"), selector["outbounds"]!!.jsonArray.map { it.jsonPrimitive.content })

        val vless = outbounds[1].jsonObject
        assertEquals("vless", vless["type"]!!.jsonPrimitive.content)
        assertEquals("out-0", vless["tag"]!!.jsonPrimitive.content)
        val tls = vless["tls"]!!.jsonObject
        assertEquals("example.com", tls["server_name"]!!.jsonPrimitive.content)
        assertNotNull(tls["reality"]!!.jsonObject["public_key"]!!.jsonPrimitive.content)
        assertEquals("xtls-rprx-vision", vless["flow"]!!.jsonPrimitive.content)

        val trojan = outbounds[2].jsonObject
        assertEquals("trojan", trojan["type"]!!.jsonPrimitive.content)
        assertEquals("ws", trojan["transport"]!!.jsonObject["type"]!!.jsonPrimitive.content)

        val inbounds = root["inbounds"]!!.jsonArray.map { it.jsonObject }
        assertEquals(2, inbounds.count { it["tag"]!!.jsonPrimitive.content.startsWith("probe-") })
        assertEquals("tun", inbounds[0]["type"]!!.jsonPrimitive.content)

        val rules = root["route"]!!.jsonObject["rules"]!!.jsonArray.map { it.jsonObject }
        assertTrue(rules.any { rule -> rule["outbound"]?.jsonPrimitive?.content == "out-0" })
        assertTrue(rules.any { rule -> rule["outbound"]?.jsonPrimitive?.content == "out-1" })
        assertEquals("proxy", root["route"]!!.jsonObject["final"]!!.jsonPrimitive.content)

        assertEquals("Trojan", cfg.selectedTag)
        assertEquals(listOf("Trojan", "Reality").toSet(), cfg.nodeTags.toSet())
    }

    @Test
    fun skipsUnsupportedXhttpButKeepsOthers() {
        val nodes = listOf(node("Xhttp", xhttp), node("Reality", vlessReality))
        val cfg = ConfigBuilder.build(nodes, "Xhttp")
        assertTrue(cfg.skipped.containsKey("Xhttp"))
        assertTrue(cfg.skipped["Xhttp"]!!.contains("XHTTP"))
        assertEquals(listOf("Reality"), cfg.nodeTags)
        // выбранный XHTTP недоступен — берём первый поддерживаемый
        assertEquals("Reality", cfg.selectedTag)
    }

    @Test
    fun noSupportedNodesRaises() {
        val nodes = listOf(node("Xhttp", xhttp))
        val error = assertThrows(ConfigException::class.java) { ConfigBuilder.build(nodes, "Xhttp") }
        assertTrue(error.message!!.contains("Нет поддерживаемых узлов"))
    }

    @Test
    fun emptyNodesRaises() {
        assertThrows(ConfigException::class.java) { ConfigBuilder.build(emptyList(), null) }
    }

    @Test
    fun routeRulesUseSingBoxInboundField() {
        val nodes = listOf(node("Reality", vlessReality), node("Trojan", trojanWs))
        val root = json.parseToJsonElement(ConfigBuilder.build(nodes, "Reality").json).jsonObject
        val rules = root["route"]!!.jsonObject["rules"]!!.jsonArray.map { it.jsonObject }
        val probeRule = rules.first { it.containsKey("inbound") }
        assertEquals(listOf("probe-0"), probeRule["inbound"]!!.jsonArray.map { it.jsonPrimitive.content })
        assertTrue(rules.none { it.containsKey("inboundTag") })
    }

    @Test
    fun generatedConfigPassesSingBoxCheckWhenBinaryAvailable() {
        val candidates = listOf(
            System.getenv("PROXYHUB_SINGBOX"),
            "../../bin/sing-box",
            "../bin/sing-box",
            "bin/sing-box",
        ).filterNotNull().map { java.io.File(it) }
        val binary = candidates.firstOrNull { it.isFile && it.canExecute() }
        org.junit.Assume.assumeTrue("sing-box binary not available", binary != null)

        val vmessPayload = """{"v":"2","ps":"VMess","add":"example.org","port":"443","id":"11111111-1111-1111-1111-111111111111",
            "aid":"0","net":"ws","path":"/ws","host":"cdn.example.org","tls":"tls","sni":"cdn.example.org"}"""
        val vmessUri = "vmess://" + java.util.Base64.getEncoder().encodeToString(vmessPayload.toByteArray())
        val nodes = listOf(
            node("Reality", vlessReality),
            node("Trojan", trojanWs),
            node("VMess", vmessUri),
            node("SS", "ss://YWVzLTI1Ni1nY206cGFzc3dvcmQ=@example.net:8388#SS"),
            node(
                "GRPC",
                "vless://11111111-1111-1111-1111-111111111111@example.com:443" +
                    "?type=grpc&serviceName=svc&security=tls&sni=example.com#GRPC",
            ),
            node(
                "HTTPUpgrade",
                "vless://11111111-1111-1111-1111-111111111111@example.com:443" +
                    "?type=httpupgrade&path=%2Fup&host=cdn.example.com&security=tls&sni=example.com#HTTPUpgrade",
            ),
            node(
                "H2",
                "vless://11111111-1111-1111-1111-111111111111@example.com:443" +
                    "?type=http&path=%2Fh2&host=cdn.example.com&security=tls&sni=example.com#H2",
            ),
        )
        val cfg = ConfigBuilder.build(nodes, "Reality")
        val tmp = java.io.File.createTempFile("proxyhub-config", ".json")
        try {
            tmp.writeText(cfg.json)
            val process = ProcessBuilder(binary!!.absolutePath, "check", "-c", tmp.absolutePath)
                .redirectErrorStream(true)
                .start()
            val output = process.inputStream.bufferedReader().readText()
            val code = process.waitFor()
            assertEquals("sing-box check failed: $output", 0, code)
        } finally {
            tmp.delete()
        }
    }
}
