package com.example.scion_app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * D2M trigger entry point.
 *
 * A vendor D2M/Cell-Broadcast bridge (or a test app) fires the custom
 * [ScionTriggerState.D2M_ACTION] broadcast with this package set. The listener
 * service is then asked to turn on the hotspot and Bluetooth.
 */
class ScionTriggerReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == ScionTriggerState.D2M_ACTION) {
            ScionTriggerService.trigger(context, "d2m")
        }
    }
}
