package com.canfly.proxyhub.vpn

import android.net.ConnectivityManager
import android.net.DnsResolver
import android.os.Build
import android.os.CancellationSignal
import android.system.ErrnoException
import io.nekohasekai.libbox.ExchangeContext
import io.nekohasekai.libbox.Func
import io.nekohasekai.libbox.LocalDNSTransport
import java.net.InetAddress
import java.net.UnknownHostException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Локальный DNS для sing-box (сервер с type=local): резолвит через системный
 * DnsResolver на активной сети (Android 10+), для старых версий — InetAddress.
 * Без этого libbox вызывает nil-транспорт и роняет процесс.
 */
class AndroidLocalDns(private val service: ProxyVpnService) : LocalDNSTransport {
    private val executor = Executors.newCachedThreadPool()

    private fun activeNetwork() =
        runCatching { service.getSystemService(ConnectivityManager::class.java).activeNetwork }.getOrNull()

    override fun raw(): Boolean = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q

    override fun exchange(ctx: ExchangeContext, message: ByteArray) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            ctx.errorCode(RCODE_SERVFAIL)
            return
        }
        val network = activeNetwork()
        if (network == null) {
            ctx.errorCode(RCODE_SERVFAIL)
            return
        }
        val latch = CountDownLatch(1)
        val signal = CancellationSignal()
        runCatching {
            ctx.onCancel(object : Func {
                override fun invoke() {
                    signal.cancel()
                }
            })
        }
        runCatching {
            DnsResolver.getInstance().rawQuery(
                network,
                message,
                DnsResolver.FLAG_NO_RETRY,
                executor,
                signal,
                object : DnsResolver.Callback<ByteArray> {
                    override fun onAnswer(answer: ByteArray, rcode: Int) {
                        if (rcode == 0) ctx.rawSuccess(answer) else ctx.errorCode(rcode)
                        latch.countDown()
                    }

                    override fun onError(error: DnsResolver.DnsException) {
                        handleError(ctx, error)
                        latch.countDown()
                    }
                },
            )
        }.onFailure {
            ctx.errorCode(RCODE_SERVFAIL)
            latch.countDown()
        }
        if (!latch.await(10, TimeUnit.SECONDS)) ctx.errorCode(RCODE_SERVFAIL)
    }

    override fun lookup(ctx: ExchangeContext, network: String, domain: String) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            lookupLegacy(ctx, network, domain)
            return
        }
        val active = activeNetwork()
        if (active == null) {
            ctx.errorCode(RCODE_SERVFAIL)
            return
        }
        val latch = CountDownLatch(1)
        val signal = CancellationSignal()
        runCatching {
            ctx.onCancel(object : Func {
                override fun invoke() {
                    signal.cancel()
                }
            })
        }
        val type = when {
            network.endsWith("4") -> DnsResolver.TYPE_A
            network.endsWith("6") -> DnsResolver.TYPE_AAAA
            else -> 0
        }
        runCatching {
            val callback = object : DnsResolver.Callback<Collection<InetAddress>> {
                override fun onAnswer(answer: Collection<InetAddress>, rcode: Int) {
                    if (rcode == 0) {
                        val hosts = answer.mapNotNull { it.hostAddress }
                        if (hosts.isEmpty()) ctx.errorCode(RCODE_NXDOMAIN) else ctx.success(hosts.joinToString("\n"))
                    } else {
                        ctx.errorCode(rcode)
                    }
                    latch.countDown()
                }

                override fun onError(error: DnsResolver.DnsException) {
                    handleError(ctx, error)
                    latch.countDown()
                }
            }
            if (type != 0) {
                DnsResolver.getInstance().query(
                    active, domain, type, DnsResolver.FLAG_NO_RETRY, executor, signal, callback,
                )
            } else {
                DnsResolver.getInstance().query(
                    active, domain, DnsResolver.FLAG_NO_RETRY, executor, signal, callback,
                )
            }
        }.onFailure {
            ctx.errorCode(RCODE_SERVFAIL)
            latch.countDown()
        }
        if (!latch.await(10, TimeUnit.SECONDS)) ctx.errorCode(RCODE_SERVFAIL)
    }

    private fun lookupLegacy(ctx: ExchangeContext, network: String, domain: String) {
        try {
            val addresses = InetAddress.getAllByName(domain).mapNotNull { it.hostAddress }
            val filtered = when {
                network.endsWith("4") -> addresses.filter { it.contains(".") }
                network.endsWith("6") -> addresses.filter { it.contains(":") }
                else -> addresses
            }
            if (filtered.isEmpty()) ctx.errorCode(RCODE_NXDOMAIN) else ctx.success(filtered.joinToString("\n"))
        } catch (_: UnknownHostException) {
            ctx.errorCode(RCODE_NXDOMAIN)
        } catch (_: Throwable) {
            ctx.errorCode(RCODE_SERVFAIL)
        }
    }

    private fun handleError(ctx: ExchangeContext, error: DnsResolver.DnsException) {
        val cause = error.cause
        if (cause is ErrnoException) {
            ctx.errnoCode(cause.errno)
        } else {
            ctx.errorCode(RCODE_SERVFAIL)
        }
    }

    private companion object {
        const val RCODE_SERVFAIL = 2
        const val RCODE_NXDOMAIN = 3
    }
}
