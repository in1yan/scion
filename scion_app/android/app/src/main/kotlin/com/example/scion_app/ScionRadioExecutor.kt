package com.example.scion_app

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.core.content.ContextCompat
import dev.basharat.flutter_native_overlay.NativeOverlayManager
import rikka.shizuku.Shizuku
import java.io.InputStream
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Enables the local-only AP through Android and Bluetooth through Shizuku.
 *
 * A trigger starts the local-only AP and Bluetooth so nearby rescuers can find
 * the phone without changing the Wi-Fi setting or turning off the screen.
 */
internal object ScionRadioExecutor {
    data class CommandResult(val command: String, val exitCode: Int, val output: String) {
        val succeeded: Boolean get() = exitCode == 0
    }

    fun hasShizuku(): Boolean = try {
        Shizuku.pingBinder() &&
            Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
    } catch (_: Exception) {
        false
    }

    /** Existing Wi-Fi search on/off used by the scheduler and the laptop BLE path. */
    fun setWifi(context: Context, enabled: Boolean) {
        requireShizuku()
        val action = if (enabled) "enabled" else "disabled"
        val result = firstSuccess(
            "cmd -w wifi set-wifi-enabled $action",
            if (enabled) "svc wifi enable" else "svc wifi disable"
        )
        check(result.succeeded) { "Wi-Fi command failed (${result.output})" }

        val message = if (enabled) {
            "Wi-Fi enabled for the rescue-search demo."
        } else {
            "Wi-Fi paused; rescue search is unavailable."
        }
        showGlobalOverlay(context, message)
        notify(context, "SCION rescue search updated", message)
    }

    /** Starts the local-only AP and Bluetooth without changing Wi-Fi or screen state. */
    fun enableRescueRadios(context: Context, source: String): Boolean {
        var detail: String
        var success: Boolean
        try {
            requireShizuku()
            val bluetooth = enableBluetooth()
            val localAp = try {
                val credentials = LocalOnlyHotspotController.startBlocking(context)
                CommandResult("local-only-ap", 0, "SSID=${credentials.ssid}")
            } catch (error: Exception) {
                CommandResult("local-only-ap", 1, error.message ?: error.javaClass.simpleName)
            }
            success = localAp.succeeded && bluetooth.succeeded
            val beacon = if (bluetooth.succeeded) {
                setupLocationBeacon(context)
            } else {
                "location=skipped"
            }
            detail = buildString {
                append(if (success) "Local-only AP + Bluetooth enabled" else "Could not enable all rescue radios")
                append("; Wi-Fi unchanged")
                append(" [local-ap=")
                append(statusWord(localAp))
                append(", bluetooth=")
                append(statusWord(bluetooth))
                append("]")
                if (success && localAp.output.isNotBlank()) {
                    append(' ')
                    append(localAp.output)
                }
                append(' ')
                append(beacon)
            }
        } catch (error: Exception) {
            success = false
            detail = "Rescue radio trigger failed: ${error.message ?: error.javaClass.simpleName}"
        }

        ScionTriggerState.record(source, success, detail)
        showGlobalOverlay(context, detail)
        notify(context, "SCION rescue trigger", detail)
        return success
    }

    fun stopRescueRadios(context: Context): Boolean {
        var detail: String
        var success: Boolean
        try {
            LocalOnlyHotspotController.stop()
            requireShizuku()
            val bluetooth = disableBluetooth()
            success = bluetooth.succeeded
            detail = if (success) {
                "Rescue simulation stopped: local-only AP and Bluetooth disabled; Wi-Fi unchanged."
            } else {
                "Could not disable Bluetooth (${statusWord(bluetooth)}); local-only AP stopped and Wi-Fi unchanged."
            }
        } catch (error: Exception) {
            success = false
            detail = "Could not stop rescue simulation: ${error.message ?: error.javaClass.simpleName}"
        }

        ScionTriggerState.record("manual_stop", success, detail)
        showGlobalOverlay(context, detail)
        notify(context, "SCION rescue simulation stopped", detail)
        return success
    }

    /**
     * Grants the runtime permissions the beacon needs, enables location and
     * advertises a fresh fix through [BleWifiControlService]. Returns a short
     * status fragment for the trigger notification.
     */
    private fun setupLocationBeacon(context: Context): String {
        grantBeaconPermissions(context.packageName)
        runCommand("cmd location set-location-enabled true")
        runCommand("settings put secure location_mode 3")
        val location = resolveLocation(context) ?: return "location=unavailable"
        val text = String.format(
            Locale.US,
            "%.6f,%.6f",
            location.latitude,
            location.longitude
        )
        BleWifiControlService.locationText = text
        return try {
            val intent = Intent(context, BleWifiControlService::class.java)
                .setAction(BleWifiControlService.ACTION_START_BEACON)
                .putExtra(BleWifiControlService.EXTRA_LOCATION, text)
            ContextCompat.startForegroundService(context, intent)
            "location=$text"
        } catch (error: Exception) {
            "location=$text (beacon failed: ${error.message ?: error.javaClass.simpleName})"
        }
    }

    private fun grantBeaconPermissions(packageName: String) {
        val permissions = listOf(
            Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION,
            Manifest.permission.ACCESS_BACKGROUND_LOCATION,
            Manifest.permission.BLUETOOTH_CONNECT,
            Manifest.permission.BLUETOOTH_ADVERTISE
        )
        for (permission in permissions) {
            runCommand("pm grant $packageName $permission")
        }
        runCommand("appops set $packageName android:fine_location allow")
        runCommand("appops set $packageName android:coarse_location allow")
    }

