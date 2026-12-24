package com.canfly.proxyhub.vpn

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import androidx.core.app.NotificationCompat
import com.canfly.proxyhub.BuildConfig
import com.canfly.proxyhub.MainActivity
import com.canfly.proxyhub.ProxyHubApp
import com.canfly.proxyhub.R
import com.canfly.proxyhub.core.BuiltConfig
import com.canfly.proxyhub.core.ConfigBuilder
import com.canfly.proxyhub.core.VpnState
import com.canfly.proxyhub.core.VpnStatus
import com.canfly.proxyhub.core.singBoxLogLevel
import com.canfly.proxyhub.monitor.HealthMonitor
import com.canfly.proxyhub.monitor.Probe
import io.nekohasekai.libbox.CommandClient
import io.nekohasekai.libbox.CommandClientHandler
import io.nekohasekai.libbox.CommandClientOptions
import io.nekohasekai.libbox.CommandServer
import io.nekohasekai.libbox.CommandServerHandler
import io.nekohasekai.libbox.ConnectionEvents
import io.nekohasekai.libbox.Libbox
import io.nekohasekai.libbox.LogIterator
import io.nekohasekai.libbox.OutboundGroupItemIterator
import io.nekohasekai.libbox.OutboundGroupIterator
import io.nekohasekai.libbox.OverrideOptions
import io.nekohasekai.libbox.SetupOptions
import io.nekohasekai.libbox.StatusMessage
import io.nekohasekai.libbox.StringIterator
import io.nekohasekai.libbox.SystemProxyStatus
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.cancel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class ProxyVpnService : VpnService(), CommandServerHandler, CommandClientHandler {
    companion object {
        const val ACTION_START = "com.canfly.proxyhub.vpn.START"
        const val ACTION_STOP = "com.canfly.proxyhub.vpn.STOP"
        const val ACTION_SELECT = "com.canfly.proxyhub.vpn.SELECT"
        const val ACTION_PROBE_ALL = "com.canfly.proxyhub.vpn.PROBE_ALL"
        const val EXTRA_TAG = "tag"
        const val CHANNEL_ID = "proxyhub_vpn"
        const val NOTIFICATION_ID = 1

        @Volatile
        private var libboxSetupDone = false

        fun start(context: Context) {
            val intent = Intent(context, ProxyVpnService::class.java).setAction(ACTION_START)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            val intent = Intent(context, ProxyVpnService::class.java).setAction(ACTION_STOP)
            runCatching { context.startService(intent) }
        }

        fun select(context: Context, tag: String) {
            val intent = Intent(context, ProxyVpnService::class.java)
                .setAction(ACTION_SELECT)
                .putExtra(EXTRA_TAG, tag)
            runCatching { context.startService(intent) }
        }

        fun probeAll(context: Context) {
            val intent = Intent(context, ProxyVpnService::class.java).setAction(ACTION_PROBE_ALL)
            runCatching { context.startService(intent) }
        }
    }

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val repository by lazy { (application as ProxyHubApp).repository }

    private var commandServer: CommandServer? = null
    private var commandClient: CommandClient? = null
    private var platform: VpnPlatform? = null
    private var builtConfig: BuiltConfig? = null
    private var healthMonitor: HealthMonitor? = null
    private var starting = false
    @Volatile
    var fileDescriptor: ParcelFileDescriptor? = null

    override fun onCreate() {
        super.onCreate()
        createChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopVpn()
                return START_NOT_STICKY
            }
            ACTION_SELECT -> {
                val tag = intent.getStringExtra(EXTRA_TAG)
                if (!tag.isNullOrEmpty() && VpnState.status.value == VpnStatus.CONNECTED) {
                    val cfg = builtConfig
                    if (cfg != null) {
                        serviceScope.launch { switchTo(tag, cfg) }
                    }
                }
                return START_STICKY
            }
            ACTION_PROBE_ALL -> {
                val cfg = builtConfig
                if (cfg != null && VpnState.status.value == VpnStatus.CONNECTED) {
                    serviceScope.launch { probeAll(cfg) }
                }
                return START_STICKY
            }
            else -> {
                if (VpnState.status.value == VpnStatus.CONNECTING || VpnState.status.value == VpnStatus.CONNECTED || starting) {
                    return START_STICKY
                }
                starting = true
                VpnState.setStatus(VpnStatus.CONNECTING, "Подготовка…")
                startForegroundCompat("Подключение…")
                serviceScope.launch { doStart() }
                return START_STICKY
            }
        }
    }

    private suspend fun doStart() {
        try {
            val cfg = repository.buildConfig()
            builtConfig = cfg
            VpnState.currentTag.value = cfg.selectedTag
            ensureLibboxSetup()

            val vpnPlatform = VpnPlatform(this)
            platform = vpnPlatform
            val server = CommandServer(this, vpnPlatform)
            server.start()
            commandServer = server

            val options = CommandClientOptions().apply {
                setStatusInterval(1_000_000_000L)
                addCommand(Libbox.CommandStatus)
                addCommand(Libbox.CommandLog)
                addCommand(Libbox.CommandGroup)
            }
            val client = Libbox.newCommandClient(this, options)
            commandClient = client

            server.startOrReloadService(cfg.json, OverrideOptions().apply { setAutoRedirect(false) })
            if (VpnState.status.value == VpnStatus.DISCONNECTING || VpnState.status.value == VpnStatus.DISCONNECTED) {
                // пользователь нажал «Отключить» во время подключения
                cleanupBlocking()
                return
            }
            runCatching { client.connect() }.onFailure {
                VpnState.log("warn", "командный клиент: ${it.message}")
            }

            withContext(Dispatchers.Main) {
                VpnState.setStatus(VpnStatus.CONNECTED, "Подключено")
                VpnState.connectedSince.value = System.currentTimeMillis()
                repository.prefs.lastConnected = true
                updateNotification("Подключено: ${cfg.selectedTag}")
            }
            VpnState.log("info", "VPN подключён: ${cfg.selectedTag}")
            starting = false
            startHealthMonitor(cfg)
            serviceScope.launch {
                val port = cfg.portByTag[cfg.selectedTag]
                if (port != null) repository.recordLatency(cfg.selectedTag, Probe.probe(port))
            }
        } catch (t: Throwable) {
            starting = false
            VpnState.log("error", "Не удалось подключиться: ${t.message ?: t.javaClass.simpleName}")
            cleanupBlocking()
            withContext(Dispatchers.Main) {
                VpnState.setStatus(VpnStatus.ERROR, t.message ?: "Ошибка подключения")
                stopForegroundCompat()
                stopSelf()
            }
        }
    }

    private fun ensureLibboxSetup() {
        if (libboxSetupDone) return
        val options = SetupOptions().apply {
            setBasePath(filesDir.path)
            setWorkingPath(filesDir.path)
            setTempPath(cacheDir.path)
            setFixAndroidStack(true)
            setLogMaxLines(3000)
            setDebug(BuildConfig.DEBUG)
            setCommandServerListenPort(0)
            setCommandServerSecret("")
        }
        Libbox.setup(options)
        libboxSetupDone = true
    }

    private fun startHealthMonitor(cfg: BuiltConfig) {
        healthMonitor?.stop()
        val monitor = HealthMonitor(
            scope = serviceScope,
            probeNode = { tag -> cfg.portByTag[tag]?.let { Probe.probe(it) } },
            switchNode = { tag -> switchTo(tag, cfg) },
            nodeTags = { cfg.nodeTags },
            selectedTag = { VpnState.currentTag.value },
            autoSwitchEnabled = { repository.autoSwitch.value },
            reserveCandidates = {
                val latencies = VpnState.latencies.value
                val current = VpnState.currentTag.value
                cfg.nodeTags.filter { it != current }.sortedWith(
                    compareBy({ latencies[it]?.delayMs ?: Int.MAX_VALUE }, { it }),
                )
            },
            onLatency = { tag, delay -> serviceScope.launch { repository.recordLatency(tag, delay) } },
            onLog = { level, msg -> serviceScope.launch { repository.addEvent(level, msg) } },
            onSwitched = { tag ->
                serviceScope.launch(Dispatchers.Main) { updateNotification("Подключено: $tag") }
            },
        )
        healthMonitor = monitor
        monitor.start()
    }

    private suspend fun switchTo(tag: String, cfg: BuiltConfig): Boolean {
        val internal = cfg.internalByTag[tag] ?: return false
        val client = commandClient ?: return false
        return try {
            withContext(Dispatchers.IO) {
                client.selectOutbound(ConfigBuilder.SELECTOR_TAG, internal)
            }
            VpnState.currentTag.value = tag
            repository.selectNode(tag)
            withContext(Dispatchers.Main) {
                if (VpnState.status.value == VpnStatus.CONNECTED) updateNotification("Подключено: $tag")
            }
            true
        } catch (t: Throwable) {
            android.util.Log.e("ProxyHub", "switch node failed: $tag -> $internal", t)
            VpnState.log("error", "Не удалось переключить узел: ${t.message}")
            false
        }
    }

    private suspend fun probeAll(cfg: BuiltConfig) {
        VpnState.log("info", "Проверка всех узлов (${cfg.nodeTags.size})…")
        withContext(Dispatchers.IO) {
            val batches = cfg.nodeTags.chunked(4)
            for (batch in batches) {
                coroutineScope {
                    batch.map { tag ->
                        async {
                            val port = cfg.portByTag[tag] ?: return@async
                            val delay = Probe.probe(port)
                            repository.recordLatency(tag, delay)
                        }
                    }.awaitAll()
                }
            }
        }
        VpnState.log("info", "Проверка узлов завершена")
    }

    private fun stopVpn(revoked: Boolean = false) {
        if (VpnState.status.value == VpnStatus.DISCONNECTED || VpnState.status.value == VpnStatus.DISCONNECTING) {
            return
        }
        VpnState.setStatus(VpnStatus.DISCONNECTING, "Отключение…")
        starting = false
        healthMonitor?.stop()
        healthMonitor = null
        serviceScope.launch {
            cleanupBlocking()
            withContext(Dispatchers.Main) {
                VpnState.setStatus(
                    VpnStatus.DISCONNECTED,
                    if (revoked) "VPN отключён системой" else "Отключено",
                )
                VpnState.currentTag.value = ""
                repository.prefs.lastConnected = false
                stopForegroundCompat()
                stopSelf()
            }
        }
    }

    private fun cleanupBlocking() {
        runCatching { commandClient?.disconnect() }
        commandClient = null
        runCatching { commandServer?.closeService() }
        runCatching { commandServer?.close() }
        commandServer = null
        runCatching { fileDescriptor?.close() }
        fileDescriptor = null
        platform = null
        builtConfig = null
    }

    override fun onRevoke() {
        stopVpn(revoked = true)
        super.onRevoke()
    }

    override fun onDestroy() {
        healthMonitor?.stop()
        healthMonitor = null
        serviceScope.cancel()
        cleanupBlocking()
        super.onDestroy()
    }

    // --- уведомление ---------------------------------------------------------

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = getSystemService(NotificationManager::class.java)
            if (manager.getNotificationChannel(CHANNEL_ID) == null) {
                val channel = NotificationChannel(
                    CHANNEL_ID,
                    "VPN-подключение",
                    NotificationManager.IMPORTANCE_LOW,
                ).apply {
                    description = "Состояние VPN ProxyHub"
                    setShowBadge(false)
                }
                manager.createNotificationChannel(channel)
            }
        }
    }

    private fun buildNotification(text: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPending = PendingIntent.getActivity(
            this, 0, openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val stopIntent = Intent(this, ProxyVpnService::class.java).setAction(ACTION_STOP)
        val stopPending = PendingIntent.getService(
            this, 1, stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("ProxyHub")
            .setContentText(text)
            .setSmallIcon(R.drawable.ic_stat_vpn)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openPending)
            .addAction(0, "Отключить", stopPending)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build()
    }

    private fun startForegroundCompat(text: String) {
        val notification = buildNotification(text)
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
                )
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
        } catch (t: Throwable) {
            VpnState.log("error", "Не удалось показать уведомление VPN: ${t.message}")
        }
    }

    private fun updateNotification(text: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.notify(NOTIFICATION_ID, buildNotification(text))
    }

    private fun stopForegroundCompat() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } else {
            @Suppress("DEPRECATION")
            stopForeground(true)
        }
    }

    // --- CommandServerHandler ------------------------------------------------

    override fun connectSSHAgent(): Int = -1

    override fun getSystemProxyStatus(): SystemProxyStatus = SystemProxyStatus().apply {
        setAvailable(false)
        setEnabled(false)
    }

    override fun serviceReload() {}

    override fun serviceStop() {
        stopVpn()
    }

    override fun setSystemProxyEnabled(enabled: Boolean) {}

    override fun triggerNativeCrash() {}

    override fun writeDebugMessage(message: String) {
        if (message.isNotBlank()) VpnState.log("debug", message)
    }

    // --- CommandClientHandler ------------------------------------------------

    override fun clearLogs() {
        // Логи приложения очищаются кнопкой в UI; команда ядра не должна их стирать.
    }

    override fun connected() {}

    override fun disconnected(message: String) {
        if (message.isNotBlank()) VpnState.log("warn", "командный канал: $message")
    }

    override fun initializeClashMode(modeList: StringIterator, currentMode: String) {}

    override fun setDefaultLogLevel(level: Int) {}

    override fun updateClashMode(newMode: String) {}

    override fun writeConnectionEvents(events: ConnectionEvents) {}

    override fun writeGroups(message: OutboundGroupIterator) {}

    override fun writeLogs(messageList: LogIterator) {
        while (messageList.hasNext()) {
            val entry = messageList.next()
            val level = entry.getLevel()
            val message = entry.getMessage() ?: ""
            if (level >= 5) {
                // debug/trace ядра не засоряют экран логов и не вытесняют события приложения
                android.util.Log.d("ProxyHub-core", message)
            } else {
                VpnState.log(singBoxLogLevel(level), message)
            }
        }
    }

    override fun writeOutbounds(message: OutboundGroupItemIterator) {}

    override fun writeStatus(message: StatusMessage) {
        if (!message.getTrafficAvailable()) return
        VpnState.traffic.value = VpnState.traffic.value.copy(
            up = message.getUplink(),
            down = message.getDownlink(),
            upTotal = message.getUplinkTotal(),
            downTotal = message.getDownlinkTotal(),
        )
    }
}
