package com.example.scion_app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.net.SocketException
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Foreground listener for rescue triggers.
 *
 * Two paths feed it:
 *  - a UDP datagram from the ESP32 (payload "SCION-RESCUE", or
 *    "SCION-TRIGGER:SCION-RESCUE" / "SCION:SCION-RESCUE")
 *  - a D2M alert delivered as the custom broadcast or an SMS keyword, which is
 *    picked up by [ScionTriggerReceiver] and forwarded here as ACTION_TRIGGER.
 *
 * A valid trigger starts the local-only AP and Bluetooth via [ScionRadioExecutor].
 */
class ScionTriggerService : Service() {
    private var socket: DatagramSocket? = null
    private var listenerThread: Thread? = null
    private val triggerInProgress = AtomicBoolean(false)

    override fun onCreate() {
        super.onCreate()
        ScionTriggerState.running = true
        createNotificationChannel()
        startForegroundNotification()
        startUdpListener()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_TRIGGER -> handleTrigger(intent.getStringExtra(EXTRA_SOURCE) ?: "broadcast")
        }
        return START_STICKY
    }

    override fun onDestroy() {
        ScionTriggerState.running = false
        ScionTriggerState.listening = false
        try {
            socket?.close()
        } catch (_: Exception) {
        }
        socket = null
        listenerThread = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun startUdpListener() {
        if (socket != null) return
        try {
            val udp = DatagramSocket(null)
            udp.reuseAddress = true
            udp.bind(InetSocketAddress(ScionTriggerState.TRIGGER_PORT))
            socket = udp
            ScionTriggerState.listening = true
        } catch (error: Exception) {
            ScionTriggerState.listening = false
            updateNotification("Trigger listener unavailable: ${error.message}")
            return
        }

        listenerThread = Thread {
            val udp = socket ?: return@Thread
            val buffer = ByteArray(512)
            while (ScionTriggerState.listening && !udp.isClosed) {
                try {
                    val packet = DatagramPacket(buffer, buffer.size)
                    udp.receive(packet)
                    val payload = String(
                        packet.data,
                        packet.offset,
                        packet.length,
                        Charsets.UTF_8
                    ).trim()
                    if (isValidTrigger(payload)) {
                        sendAck(udp, packet)
                        handleTrigger("wifi")
                    }
                } catch (_: SocketException) {
                    break
                } catch (_: Exception) {
                    // Ignore malformed packets and keep listening.
                }
            }
        }.apply {
            isDaemon = true
            name = "scion-udp-trigger"
            start()
        }
        updateNotification("Listening on UDP ${ScionTriggerState.TRIGGER_PORT}")
    }

    private fun isValidTrigger(payload: String): Boolean =
        payload == ScionTriggerState.TRIGGER_TOKEN ||
            payload == "SCION-TRIGGER:${ScionTriggerState.TRIGGER_TOKEN}" ||
            payload == "SCION:${ScionTriggerState.TRIGGER_TOKEN}"

    private fun sendAck(udp: DatagramSocket, packet: DatagramPacket) {
        try {
            val ack = "SCION-ACK".toByteArray(Charsets.UTF_8)
            udp.send(DatagramPacket(ack, ack.size, packet.address, packet.port))
        } catch (_: Exception) {
        }
    }

    private fun handleTrigger(source: String) {
        if (!triggerInProgress.compareAndSet(false, true)) return
        updateNotification("Trigger received from $source; starting local-only AP + Bluetooth")
        Thread {
            try {
                ScionRadioExecutor.enableRescueRadios(applicationContext, source)
            } finally {
                triggerInProgress.set(false)
                updateNotification("Listening on UDP ${ScionTriggerState.TRIGGER_PORT}")
            }
        }.apply {
            isDaemon = true
            name = "scion-radio-trigger"
            start()
        }
    }

    private fun startForegroundNotification() {
        val notification = buildNotification("Listening on UDP ${ScionTriggerState.TRIGGER_PORT}")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun updateNotification(text: String) {
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        manager.notify(NOTIFICATION_ID, buildNotification(text))
    }

    private fun buildNotification(text: String): Notification =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_wifi)
            .setContentTitle("SCION rescue trigger")
            .setContentText(text)
            .setOngoing(true)
            .build()

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel(
                    CHANNEL_ID,
                    "SCION rescue trigger",
                    NotificationManager.IMPORTANCE_LOW
                )
            )
        }
    }

    companion object {
        const val ACTION_START = "com.example.scion_app.trigger.START"
        const val ACTION_STOP = "com.example.scion_app.trigger.STOP"
        const val ACTION_TRIGGER = "com.example.scion_app.trigger.TRIGGER"
        const val EXTRA_SOURCE = "source"
        private const val CHANNEL_ID = "scion_trigger"
        private const val NOTIFICATION_ID = 4202

        fun start(context: Context) {
            ScionTriggerState.running = true
            val intent = Intent(context, ScionTriggerService::class.java)
                .setAction(ACTION_START)
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (error: Exception) {
                ScionTriggerState.running = false
                throw error
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, ScionTriggerService::class.java))
        }

        fun trigger(context: Context, source: String) {
            val intent = Intent(context, ScionTriggerService::class.java)
                .setAction(ACTION_TRIGGER)
                .putExtra(EXTRA_SOURCE, source)
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (_: Exception) {
                Thread {
                    ScionRadioExecutor.enableRescueRadios(context.applicationContext, source)
                }.apply {
                    isDaemon = true
                    start()
                }
            }
        }
    }
}
