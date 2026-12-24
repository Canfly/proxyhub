package com.canfly.proxyhub

import android.app.Application
import android.util.Log
import com.canfly.proxyhub.core.VpnState
import com.canfly.proxyhub.storage.AppDatabase
import com.canfly.proxyhub.storage.AppRepository
import com.canfly.proxyhub.storage.Prefs
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class ProxyHubApp : Application() {
    lateinit var prefs: Prefs
        private set
    lateinit var repository: AppRepository
        private set

    override fun onCreate() {
        super.onCreate()
        installCrashHandler()
        prefs = Prefs(this)
        repository = AppRepository(AppDatabase.get(this), prefs)
        loadCrashReport()
    }

    private fun installCrashHandler() {
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            runCatching {
                val text = buildString {
                    appendLine(SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date()))
                    appendLine("thread=${thread.name}")
                    appendLine(Log.getStackTraceString(throwable))
                }
                File(filesDir, "last_crash.txt").writeText(text)
            }
            if (previous != null) previous.uncaughtException(thread, throwable) else {
                android.os.Process.killProcess(android.os.Process.myPid())
                kotlin.system.exitProcess(10)
            }
        }
    }

    /** Показать в логах панели отчёт о прошлом падении (Java и нативный Go). */
    private fun loadCrashReport() {
        val crash = File(filesDir, "last_crash.txt")
        if (crash.exists()) {
            runCatching {
                VpnState.log("error", "Прошлый запуск завершился с ошибкой:\n" + crash.readText().takeLast(4000))
                crash.delete()
            }
        }
        runCatching {
            filesDir.listFiles()?.filter { it.name.startsWith("CrashReport-") && it.length() > 0 }?.forEach { file ->
                val tail = file.readText().takeLast(4000)
                VpnState.log("error", "Отчёт ядра (${file.name}):\n$tail")
                file.delete()
            }
        }
    }
}
