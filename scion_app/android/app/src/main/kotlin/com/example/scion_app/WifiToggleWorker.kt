package com.example.scion_app

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.work.Worker
import androidx.work.WorkerParameters
import dev.basharat.flutter_native_overlay.NativeOverlayManager
import rikka.shizuku.Shizuku
import java.io.InputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class WifiToggleWorker(
    context: Context,
    params: WorkerParameters
) : Worker(context, params) {
    override fun doWork(): Result =
        try {
            WifiToggleExecutor.execute(
                applicationContext,
                inputData.getBoolean(KEY_ENABLED, false)
            )
            Result.success()
        } catch (error: Exception) {
            WifiToggleExecutor.notify(
                applicationContext,
                "SCION Wi-Fi action failed",
                error.message ?: "Shizuku command failed."
            )
            Result.failure()
        }

    companion object {
        const val KEY_ENABLED = "wifi_enabled"
        const val UNIQUE_WORK_NAME = "wifi_toggle_timer"
    }
}

internal object WifiToggleExecutor {
    fun execute(context: Context, enabled: Boolean) {
        check(Shizuku.pingBinder()) { "Shizuku is not running." }
        check(Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
            "Shizuku permission is not granted."
        }

        val action = if (enabled) "enabled" else "disabled"
        val process = Shizuku.newProcess(
            arrayOf("sh", "-c", "cmd -w wifi set-wifi-enabled $action"),
            null,
            "/"
        )
        val stdout = drain(process.inputStream)
        val stderr = drain(process.errorStream)
        val exitCode = try {
            process.waitFor()
        } finally {
            stdout.join()
            stderr.join()
            process.destroy()
        }
        check(exitCode == 0) { "Wi-Fi command exited with code $exitCode." }

        val message = if (enabled) {
            "Wi-Fi enabled for the rescue-search demo."
        } else {
            "Wi-Fi paused; rescue search is unavailable."
        }
        showGlobalOverlay(context, message)
        notify(context, "SCION rescue search updated", message)
    }

    fun notify(context: Context, title: String, message: String) {
        if (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return
        }

        val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, CHANNEL_NAME, NotificationManager.IMPORTANCE_DEFAULT)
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

    private fun showGlobalOverlay(context: Context, message: String) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(context)) {
            return
        }

        val shown = CountDownLatch(1)
        Handler(Looper.getMainLooper()).post {
            try {
                NativeOverlayManager(context).showOverlay(
                    "SCION rescue search updated",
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

    private fun drain(stream: InputStream): Thread =
        Thread {
            stream.bufferedReader().use { reader ->
                while (reader.readLine() != null) {
                    // Drain both streams so the shell cannot block on a full pipe.
                }
            }
        }.apply { start() }

    private const val CHANNEL_ID = "wifi_toggle"
    private const val CHANNEL_NAME = "Wi-Fi changes"
}
