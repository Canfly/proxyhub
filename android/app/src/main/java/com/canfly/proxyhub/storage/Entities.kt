package com.canfly.proxyhub.storage

import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "subs")
data class SubEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val url: String,
    val name: String,
    val updatedAt: Long = 0,
    val nodeCount: Int = 0,
    val enabled: Boolean = true,
)

@Entity(tableName = "nodes")
data class NodeEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val subId: Long? = null,
    val tag: String,
    val protocol: String? = null,
    val server: String? = null,
    val port: Int? = null,
    val outboundJson: String,
    val addedAt: Long = 0,
)

@Entity(tableName = "latency")
data class LatencyEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val ts: Long,
    val tag: String,
    val delayMs: Int?,
    val ok: Boolean,
)

@Entity(tableName = "events")
data class EventEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val ts: Long,
    val level: String,
    val msg: String,
)
