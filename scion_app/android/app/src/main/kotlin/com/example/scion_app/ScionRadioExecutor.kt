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
 * Runs the radio changes (Wi-Fi, Bluetooth, hotspot) through Shizuku's shell.
 *
 * A trigger turns on both the hotspot and Bluetooth so the phone becomes
 * discoverable to rescuers. Wi-Fi is turned on first because the Android
 * soft-AP generally needs the Wi-Fi radio up before it can start.
 */
internal object ScionRadioExecutor {
    const val HOTSPOT_SSID = "SCION-Rescue"
    const val HOTSPOT_PASSPHRASE = "scionrescue"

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

    /**
     * Turns on hotspot and Bluetooth (and brings Wi-Fi up first). Returns true
     * only when both the hotspot and Bluetooth commands reported success.
     */
    fun enableRescueRadios(context: Context, source: String): Boolean {
        var detail: String
        var success: Boolean
        try {
            requireShizuku()
            val wifi = enableWifi()
            val bluetooth = enableBluetooth()
            val hotspot = enableHotspot()
            success = hotspot.succeeded && bluetooth.succeeded
            val beacon = if (bluetooth.succeeded) {
                setupLocationBeacon(context)
            } else {
                "location=skipped"
            }
            detail = buildString {
                append(if (success) "Hotspot + Bluetooth enabled" else "Could not enable all rescue radios")
                append(" [hotspot=")
                append(statusWord(hotspot))
                append(", bluetooth=")
                append(statusWord(bluetooth))
                append(", wifi=")
                append(statusWord(wifi))
                append("]")
                if (success && hotspot.output.isNotBlank()) {
                    append(' ')
                    append(hotspot.output)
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
        if (success) {
            sleepFor(2500)
            turnScreenOff()
        }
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

    private fun turnScreenOff() {
        try {
            runCommand("input keyevent KEYCODE_SLEEP")
        } catch (_: Exception) {
        }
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

    private fun enableWifi(): CommandResult = firstSuccess(
        "cmd -w wifi set-wifi-enabled enabled",
        "svc wifi enable"
    )

    private fun enableBluetooth(): CommandResult = firstSuccess(
        "cmd bluetooth_manager enable",
        "svc bluetooth enable"
    )

    private fun enableHotspot(): CommandResult {
        val shellResult = firstSuccess(
            "cmd -w wifi start-softap $HOTSPOT_SSID wpa2 $HOTSPOT_PASSPHRASE",
            "cmd -w wifi start-softap $HOTSPOT_SSID open",
            "cmd -w wifi set-wifi-ap-enabled enabled"
        )
        if (shellResult.succeeded) return shellResult
        return enableHotspotViaUi()
    }

    /**
     * ColorOS removes the `cmd wifi start-softap` shell command. In that case we
     * drive the system Settings app through the Shizuku shell: wake the screen,
     * open Tethering settings, tap the "Personal hotspot" entry and flip its
     * switch. The taps are injected as the shell user, so no extra hotspot
     * permission is needed.
     */
    private fun enableHotspotViaUi(): CommandResult {
        val label = "ui-hotspot"
        runCommand("input keyevent KEYCODE_WAKEUP")
        runCommand("wm dismiss-keyguard")
        val start = runCommand("am start -a android.settings.TETHER_SETTINGS")
        if (!start.succeeded) {
            return CommandResult(label, 1, "Could not open tethering settings: ${start.output}")
        }
        sleepFor(1800)

        var nodes = dumpUiNodes()
        var loadAttempts = 0
        while (
            !isHotspotPage(nodes) &&
            nodes.none { it.label.contains("personal hotspot", ignoreCase = true) } &&
            loadAttempts < 4
        ) {
            sleepFor(1200)
            nodes = dumpUiNodes()
            loadAttempts++
        }
        if (!isHotspotPage(nodes)) {
            val row = nodes
                .filter { it.label.contains("personal hotspot", ignoreCase = true) && it.y1 > 150 }
                .minByOrNull { it.y1 }
                ?: return CommandResult(label, 1, "Personal hotspot entry not found")
            runCommand("input tap ${row.centerX} ${row.centerY}")
            var attempts = 0
            while (attempts < 3) {
                sleepFor(1500)
                nodes = dumpUiNodes()
                if (isHotspotPage(nodes)) break
                attempts++
            }
        }
        if (!isHotspotPage(nodes)) {
            return CommandResult(label, 1, "Hotspot settings page did not open")
        }

        val initialToggle = mainHotspotSwitch(nodes)
            ?: return CommandResult(label, 1, "Hotspot switch not found")
        if (initialToggle.label.equals("On", ignoreCase = true)) {
            return finishHotspotUi(label, nodes)
        }

        runCommand("input tap ${initialToggle.centerX} ${initialToggle.centerY}")
        sleepFor(3500)
        nodes = dumpUiNodes()
        var toggle: UiNode? = mainHotspotSwitch(nodes)
        if (toggle != null && toggle.label.equals("On", ignoreCase = true)) {
            return finishHotspotUi(label, nodes)
        }

        val confirm = nodes.firstOrNull {
            it.label.matches(Regex("(?i)(ok|turn on|allow|confirm|yes|got it)"))
        }
        if (confirm != null) {
            runCommand("input tap ${confirm.centerX} ${confirm.centerY}")
            sleepFor(2500)
            nodes = dumpUiNodes()
            toggle = mainHotspotSwitch(nodes)
            if (toggle != null && toggle.label.equals("On", ignoreCase = true)) {
                return finishHotspotUi(label, nodes)
            }
        }

        runCommand("input keyevent KEYCODE_HOME")
        val state = toggle?.label ?: "unknown"
        return CommandResult(label, 1, "Hotspot still $state after tapping")
    }

    private fun finishHotspotUi(label: String, nodes: List<UiNode>): CommandResult {
        runCommand("input keyevent KEYCODE_HOME")
        val ssid = hotspotSsid(nodes)
        return CommandResult(label, 0, if (ssid != null) "SSID=$ssid" else "")
    }

    private fun isHotspotPage(nodes: List<UiNode>): Boolean = nodes.any {
        it.text.contains("hotspot settings", ignoreCase = true) ||
            it.text.contains("connection management", ignoreCase = true) ||
            it.text.startsWith("Name:", ignoreCase = true)
    }

    private fun mainHotspotSwitch(nodes: List<UiNode>): UiNode? =
        nodes.filter { it.cls == "android.widget.Switch" }.minByOrNull { it.y1 }

    private fun hotspotSsid(nodes: List<UiNode>): String? {
        val line = nodes.firstOrNull {
            it.text.startsWith("Name:", ignoreCase = true)
        }?.text ?: return null
        return line
            .substringAfter("Name:", "")
            .split("&#10;", "\n")
            .first()
            .trim()
            .ifEmpty { null }
    }

    private fun dumpUiNodes(): List<UiNode> {
        repeat(2) { attempt ->
            val dump = runCommand(
                "uiautomator dump /data/local/tmp/scion_ui.xml >/dev/null 2>&1; " +
                    "cat /data/local/tmp/scion_ui.xml"
            )
            if (dump.output.contains("<hierarchy")) {
                return parseUiNodes(dump.output)
            }
            if (attempt == 0) sleepFor(600)
        }
        return emptyList()
    }

    private fun parseUiNodes(xml: String): List<UiNode> {
        val nodes = mutableListOf<UiNode>()
        for (match in Regex("<node[^>]*>").findAll(xml)) {
            val tag = match.value
            val bounds = attrValue(tag, "bounds")
            val found = Regex("\\[(\\d+),(\\d+)\\]\\[(\\d+),(\\d+)\\]").find(bounds) ?: continue
            nodes.add(
                UiNode(
                    text = attrValue(tag, "text"),
                    desc = attrValue(tag, "content-desc"),
                    cls = attrValue(tag, "class"),
                    x1 = found.groupValues[1].toInt(),
                    y1 = found.groupValues[2].toInt(),
                    x2 = found.groupValues[3].toInt(),
                    y2 = found.groupValues[4].toInt()
                )
            )
        }
        return nodes
    }

    private fun attrValue(tag: String, name: String): String =
        Regex("$name=\"([^\"]*)\"").find(tag)?.groupValues?.get(1) ?: ""

    private fun sleepFor(millis: Long) {
        try {
            Thread.sleep(millis)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
    }

    private data class UiNode(
        val text: String,
        val desc: String,
        val cls: String,
        val x1: Int,
        val y1: Int,
        val x2: Int,
        val y2: Int
    ) {
        val label: String get() = if (text.isNotBlank()) text else desc
        val centerX: Int get() = (x1 + x2) / 2
        val centerY: Int get() = (y1 + y2) / 2
    }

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
