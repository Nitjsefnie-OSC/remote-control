package com.example.remotecontrol

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** JVM tests for the input resend timer (#48). */
class InputResendTest {
    @Test
    fun resendTimerIsThirtyMsWhenPingIsUnknownOrLow() {
        assertEquals(30_000_000L, inputResendNs(Double.NaN))
        assertEquals(30_000_000L, inputResendNs(0.0))
        assertEquals(30_000_000L, inputResendNs(12.0))
        assertEquals(30_000_000L, inputResendNs(30.0))
    }

    @Test
    fun resendTimerFollowsTheMeasuredRttAboveThirtyMs() {
        // Mobile data: RTT 40 ms -> resend after 40 ms, not 30 ms.
        assertEquals(40_000_000L, inputResendNs(40.0))
        assertEquals(250_000_000L, inputResendNs(250.0))
        assertTrue(inputResendNs(80.0) > INPUT_RESEND_MIN_NS)
    }
}
