package com.canfly.proxyhub.storage

import android.content.Context
import android.content.SharedPreferences

/** Настройки и HWID в приватном хранилище приложения. */
class Prefs(context: Context) {
    private val sp: SharedPreferences =
        context.applicationContext.getSharedPreferences("proxyhub", Context.MODE_PRIVATE)

    var selectedTag: String
        get() = sp.getString(KEY_SELECTED_TAG, "") ?: ""
        set(value) {
            sp.edit().putString(KEY_SELECTED_TAG, value).apply()
        }

    var autoSwitch: Boolean
        get() = sp.getBoolean(KEY_AUTO_SWITCH, true)
        set(value) {
            sp.edit().putBoolean(KEY_AUTO_SWITCH, value).apply()
        }

    var lastConnected: Boolean
        get() = sp.getBoolean(KEY_LAST_CONNECTED, false)
        set(value) {
            sp.edit().putBoolean(KEY_LAST_CONNECTED, value).apply()
        }

    val favorites: Set<String>
        get() = sp.getStringSet(KEY_FAVORITES, emptySet())?.toSet() ?: emptySet()

    fun addFavorite(tag: String) {
        sp.edit().putStringSet(KEY_FAVORITES, favorites + tag).apply()
    }

    fun removeFavorite(tag: String) {
        sp.edit().putStringSet(KEY_FAVORITES, favorites - tag).apply()
    }

    val hwid: String
        get() = sp.getString(KEY_HWID, null) ?: resetHwid()

    fun resetHwid(): String {
        val value = java.util.UUID.randomUUID().toString()
        sp.edit().putString(KEY_HWID, value).apply()
        return value
    }

    private companion object {
        const val KEY_SELECTED_TAG = "selected_tag"
        const val KEY_AUTO_SWITCH = "auto_switch"
        const val KEY_HWID = "hwid"
        const val KEY_LAST_CONNECTED = "last_connected"
        const val KEY_FAVORITES = "favorites"
    }
}
