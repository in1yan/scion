package com.example.scion_app

/**
 * Shared, process-wide trigger state. The native service updates it and the
 * Flutter layer reads it through the "scion_app/trigger" status channel.
 */
internal object ScionTriggerState {
    const val TRIGGER_PORT = 47474
    const val TRIGGER_TOKEN = "SCION-RESCUE"

    /** Custom broadcast fired by a D2M bridge/app when a disaster alert arrives. */
    const val D2M_ACTION = "com.example.scion_app.D2M_ALERT"

    /** Keyword that, when found in an incoming SMS, is treated as a D2M alert. */
    const val SMS_KEYWORD = "SCION-RESCUE"

    @Volatile var running = false
    @Volatile var listening = false
    @Volatile var lastSource: String? = null
    @Volatile var lastSuccess = false
    @Volatile var lastDetail: String? = null
    @Volatile var lastTriggerMs = 0L

    @Synchronized
    fun record(source: String, success: Boolean, detail: String) {
        lastSource = source
        lastSuccess = success
        lastDetail = detail
        lastTriggerMs = System.currentTimeMillis()
    }
}
