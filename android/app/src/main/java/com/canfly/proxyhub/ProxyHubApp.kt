package com.canfly.proxyhub

import android.app.Application
import com.canfly.proxyhub.data.AppDatabase
import com.canfly.proxyhub.data.AppRepository
import com.canfly.proxyhub.data.Prefs

class ProxyHubApp : Application() {
    lateinit var prefs: Prefs
        private set
    lateinit var repository: AppRepository
        private set

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        repository = AppRepository(AppDatabase.get(this), prefs)
    }
}
