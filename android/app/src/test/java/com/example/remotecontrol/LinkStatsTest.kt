package com.example.remotecontrol

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** JVM tests for the connection report (#49). */
class LinkStatsTest {
    @Test
    fun jitterIsMeanAbsoluteDifference() {
        assertEquals(Double.NaN, jitterMs(emptyList()), 0.0)
        assertEquals(Double.NaN, jitterMs(listOf(10.0)), 0.0)
        assertEquals(0.0, jitterMs(listOf(10.0, 10.0, 10.0)), 1e-9)
        // |12-10| + |11-12| = 3 over 2 steps = 1.5
        assertEquals(1.5, jitterMs(listOf(10.0, 12.0, 11.0)), 1e-9)
    }

    @Test
    fun goodLinkScoresGoodWithPingAndLoss() {
        val r = summarizeConnection(listOf(11.0, 13.0), framesReceived = 998, framesDropped = 2)
        assertEquals("Good", r.score)
        assertEquals(11.0, r.pingMinMs, 1e-9)
        assertEquals(12.0, r.pingAvgMs, 1e-9)
        assertEquals(2.0, r.jitterMs, 1e-9)
        assertEquals(0.2, r.lossPercent, 1e-9)
        assertEquals("12 ms ping, 0.2% loss", r.reason)
    }

    @Test
    fun poorLossAndJitterScorePoorWithReason() {
        val r = summarizeConnection(
            listOf(20.0, 90.0, 25.0),
            framesReceived = 940,
            framesDropped = 60,
        )
        assertEquals("Poor", r.score)
        assertTrue(r.reason.contains("high loss"))
        assertTrue(r.reason.contains("high jitter"))
        assertTrue(r.reason.contains("6.0% loss"))
    }

    @Test
    fun poorPingScoresPoor() {
        val r = summarizeConnection(listOf(250.0, 260.0), 200, 0)
        assertEquals("Poor", r.score)
        assertTrue(r.reason.contains("high ping"))
        assertEquals(0.0, r.lossPercent, 1e-9)
    }

    @Test
    fun middleValuesScoreFair() {
        val r = summarizeConnection(
            listOf(80.0, 95.0, 100.0),
            framesReceived = 970,
            framesDropped = 20,
        )
        assertEquals("Fair", r.score)
        assertTrue(r.reason.contains("some ping"))
        assertTrue(r.reason.contains("2.0% loss"))
    }

    @Test
    fun noPingYetStillGivesALossScore() {
        val r = summarizeConnection(emptyList(), framesReceived = 0, framesDropped = 0)
        assertEquals("Good", r.score)
        assertTrue(r.pingAvgMs.isNaN())
        assertTrue(r.reason.contains("no ping yet"))
        assertTrue(r.reason.contains("0.0% loss"))
    }
}
