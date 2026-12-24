package com.canfly.proxyhub.storage

import androidx.room.Dao
import androidx.room.Delete
import androidx.room.Insert
import androidx.room.Query
import androidx.room.Update
import kotlinx.coroutines.flow.Flow

@Dao
interface SubDao {
    @Query("SELECT * FROM subs ORDER BY id")
    fun all(): Flow<List<SubEntity>>

    @Query("SELECT * FROM subs ORDER BY id")
    suspend fun list(): List<SubEntity>

    @Query("SELECT * FROM subs WHERE url = :url LIMIT 1")
    suspend fun findByUrl(url: String): SubEntity?

    @Query("SELECT * FROM subs WHERE id = :id LIMIT 1")
    suspend fun findById(id: Long): SubEntity?

    @Insert
    suspend fun insert(sub: SubEntity): Long

    @Update
    suspend fun update(sub: SubEntity)

    @Delete
    suspend fun delete(sub: SubEntity)

    @Query("UPDATE subs SET enabled = :enabled WHERE id = :id")
    suspend fun setEnabled(id: Long, enabled: Boolean)

    @Query("UPDATE subs SET nodeCount = :count, updatedAt = :updatedAt WHERE id = :id")
    suspend fun updateCount(id: Long, count: Int, updatedAt: Long)
}

@Dao
interface NodeDao {
    @Query("SELECT * FROM nodes ORDER BY id")
    fun all(): Flow<List<NodeEntity>>

    @Query("SELECT n.* FROM nodes n LEFT JOIN subs s ON n.subId = s.id WHERE s.id IS NULL OR s.enabled = 1 ORDER BY n.id")
    fun activeFlow(): Flow<List<NodeEntity>>

    @Query("SELECT * FROM nodes ORDER BY id")
    suspend fun list(): List<NodeEntity>

    @Query("SELECT tag FROM nodes WHERE subId != :subId OR subId IS NULL")
    suspend fun tagsExcept(subId: Long): List<String>

    @Query("DELETE FROM nodes WHERE subId = :subId")
    suspend fun deleteBySub(subId: Long)

    @Insert
    suspend fun insertAll(nodes: List<NodeEntity>)
}

@Dao
interface LatencyDao {
    @Insert
    suspend fun insert(entity: LatencyEntity)
}

@Dao
interface EventDao {
    @Insert
    suspend fun insert(entity: EventEntity)

    @Query("SELECT * FROM events ORDER BY id DESC LIMIT :limit")
    suspend fun recent(limit: Int): List<EventEntity>
}
