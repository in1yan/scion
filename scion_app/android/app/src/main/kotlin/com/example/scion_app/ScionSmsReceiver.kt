package com.example.scion_app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony

/**
 * Hardware-free D2M fallback: an SMS containing [ScionTriggerState.SMS_KEYWORD]
 * is treated like a disaster alert. The manifest guards this receiver with the
 * system-only BROADCAST_SMS permission.
 */
class ScionSmsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        if (containsKeyword(intent)) ScionTriggerService.trigger(context, "sms")
    }

    private fun containsKeyword(intent: Intent): Boolean {
        val messages = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return false
        for (message in messages) {
            val body = message?.messageBody ?: continue
            if (body.contains(ScionTriggerState.SMS_KEYWORD, ignoreCase = true)) return true
        }
        return false
    }
}
