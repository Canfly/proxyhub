package com.canfly.proxyhub

import com.canfly.proxyhub.monitor.AutoSwitchPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AutoSwitchPolicyTest {
    @Test
    fun switchesOnlyAfterThresholdFailures() {
        val policy = AutoSwitchPolicy(2)
        assertFalse(policy.record(true))
        assertFalse(policy.record(false))
        assertEquals(1, policy.failures)
        // успех сбрасывает счётчик
        assertFalse(policy.record(true))
        assertEquals(0, policy.failures)
        assertFalse(policy.record(false))
        assertTrue(policy.record(false))
        assertEquals(2, policy.failures)
        policy.reset()
        assertEquals(0, policy.failures)
    }

    @Test
    fun picksFastestLiveCandidate() {
        val best = AutoSwitchPolicy.pickBest(
            listOf("dead" to null, "slow" to 320, "fast" to 45, "mid" to 120),
        )
        assertEquals("fast" to 45, best)
    }

    @Test
    fun noLiveCandidatesReturnsNull() {
        assertNull(AutoSwitchPolicy.pickBest(listOf("a" to null, "b" to null)))
        assertNull(AutoSwitchPolicy.pickBest(emptyList()))
    }
}
