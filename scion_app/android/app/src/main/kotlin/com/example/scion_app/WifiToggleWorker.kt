package com.example.scion_app

import android.content.Context
import androidx.work.Worker
import androidx.work.WorkerParameters

class WifiToggleWorker(
    context: Context,
    params: WorkerParameters
) : Worker(context, params) {
    override fun doWork(): Result =
        try {
            ScionRadioExecutor.setWifi(
                applicationContext,
                inputData.getBoolean(KEY_ENABLED, false)
            )
            Result.success()
        } catch (error: Exception) {
            ScionRadioExecutor.notify(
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
