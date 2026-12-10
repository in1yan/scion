package com.example.scion_app

import android.content.Context
import android.net.wifi.WifiConfiguration
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import io.flutter.plugin.common.MethodChannel

internal object LocalOnlyHotspotController {
    data class Credentials(val ssid: String)

    private var reservation: WifiManager.LocalOnlyHotspotReservation? = null
    private var pendingResult: MethodChannel.Result? = null

    fun start(context: Context, result: MethodChannel.Result) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            result.error("UNSUPPORTED", "Local-only hotspot requires Android 8.0 or newer.", null)
            return
        }
        reservation?.let {
            result.success(credentials(it))
            return
        }
        if (pendingResult != null) {
            result.error("ALREADY_STARTING", "A local-only hotspot request is already in progress.", null)
            return
        }

        val wifiManager = context.applicationContext
            .getSystemService(Context.WIFI_SERVICE) as WifiManager
        pendingResult = result
        try {
            wifiManager.startLocalOnlyHotspot(
                object : WifiManager.LocalOnlyHotspotCallback() {
                    override fun onStarted(
                        localOnlyHotspotReservation: WifiManager.LocalOnlyHotspotReservation
                    ) {
                        if (pendingResult == null) {
                            localOnlyHotspotReservation.close()
                            return
                        }
                        reservation = localOnlyHotspotReservation
                        pendingResult?.success(credentials(localOnlyHotspotReservation))
                        pendingResult = null
                    }

                    override fun onStopped() {
                        reservation = null
                    }

                    override fun onFailed(reason: Int) {
                        pendingResult?.error(
                            "START_FAILED",
                            "Android could not start the local-only hotspot (reason $reason).",
                            reason
                        )
                        pendingResult = null
                    }
                },
                Handler(Looper.getMainLooper())
            )
        } catch (error: SecurityException) {
            pendingResult = null
            result.error("PERMISSION_DENIED", error.message, null)
        } catch (error: IllegalStateException) {
            pendingResult = null
            result.error("START_FAILED", error.message, null)
        }
    }

    fun startBlocking(context: Context): Credentials {
        check(Looper.myLooper() != Looper.getMainLooper()) {
            "Local-only hotspot must be requested off the main thread."
        }

        val latch = java.util.concurrent.CountDownLatch(1)
        var credentials: Credentials? = null
        var failure: String? = null
        start(context, object : MethodChannel.Result {
            override fun success(result: Any?) {
                val values = result as? Map<*, *>
                credentials = Credentials(values?.get("ssid") as? String ?: "")
                latch.countDown()
            }

            override fun error(code: String, message: String?, details: Any?) {
                failure = message ?: code
                latch.countDown()
            }

            override fun notImplemented() {
                failure = "Local-only hotspot is unavailable."
                latch.countDown()
            }
        })

        if (!latch.await(30, java.util.concurrent.TimeUnit.SECONDS)) {
            stop(object : MethodChannel.Result {
                override fun success(result: Any?) {}
                override fun error(code: String, message: String?, details: Any?) {}
                override fun notImplemented() {}
            })
            throw IllegalStateException("Timed out waiting for Android to start the local-only AP.")
        }
        failure?.let { throw IllegalStateException(it) }
        return credentials ?: throw IllegalStateException("Android returned no local-only AP details.")
    }

    fun stop(result: MethodChannel.Result) {
        stop()
        result.success(null)
    }

    fun stop() {
        pendingResult?.error("CANCELLED", "Local-only hotspot request was cancelled.", null)
        pendingResult = null
        reservation?.close()
        reservation = null
    }

    fun status(result: MethodChannel.Result) {
        val activeReservation = reservation
        result.success(
            activeReservation?.let {
                mapOf("active" to true, "ssid" to ssid(it), "passphrase" to passphrase(it))
            } ?: mapOf("active" to false)
        )
    }

    @Suppress("DEPRECATION")
    private fun ssid(reservation: WifiManager.LocalOnlyHotspotReservation): String =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            reservation.softApConfiguration.ssid.orEmpty()
        } else {
            reservation.wifiConfiguration?.SSID?.removeSurrounding("\"").orEmpty()
        }

    @Suppress("DEPRECATION")
    private fun passphrase(reservation: WifiManager.LocalOnlyHotspotReservation): String =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            reservation.softApConfiguration.passphrase.orEmpty()
        } else {
            reservation.wifiConfiguration?.preSharedKey?.removeSurrounding("\"").orEmpty()
        }

    private fun credentials(
        reservation: WifiManager.LocalOnlyHotspotReservation
    ): Map<String, Any> = mapOf(
        "active" to true,
        "ssid" to ssid(reservation),
        "passphrase" to passphrase(reservation)
    )
}
