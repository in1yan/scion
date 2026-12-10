package com.example.scion_app

import android.Manifest
import android.bluetooth.BluetoothManager
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.core.content.ContextCompat
import androidx.work.workDataOf
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.TimeUnit

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val messenger = flutterEngine.dartExecutor.binaryMessenger

        MethodChannel(messenger, "scion_app/wifi_timer").setMethodCallHandler { call, result ->
            when (call.method) {
                "schedule" -> {
                    val enabled = call.argument<Boolean>("enabled")
                    val delaySeconds = call.argument<Int>("delaySeconds")
                    if (enabled == null || delaySeconds == null || delaySeconds !in 1..86400) {
                        result.error("INVALID_TIMER", "Invalid Wi-Fi timer settings", null)
                        return@setMethodCallHandler
                    }

                    val request = OneTimeWorkRequestBuilder<WifiToggleWorker>()
                        .setInputData(workDataOf(WifiToggleWorker.KEY_ENABLED to enabled))
                        .setInitialDelay(delaySeconds.toLong(), TimeUnit.SECONDS)
                        .build()
                    WorkManager.getInstance(applicationContext).enqueueUniqueWork(
                        WifiToggleWorker.UNIQUE_WORK_NAME,
                        ExistingWorkPolicy.REPLACE,
                        request
                    )
                    result.success(null)
                }
                "cancel" -> {
                    WorkManager.getInstance(applicationContext)
                        .cancelUniqueWork(WifiToggleWorker.UNIQUE_WORK_NAME)
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        }

        MethodChannel(messenger, "scion_app/bluetooth_control").setMethodCallHandler { call, result ->
            when (call.method) {
                "start" -> {
                    if (
                        Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                        (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED ||
                            checkSelfPermission(Manifest.permission.BLUETOOTH_ADVERTISE) != PackageManager.PERMISSION_GRANTED)
                    ) {
                        result.error("BLUETOOTH_PERMISSION", "Bluetooth permissions are required.", null)
                        return@setMethodCallHandler
                    }

                    val bluetoothManager = getSystemService(BLUETOOTH_SERVICE) as BluetoothManager
                    if (bluetoothManager.adapter?.isEnabled != true) {
                        result.error("BLUETOOTH_DISABLED", "Turn on Bluetooth before starting laptop control.", null)
                        return@setMethodCallHandler
                    }

                    ContextCompat.startForegroundService(
                        this,
                        Intent(this, BleWifiControlService::class.java)
                    )
                    result.success(null)
                }
                "stop" -> {
                    stopService(Intent(this, BleWifiControlService::class.java))
                    result.success(null)
                }
                "status" -> result.success(BleWifiControlService.running)
                else -> result.notImplemented()
            }
        }

        MethodChannel(messenger, "scion_app/trigger").setMethodCallHandler { call, result ->
            when (call.method) {
                "start" -> {
                    try {
                        ScionTriggerService.start(this)
                        result.success(null)
                    } catch (error: Exception) {
                        result.error(
                            "TRIGGER_START",
                            error.message ?: "Could not start the trigger listener.",
                            null
                        )
                    }
                }
                "stop" -> {
                    ScionTriggerService.stop(this)
                    result.success(null)
                }
                "status" -> result.success(triggerStatus())
                "simulate" -> {
                    val source = call.argument<String>("source") ?: "manual"
                    Thread {
                        val ok = ScionRadioExecutor.enableRescueRadios(applicationContext, source)
                        Handler(Looper.getMainLooper()).post { result.success(ok) }
                    }.apply {
                        isDaemon = true
                        start()
                    }
                }
                "stopSimulation" -> {
                    Thread {
                        val ok = ScionRadioExecutor.stopRescueRadios(applicationContext)
                        Handler(Looper.getMainLooper()).post { result.success(ok) }
                    }.apply {
                        isDaemon = true
                        start()
                    }
                }
                else -> result.notImplemented()
            }
        }

        MethodChannel(messenger, "scion_app/local_only_hotspot")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "start" -> LocalOnlyHotspotController.start(applicationContext, result)
                    "stop" -> LocalOnlyHotspotController.stop(result)
                    "status" -> LocalOnlyHotspotController.status(result)
                    "sdkInt" -> result.success(Build.VERSION.SDK_INT)
                    else -> result.notImplemented()
                }
            }
    }

    private fun triggerStatus(): Map<String, Any?> = mapOf(
        "running" to ScionTriggerState.running,
        "listening" to ScionTriggerState.listening,
        "port" to ScionTriggerState.TRIGGER_PORT,
        "token" to ScionTriggerState.TRIGGER_TOKEN,
        "shizukuReady" to ScionRadioExecutor.hasShizuku(),
        "lastSource" to ScionTriggerState.lastSource,
        "lastSuccess" to ScionTriggerState.lastSuccess,
        "lastDetail" to ScionTriggerState.lastDetail,
        "lastTriggerMs" to ScionTriggerState.lastTriggerMs
    )
}
