package com.canfly.proxyhub.vpn

import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.IpPrefix
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Process
import android.system.OsConstants
import io.nekohasekai.libbox.BridgeOptions
import io.nekohasekai.libbox.BridgeSession
import io.nekohasekai.libbox.ConnectionOwner
import io.nekohasekai.libbox.InterfaceUpdateListener
import io.nekohasekai.libbox.Libbox
import io.nekohasekai.libbox.LocalDNSTransport
import io.nekohasekai.libbox.NeighborEntryIterator
import io.nekohasekai.libbox.NeighborUpdateListener
import io.nekohasekai.libbox.NetworkInterface as LibboxNetworkInterface
import io.nekohasekai.libbox.NetworkInterfaceIterator
import io.nekohasekai.libbox.Notification
import io.nekohasekai.libbox.PlatformInterface
import io.nekohasekai.libbox.PlatformUser
import io.nekohasekai.libbox.RoutePrefix
import io.nekohasekai.libbox.ShellSession
import io.nekohasekai.libbox.StringIterator
import io.nekohasekai.libbox.TunOptions
import io.nekohasekai.libbox.WIFIState
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface

class SimpleStringIterator(private val items: List<String>) : StringIterator {
    private var index = 0
    override fun hasNext(): Boolean = index < items.size
    override fun len(): Int = items.size
    override fun next(): String = items[index++]
}

class SimpleNetworkInterfaceIterator(
    private val items: List<LibboxNetworkInterface>,
) : NetworkInterfaceIterator {
    private var index = 0
    override fun hasNext(): Boolean = index < items.size
    override fun next(): LibboxNetworkInterface = items[index++]
}

/** Реализация PlatformInterface libbox поверх VpnService (Android). */
class VpnPlatform(private val service: ProxyVpnService) : PlatformInterface {
    private var monitorListener: InterfaceUpdateListener? = null
    private var monitorCallback: ConnectivityManager.NetworkCallback? = null
    private val localDns: LocalDNSTransport by lazy { AndroidLocalDns { underlyingNetwork() } }

    override fun usePlatformAutoDetectInterfaceControl(): Boolean = true

    override fun autoDetectInterfaceControl(fd: Int) {
        service.protect(fd)
    }

    override fun openTun(options: TunOptions): Int {
        if (android.net.VpnService.prepare(service) != null) {
            error("android: разрешение VPN не выдано")
        }
        val builder = service.Builder()
            .setSession("ProxyHub")
            .setMtu(options.getMTU())
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            builder.setMetered(false)
        }

        val inet4Address = options.getInet4Address()
        while (inet4Address.hasNext()) {
            val address = inet4Address.next()
            builder.addAddress(address.address(), address.prefix())
        }
        val inet6Address = options.getInet6Address()
        while (inet6Address.hasNext()) {
            val address = inet6Address.next()
            builder.addAddress(address.address(), address.prefix())
        }

        if (options.getAutoRoute()) {
            val dnsMode = options.getDNSMode()
            if (dnsMode == null || dnsMode.getValue() != Libbox.DNSModeDisabled) {
                val dnsServers = options.getDNSServerAddress()
                while (dnsServers.hasNext()) {
                    builder.addDnsServer(dnsServers.next())
                }
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                addRoutesApi33(builder, options)
            } else {
                addRouteList(builder, options.getInet4RouteRange())
                addRouteList(builder, options.getInet6RouteRange())
            }
            val includePackage = options.getIncludePackage()
            while (includePackage.hasNext()) {
                val packageName = includePackage.next()
                try {
                    builder.addAllowedApplication(packageName)
                } catch (_: PackageManager.NameNotFoundException) {
                    // приложение удалено — пропускаем
                }
            }
            val excludePackage = options.getExcludePackage()
            while (excludePackage.hasNext()) {
                val packageName = excludePackage.next()
                try {
                    builder.addDisallowedApplication(packageName)
                } catch (_: PackageManager.NameNotFoundException) {
                    // приложение удалено — пропускаем
                }
            }
        }

