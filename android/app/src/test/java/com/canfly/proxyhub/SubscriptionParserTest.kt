package com.canfly.proxyhub

import com.canfly.proxyhub.subs.SubscriptionException
import com.canfly.proxyhub.subs.SubscriptionParser
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

@OptIn(ExperimentalEncodingApi::class)
class SubscriptionParserTest {
    private fun stream(ob: JsonObject): JsonObject =
        ob["streamSettings"]!!.jsonObject

    @Test
    fun xrayJsonFiltersWarningsAndDedupesTags() {
        val cfg = """
            {
              "remarks": "real profile",
              "outbounds": [
                {"tag": "node", "protocol": "vless", "settings": {"vnext": [{"address": "1.1.1.1", "port": 443, "users": [{"id": "x"}]}]}},
                {"tag": "node", "protocol": "vless", "settings": {"vnext": [{"address": "2.2.2.2", "port": 443, "users": [{"id": "x"}]}]}},
                {"tag": "direct", "protocol": "freedom"}
              ]
            }
        """.trimIndent()
        val warn = """
            {"remarks": "⚠️ Приложение не поддерживает HWID", "outbounds": [{"tag": "node", "protocol": "vless"}]}
        """.trimIndent()
        val nodes = SubscriptionParser.parse("[$warn, $cfg]")
        assertEquals(listOf("node", "node #2"), nodes.map { it.tag })
        assertEquals("2.2.2.2", nodes[1].server)
    }

    @Test
    fun warningOnlyRaises() {
        val cfg = """[{"remarks": "⚠️ Приложение не поддерживает HWID", "outbounds": []}]"""
        assertThrows(SubscriptionException::class.java) { SubscriptionParser.parse(cfg) }
    }

    @Test
    fun vlessUriXhttp() {
        val uri = "vless://11111111-1111-1111-1111-111111111111@example.com:8443" +
            "?type=xhttp&security=tls&sni=cdn.example.com&path=%2Ftest#MyNode"
        val node = SubscriptionParser.parseUri(uri)
        assertNotNull(node)
        assertEquals("MyNode", node!!.tag)
        assertEquals(8443, node.port)
        val ss = stream(node.outbound)
        assertEquals("xhttp", ss["network"]!!.jsonPrimitive.content)
        assertEquals("/test", ss["xhttpSettings"]!!.jsonObject["path"]!!.jsonPrimitive.content)
    }

    @Test
    fun vlessRealitySpiderX() {
        val uri = "vless://11111111-1111-1111-1111-111111111111@31.76.3.212:24443" +
            "?encryption=none&security=reality&type=tcp&flow=xtls-rprx-vision" +
            "&sni=justfunk.xyz&fp=firefox&pbk=u5ZjiAzYZhICuKVDOdL2lpkS0shyj5kOFq_fKi2FgSs" +
            "&sid=401a986bf141590d&spx=%2F#Finland"
        val node = SubscriptionParser.parseUri(uri)!!
        val reality = stream(node.outbound)["realitySettings"]!!.jsonObject
        assertEquals("/", reality["spiderX"]!!.jsonPrimitive.content)
        assertEquals("firefox", reality["fingerprint"]!!.jsonPrimitive.content)
        val flow = node.outbound["settings"]!!.jsonObject["vnext"]!!.jsonArray[0]
            .jsonObject["users"]!!.jsonArray[0].jsonObject["flow"]!!.jsonPrimitive.content
        assertEquals("xtls-rprx-vision", flow)
    }

    @Test
    fun base64List() {
        val raw = "trojan://pass@example.com:443?sni=example.com#T1\n"
        val b64 = Base64.Default.encode(raw.toByteArray())
        val nodes = SubscriptionParser.parse(b64)
        assertEquals(1, nodes.size)
        assertEquals("trojan", nodes[0].protocol)
    }

    @Test
    fun directUriWithWs() {
        val uri = "vless://11111111-1111-1111-1111-111111111111@48.102.219.181:443" +
            "?security=tls&sni=de132.tcpnet.fun&fp=firefox&type=ws" +
            "&path=%2Fshop%2Fcheckout%2Fmerge#Germany"
        val nodes = SubscriptionParser.parse(uri)
        assertEquals(1, nodes.size)
        val node = nodes[0]
        assertEquals("Germany", node.tag)
        assertEquals("48.102.219.181", node.server)
        assertEquals(443, node.port)
        val ss = stream(node.outbound)
        assertEquals("ws", ss["network"]!!.jsonPrimitive.content)
        assertEquals("/shop/checkout/merge", ss["wsSettings"]!!.jsonObject["path"]!!.jsonPrimitive.content)
        val tls = ss["tlsSettings"]!!.jsonObject
        assertEquals("de132.tcpnet.fun", tls["serverName"]!!.jsonPrimitive.content)
        assertEquals("firefox", tls["fingerprint"]!!.jsonPrimitive.content)
    }

    @Test
    fun htmlResponseRaises() {
        assertThrows(SubscriptionException::class.java) {
            SubscriptionParser.parse("<!doctype html><html></html>")
        }
    }

    @Test
    fun vmessUri() {
        val payload = """
            {"v":"2","ps":"MyVmess","add":"example.org","port":"443","id":"11111111-1111-1111-1111-111111111111",
             "aid":"0","scy":"auto","net":"ws","host":"cdn.example.org","path":"/ws","tls":"tls","sni":"cdn.example.org"}
        """.trimIndent()
        val uri = "vmess://" + Base64.Default.encode(payload.toByteArray())
        val node = SubscriptionParser.parseUri(uri)!!
        assertEquals("MyVmess", node.tag)
        assertEquals("vmess", node.protocol)
        assertEquals("example.org", node.server)
        assertEquals(443, node.port)
        val ss = stream(node.outbound)
        assertEquals("ws", ss["network"]!!.jsonPrimitive.content)
        assertEquals("tls", ss["security"]!!.jsonPrimitive.content)
    }

    @Test
    fun parseEmptyRaises() {
        assertThrows(SubscriptionException::class.java) { SubscriptionParser.parse("   ") }
    }
}
