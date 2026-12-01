package com.example.scion_app

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattServer
import android.bluetooth.BluetoothGattServerCallback
import android.bluetooth.BluetoothGattService
import android.bluetooth.BluetoothManager
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.ParcelUuid
import androidx.core.app.NotificationCompat
import java.util.UUID
import java.util.concurrent.Executors

class BleWifiControlService : Service() {
    private val commandExecutor = Executors.newSingleThreadExecutor()
    private var gattServer: BluetoothGattServer? = null
    private var advertiser: BluetoothAdapter? = null

    private val advertiseCallback = object : AdvertiseCallback() {
        override fun onStartSuccess(settingsInEffect: AdvertiseSettings?) {
            running = true
            WifiToggleExecutor.notify(
                this@BleWifiControlService,
                "SCION Bluetooth control active",
                "A paired laptop can send Wi-Fi search on/off commands."
            )
        }

        override fun onStartFailure(errorCode: Int) {
            running = false
            WifiToggleExecutor.notify(
                this@BleWifiControlService,
                "SCION Bluetooth control unavailable",
                "BLE advertising failed (code $errorCode)."
            )
            stopSelf()
        }
    }

    private val gattCallback = object : BluetoothGattServerCallback() {
        override fun onServiceAdded(status: Int, service: BluetoothGattService) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                WifiToggleExecutor.notify(
                    this@BleWifiControlService,
                    "SCION Bluetooth control unavailable",
                    "Could not register the BLE command service."
                )
                stopSelf()
                return
            }
            startAdvertising()
        }

        override fun onCharacteristicWriteRequest(
            device: BluetoothDevice,
            requestId: Int,
            characteristic: BluetoothGattCharacteristic,
            preparedWrite: Boolean,
            responseNeeded: Boolean,
            offset: Int,
            value: ByteArray
        ) {
            if (characteristic.uuid != COMMAND_CHARACTERISTIC_UUID || preparedWrite || offset != 0) {
                respond(device, requestId, responseNeeded, BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED)
                return
            }
            if (device.bondState != BluetoothDevice.BOND_BONDED) {
                respond(device, requestId, responseNeeded, BluetoothGatt.GATT_INSUFFICIENT_AUTHENTICATION)
                return
            }

            val enabled = when (value.toString(Charsets.UTF_8).trim()) {
                "wifi_on" -> true
                "wifi_off" -> false
                else -> {
                    respond(device, requestId, responseNeeded, BluetoothGatt.GATT_FAILURE)
                    return
                }
            }

            commandExecutor.execute {
                val status = try {
                    WifiToggleExecutor.execute(applicationContext, enabled)
                    BluetoothGatt.GATT_SUCCESS
                } catch (error: Exception) {
                    WifiToggleExecutor.notify(
                        applicationContext,
                        "SCION Wi-Fi action failed",
                        error.message ?: "Shizuku command failed."
                    )
                    BluetoothGatt.GATT_FAILURE
                }
                respond(device, requestId, responseNeeded, status)
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        val notification = NotificationCompat.Builder(this, SERVICE_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_wifi)
            .setContentTitle("SCION Bluetooth control")
            .setContentText("Waiting for a paired laptop command")
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                SERVICE_NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
            )
        } else {
            startForeground(SERVICE_NOTIFICATION_ID, notification)
        }
        openGattServer()
    }

    private fun openGattServer() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED
        ) {
            stopSelf()
            return
        }

        val manager = getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
        val server = manager.openGattServer(this, gattCallback)
        if (server == null) {
            stopSelf()
            return
        }
        gattServer = server
        val service = BluetoothGattService(SERVICE_UUID, BluetoothGattService.SERVICE_TYPE_PRIMARY)
        service.addCharacteristic(
            BluetoothGattCharacteristic(
                COMMAND_CHARACTERISTIC_UUID,
                BluetoothGattCharacteristic.PROPERTY_WRITE,
                BluetoothGattCharacteristic.PERMISSION_WRITE_ENCRYPTED
            )
        )
        if (!server.addService(service)) stopSelf()
    }

    private fun startAdvertising() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            checkSelfPermission(Manifest.permission.BLUETOOTH_ADVERTISE) != PackageManager.PERMISSION_GRANTED
        ) {
            stopSelf()
            return
        }

        val bluetoothManager = getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
        val adapter = bluetoothManager.adapter
        if (!adapter.isEnabled) {
            stopSelf()
            return
        }
        val leAdvertiser = adapter.bluetoothLeAdvertiser
        if (leAdvertiser == null) {
            WifiToggleExecutor.notify(
                this,
                "SCION Bluetooth control unavailable",
                "This device does not support BLE advertising."
            )
            stopSelf()
            return
        }
        advertiser = adapter
        leAdvertiser.startAdvertising(
            AdvertiseSettings.Builder()
                .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_LATENCY)
                .setConnectable(true)
                .setTimeout(0)
                .build(),
            AdvertiseData.Builder()
                .addServiceUuid(ParcelUuid(SERVICE_UUID))
                .build(),
            AdvertiseData.Builder()
                .setIncludeDeviceName(true)
                .build(),
            advertiseCallback
        )
    }

    private fun respond(
        device: BluetoothDevice,
        requestId: Int,
        responseNeeded: Boolean,
        status: Int
    ) {
        if (responseNeeded) {
            gattServer?.sendResponse(device, requestId, status, 0, null)
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel(
                    SERVICE_CHANNEL_ID,
                    "SCION Bluetooth control",
                    NotificationManager.IMPORTANCE_LOW
                )
            )
        }
    }

    override fun onDestroy() {
        running = false
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            checkSelfPermission(Manifest.permission.BLUETOOTH_ADVERTISE) == PackageManager.PERMISSION_GRANTED
        ) {
            advertiser?.bluetoothLeAdvertiser?.stopAdvertising(advertiseCallback)
        }
        gattServer?.close()
        commandExecutor.shutdownNow()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    companion object {
        val SERVICE_UUID: UUID = UUID.fromString("6a7c2000-2b47-4a2d-9d8b-59b33df40001")
        val COMMAND_CHARACTERISTIC_UUID: UUID =
            UUID.fromString("6a7c2001-2b47-4a2d-9d8b-59b33df40001")
        private const val SERVICE_CHANNEL_ID = "scion_bluetooth_control"
        private const val SERVICE_NOTIFICATION_ID = 4201

        @Volatile
        var running = false
            private set
    }
}