        val pfd = builder.establish() ?: error("android: разрешение VPN не выдано или отозвано")
        service.fileDescriptor = pfd
        return pfd.fd
    }

    private fun addRouteList(builder: android.net.VpnService.Builder, iterator: io.nekohasekai.libbox.RoutePrefixIterator) {
        while (iterator.hasNext()) {
            val prefix = iterator.next()
            builder.addRoute(prefix.address(), prefix.prefix())
        }
    }

    private fun addRoutesApi33(builder: android.net.VpnService.Builder, options: TunOptions) {
        val inet4RouteAddress = options.getInet4RouteAddress()
        if (inet4RouteAddress.hasNext()) {
            while (inet4RouteAddress.hasNext()) builder.addRoute(toIpPrefix(inet4RouteAddress.next()))
        } else {
            val inet4Address = options.getInet4Address()
            if (inet4Address.hasNext()) builder.addRoute("0.0.0.0", 0)
        }
        val inet6RouteAddress = options.getInet6RouteAddress()
        if (inet6RouteAddress.hasNext()) {
            while (inet6RouteAddress.hasNext()) builder.addRoute(toIpPrefix(inet6RouteAddress.next()))
        } else {
            val inet6Address = options.getInet6Address()
            if (inet6Address.hasNext()) builder.addRoute("::", 0)
        }
        val inet4Exclude = options.getInet4RouteExcludeAddress()
        while (inet4Exclude.hasNext()) builder.excludeRoute(toIpPrefix(inet4Exclude.next()))
        val inet6Exclude = options.getInet6RouteExcludeAddress()
        while (inet6Exclude.hasNext()) builder.excludeRoute(toIpPrefix(inet6Exclude.next()))
    }

    private fun toIpPrefix(prefix: RoutePrefix): IpPrefix {
        val address = prefix.address().substringBefore("/")
        return IpPrefix(InetAddress.getByName(address), prefix.prefix())
    }

    override fun findConnectionOwner(
        ipProtocol: Int,
        sourceAddress: String,
        sourcePort: Int,
        destinationAddress: String,
        destinationPort: Int,
    ): ConnectionOwner {
        val cm = service.getSystemService(ConnectivityManager::class.java)
        val owner = ConnectionOwner()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val uid = cm.getConnectionOwnerUid(
                ipProtocol,
                InetSocketAddress(sourceAddress, sourcePort),
                InetSocketAddress(destinationAddress, destinationPort),
            )
            if (uid == Process.INVALID_UID) error("android: connection owner not found")
            owner.setUserId(uid)
        } else {
            return Libbox.findConnectionOwner(ipProtocol, sourceAddress, sourcePort, destinationAddress, destinationPort)
        }
        owner.setUserName("")
        return owner
    }

    override fun startDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
        closeDefaultInterfaceMonitor(listener)
        monitorListener = listener
        val cm = service.getSystemService(ConnectivityManager::class.java)
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = notifyInterface()
            override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = notifyInterface()
            override fun onLinkPropertiesChanged(network: Network, lp: LinkProperties) = notifyInterface()
            override fun onLost(network: Network) = notifyInterface()
        }
        monitorCallback = callback
        runCatching { cm.registerDefaultNetworkCallback(callback) }
        // сообщить текущий интерфейс сразу (не из потока Go, чтобы не было реентера)
        android.os.Handler(android.os.Looper.getMainLooper()).post { notifyInterface() }
    }

    /** Сеть под VPN: активная немаршрутизируемая VPN-сеть не должна использоваться для DNS/монитора. */
    private fun isVpn(network: Network): Boolean {
        val cm = service.getSystemService(ConnectivityManager::class.java)
        val caps = cm.getNetworkCapabilities(network) ?: return true
        return caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
    }

    fun underlyingNetwork(): Network? {
        val cm = service.getSystemService(ConnectivityManager::class.java)
        return runCatching {
            val active = cm.activeNetwork
            if (active != null && !isVpn(active) &&
                cm.getNetworkCapabilities(active)?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
            ) {
                active
            } else {
                cm.allNetworks.firstOrNull { network ->
                    val caps = cm.getNetworkCapabilities(network) ?: return@firstOrNull false
                    !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) &&
                        caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                }
            }
        }.getOrNull()
    }

    private fun notifyInterface() {
        val listener = monitorListener ?: return
        val cm = service.getSystemService(ConnectivityManager::class.java)
        val network = underlyingNetwork() ?: return
        val lp = cm.getLinkProperties(network) ?: return
        val caps = cm.getNetworkCapabilities(network) ?: return
        val name = lp.interfaceName ?: return
        val index = runCatching { NetworkInterface.getByName(name)?.index ?: 0 }.getOrDefault(0)
        val expensive = !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
        runCatching { listener.updateDefaultInterface(name, index, expensive, false) }
    }

    override fun closeDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
        val callback = monitorCallback ?: return
        monitorCallback = null
        monitorListener = null
        val cm = service.getSystemService(ConnectivityManager::class.java)
        runCatching { cm.unregisterNetworkCallback(callback) }
    }

    override fun getInterfaces(): NetworkInterfaceIterator {
        val cm = service.getSystemService(ConnectivityManager::class.java)
        val networks = runCatching { cm.allNetworks }.getOrDefault(emptyArray())
        val jvmInterfaces = runCatching { NetworkInterface.getNetworkInterfaces()?.toList().orEmpty() }.getOrDefault(emptyList())
        val result = mutableListOf<LibboxNetworkInterface>()
        for (network in networks) {
            val lp = cm.getLinkProperties(network) ?: continue
            val caps = cm.getNetworkCapabilities(network) ?: continue
            val name = lp.interfaceName ?: continue
            val nif = jvmInterfaces.find { it.name == name } ?: continue
            val box = LibboxNetworkInterface()
            box.setName(name)
            box.setDNSServer(SimpleStringIterator(lp.dnsServers.mapNotNull { it.hostAddress?.substringBefore("%") }))
            box.setGateway(
                SimpleStringIterator(
                    lp.routes.filter { it.destination.prefixLength == 0 }
                        .mapNotNull { it.gateway }
                        .filterNot { it.isAnyLocalAddress }
                        .mapNotNull { it.hostAddress?.substringBefore("%") },
                ),
            )
            box.setType(
                when {
                    caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> Libbox.InterfaceTypeWIFI
                    caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> Libbox.InterfaceTypeCellular
                    caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> Libbox.InterfaceTypeEthernet
                    else -> Libbox.InterfaceTypeOther
                },
            )
            box.setIndex(nif.index)
            runCatching { box.setMTU(nif.mtu) }
            box.setAddresses(
                SimpleStringIterator(
                    nif.interfaceAddresses.mapNotNull { addr ->
                        val raw = addr.address ?: return@mapNotNull null
                        // hostAddress у link-local IPv6 содержит зону (%wlan0), а sing-box
                        // парсит строку как netip.Prefix и падает на зоне — убираем её
                        val host = if (raw is java.net.Inet6Address) {
                            java.net.InetAddress.getByAddress(raw.address)?.hostAddress
                        } else {
                            raw.hostAddress
                        }
                        host?.let { "$it/${addr.networkPrefixLength}" }
                    },
                ),
            )
            var flags = 0
            if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) {
                flags = OsConstants.IFF_UP or OsConstants.IFF_RUNNING
            }
            if (nif.isLoopback) flags = flags or OsConstants.IFF_LOOPBACK
            if (nif.isPointToPoint) flags = flags or OsConstants.IFF_POINTOPOINT
            if (nif.supportsMulticast()) flags = flags or OsConstants.IFF_MULTICAST
            box.setFlags(flags)
            box.setMetered(!caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED))
            result.add(box)
        }
        return SimpleNetworkInterfaceIterator(result)
    }

    override fun underNetworkExtension(): Boolean = false
    override fun underAppStore(): Boolean = false
    override fun includeAllNetworks(): Boolean = false
    override fun clearDNSCache() {}
    override fun readWIFIState(): WIFIState? = null
    override fun localDNSTransport(): LocalDNSTransport = localDns
    override fun startNeighborMonitor(listener: NeighborUpdateListener?) {}
    override fun closeNeighborMonitor(listener: NeighborUpdateListener?) {}
    override fun registerMyInterface(name: String?) {}
    override fun sendNotification(notification: Notification?) {}
    override fun cancelNotification(identifier: String?, typeID: Int) {}
    override fun tailscaleHostname(): String = "${Build.MANUFACTURER} ${Build.MODEL}".trim()
    override fun usePlatformBridge(): Boolean = false
    override fun usePlatformShell(): Boolean = false
    override fun checkPlatformShell() = error("not supported")
    override fun lookupUser(username: String?): PlatformUser = error("not supported")
    override fun openShellSession(
        user: PlatformUser?,
        command: String?,
        environ: StringIterator?,
        term: String?,
        rows: Int,
        cols: Int,
    ): ShellSession = error("not supported")
    override fun readSystemSSHHostKey(): String = error("not supported")
    override fun lookupSFTPServer(): String = error("not supported")
    override fun createBridge(options: BridgeOptions?): BridgeSession = error("not supported")
}