    private fun resolveLocation(context: Context): Location? {
        val manager =
            context.getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return null
        var best: Location? = null
        for (provider in locationProviders()) {
            try {
                val candidate = manager.getLastKnownLocation(provider) ?: continue
                if (best == null || candidate.time > best.time) best = candidate
            } catch (_: Exception) {
            }
        }
        if (
            best != null &&
            System.currentTimeMillis() - best.time < LAST_LOCATION_MAX_AGE_MS
        ) {
            return best
        }
        return requestCurrentLocation(context, manager) ?: best
    }

    private fun locationProviders(): List<String> {
        val providers = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            providers.add(LocationManager.FUSED_PROVIDER)
        }
        providers.add(LocationManager.GPS_PROVIDER)
        providers.add(LocationManager.NETWORK_PROVIDER)
        providers.add(LocationManager.PASSIVE_PROVIDER)
        return providers
    }

    private fun requestCurrentLocation(
        context: Context,
        manager: LocationManager
    ): Location? {
        val latch = CountDownLatch(1)
        val result = arrayOfNulls<Location>(1)
        val delivered = AtomicBoolean(false)
        val accept: (Location?) -> Unit = { location ->
            if (location != null && delivered.compareAndSet(false, true)) {
                result[0] = location
                latch.countDown()
            }
        }
        val providers = listOf(
            LocationManager.NETWORK_PROVIDER,
            LocationManager.GPS_PROVIDER
        )
        var requested = false

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val executor = ContextCompat.getMainExecutor(context)
            for (provider in providers) {
                try {
                    manager.getCurrentLocation(provider, null, executor) { location ->
                        accept(location)
                    }
                    requested = true
                } catch (_: Exception) {
                }
            }
        } else {
            val listener = object : LocationListener {
                override fun onLocationChanged(location: Location) = accept(location)
                override fun onProviderEnabled(provider: String) {}
                override fun onProviderDisabled(provider: String) {}
                override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}
            }
            for (provider in providers) {
                try {
                    manager.requestSingleUpdate(provider, listener, Looper.getMainLooper())
                    requested = true
                } catch (_: Exception) {
                }
            }
        }

        if (!requested) return null
        try {
            latch.await(LOCATION_FIX_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
        return result[0]
    }

    fun notify(context: Context, title: String, message: String) {
        if (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return
        }

        val manager =
            context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(
                NotificationChannel(
                    CHANNEL_ID,
                    CHANNEL_NAME,
                    NotificationManager.IMPORTANCE_DEFAULT
                )
            )
        }

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_ID)
        } else {
            Notification.Builder(context)
        }
        manager.notify(
            (System.currentTimeMillis() % Int.MAX_VALUE).toInt(),
            builder
                .setSmallIcon(R.drawable.ic_stat_wifi)
                .setContentTitle(title)
                .setContentText(message)
                .setAutoCancel(true)
                .build()
        )
    }

    fun showGlobalOverlay(context: Context, message: String) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(context)) {
            return
        }

        val shown = CountDownLatch(1)
        Handler(Looper.getMainLooper()).post {
            try {
                NativeOverlayManager(context).showOverlay(
                    "SCION rescue trigger",
                    message,
                    null,
                    null,
                    android.graphics.Color.rgb(23, 50, 77),
                    android.graphics.Color.WHITE,
                    android.graphics.Color.rgb(224, 231, 239),
                    android.graphics.Color.DKGRAY,
                    android.graphics.Color.WHITE,
                    16f,
                    "top",
                    0,
                    100,
                    isDraggable = false,
                    durationMs = TimeUnit.SECONDS.toMillis(4)
                )
            } finally {
                shown.countDown()
            }
        }
        shown.await(2, TimeUnit.SECONDS)
    }

    private fun enableBluetooth(): CommandResult = firstSuccess(
        "cmd bluetooth_manager enable",
        "svc bluetooth enable"
    )

    private fun disableBluetooth(): CommandResult = firstSuccess(
        "cmd bluetooth_manager disable",
        "svc bluetooth disable"
    )

    private fun statusWord(result: CommandResult): String =
        if (result.succeeded) "ON" else "FAILED"

    private fun requireShizuku() {
        check(Shizuku.pingBinder()) { "Shizuku is not running." }
        check(Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
            "Shizuku permission is not granted."
        }
    }

    private fun firstSuccess(vararg commands: String): CommandResult {
        var last = CommandResult("", 1, "No command available")
        for (command in commands) {
            val result = runCommand(command)
            if (result.succeeded) return result
            last = result
        }
        return last
    }

    private fun runCommand(command: String): CommandResult {
        val process = Shizuku.newProcess(arrayOf("sh", "-c", command), null, "/")
        val stdout = StringBuilder()
        val stderr = StringBuilder()
        val outThread = drain(process.inputStream, stdout)
        val errThread = drain(process.errorStream, stderr)
        val exitCode = try {
            process.waitFor()
        } finally {
            outThread.join()
            errThread.join()
            process.destroy()
        }
        val output = listOf(stdout.toString().trim(), stderr.toString().trim())
            .filter { it.isNotEmpty() }
            .joinToString(" ")
            .ifEmpty { "exit $exitCode" }
        return CommandResult(command, exitCode, output)
    }

    private fun drain(stream: InputStream, target: StringBuilder): Thread =
        Thread {
            stream.bufferedReader().use { reader ->
                while (true) {
                    val line = reader.readLine() ?: break
                    synchronized(target) { target.append(line).append('\n') }
                }
            }
        }.apply { start() }

    private const val LAST_LOCATION_MAX_AGE_MS = 5 * 60 * 1000L
    private const val LOCATION_FIX_TIMEOUT_SECONDS = 15L
    private const val CHANNEL_ID = "wifi_toggle"
    private const val CHANNEL_NAME = "Wi-Fi changes"
}
