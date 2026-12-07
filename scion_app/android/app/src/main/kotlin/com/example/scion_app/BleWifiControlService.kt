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
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.ParcelUuid
import androidx.core.app.NotificationCompat
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors

class BleWifiControlService : Service() {
    private val commandExecutor = Executors.newSingleThreadExecutor()
    private var gattServer: BluetoothGattServer? = null
    private var advertiser: BluetoothAdapter? = null
    private var serviceAdded = false
    private var advertising = false
    private var beaconMode = false
    private var originalAdapterName: String? = null
    private var adapterNameChanged = false
    private var locationManager: LocationManager? = null
    private var locationListener: LocationListener? = null
    private var locationUpdatesActive = false
    private var lastBeaconName: String? = null
    private var lastLocationAppliedAtMs = 0L
    private var restartScheduled = false
    private val mainHandler = Handler(Looper.getMainLooper())
    private val restartRunnable = Runnable {
        restartScheduled = false
        if (serviceAdded) startAdvertising()
    }

    private val advertiseCallback = object : AdvertiseCallback() {
        override fun onStartSuccess(settingsInEffect: AdvertiseSettings?) {
            running = true
            advertising = true
            val title = if (beaconMode) {
                "SCION rescue location beacon active"
            } else {
                "SCION Bluetooth control active"
            }
            val message = if (beaconMode) {
                "Nearby BLE devices can see and read the rescue coordinates."
            } else {
                "A paired laptop can send Wi-Fi search on/off commands."
            }
            ScionRadioExecutor.notify(this@BleWifiControlService, title, message)
        }

        override fun onStartFailure(errorCode: Int) {
            running = false
            advertising = false
            if (errorCode == AdvertiseCallback.ADVERTISE_FAILED_ALREADY_STARTED) {
                restartAdvertising()
                return
            }
            ScionRadioExecutor.notify(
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
                ScionRadioExecutor.notify(
                    this@BleWifiControlService,
                    "SCION Bluetooth control unavailable",
                    "Could not register the BLE command service."
                )
                stopSelf()
                return
            }
            serviceAdded = true
            startAdvertising()
        }

        override fun onCharacteristicReadRequest(
            device: BluetoothDevice,
            requestId: Int,
            offset: Int,
            characteristic: BluetoothGattCharacteristic
        ) {
            if (characteristic.uuid != LOCATION_CHARACTERISTIC_UUID) {
                respond(device, requestId, true, BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED)
                return
            }
            val value = (locationText ?: "location unavailable").toByteArray(Charsets.UTF_8)
            gattServer?.sendResponse(
                device,
                requestId,
                BluetoothGatt.GATT_SUCCESS,
                offset,
                value
            )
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
                    ScionRadioExecutor.setWifi(applicationContext, enabled)
                    BluetoothGatt.GATT_SUCCESS
                } catch (error: Exception) {
                    ScionRadioExecutor.notify(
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
        service.addCharacteristic(
            BluetoothGattCharacteristic(
                LOCATION_CHARACTERISTIC_UUID,
                BluetoothGattCharacteristic.PROPERTY_READ,
                BluetoothGattCharacteristic.PERMISSION_READ
            )
        )
        if (!server.addService(service)) stopSelf()
    }

    private fun startLocationUpdates() {
        if (locationUpdatesActive) return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        val manager = getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return
        val listener = object : LocationListener {
            override fun onLocationChanged(location: Location) {
                applyBeaconLocation(location)
            }

            override fun onProviderEnabled(provider: String) {}
            override fun onProviderDisabled(provider: String) {}
            override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}
        }
        val providers = mutableListOf(
            LocationManager.NETWORK_PROVIDER,
            LocationManager.GPS_PROVIDER
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            providers.add(0, LocationManager.FUSED_PROVIDER)
        }
        var registered = false
        for (provider in providers) {
            try {
                manager.requestLocationUpdates(
                    provider,
                    LOCATION_UPDATE_INTERVAL_MS,
                    0f,
                    listener,
                    Looper.getMainLooper()
                )
                registered = true
            } catch (_: Exception) {
            }
        }
        if (registered) {
            locationManager = manager
            locationListener = listener
            locationUpdatesActive = true
        }
    }

    private fun stopLocationUpdates() {
        val listener = locationListener
        if (listener != null) {
            try {
                locationManager?.removeUpdates(listener)
            } catch (_: Exception) {
            }
        }
        locationManager = null
        locationListener = null
        locationUpdatesActive = false
    }

    private fun applyBeaconLocation(location: Location) {
        val now = System.currentTimeMillis()
        if (now - lastLocationAppliedAtMs < LOCATION_UPDATE_INTERVAL_MS) return
        lastLocationAppliedAtMs = now
        val text = String.format(
            Locale.US,
            "%.6f,%.6f",
            location.latitude,
            location.longitude
        )
        if (text == locationText) return
        locationText = text
        if (!beaconMode) return
        if (updateAdapterName(text)) {
            restartAdvertising()
        }
    }

    private fun startAdvertising() {
        if (advertising) return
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
            ScionRadioExecutor.notify(
                this,
                "SCION Bluetooth control unavailable",
                "This device does not support BLE advertising."
            )
            stopSelf()
            return
        }
        advertiser = adapter
        if (beaconMode) {
            locationText?.let { updateAdapterName(it) }
        }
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

    private fun restartAdvertising() {
        if (!serviceAdded || restartScheduled) return
        restartScheduled = true
        advertising = false
        try {
            advertiser?.bluetoothLeAdvertiser?.stopAdvertising(advertiseCallback)
        } catch (_: Exception) {
        }
        mainHandler.removeCallbacks(restartRunnable)
        mainHandler.postDelayed(restartRunnable, 600)
    }

    /**
     * Puts the coordinates in the BLE device name while the beacon runs, so any
     * nearby Bluetooth scan can show the rescue location without connecting.
     */
    private fun updateAdapterName(location: String): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED
        ) {
            return false
        }
        return try {
            val manager = getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
            val adapter = manager.adapter ?: return false
            if (originalAdapterName == null) originalAdapterName = adapter.name
            val name = "SCION ${shortLocation(location)}"
            if (lastBeaconName == name && adapter.name == name) {
                return false
            }
            if (adapter.name != name) {
                adapter.name = name
                adapterNameChanged = true
            }
            lastBeaconName = name
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun shortLocation(location: String): String {
        val parts = location.split(',')
        if (parts.size != 2) return location.take(18)
        val latitude = parts[0].toDoubleOrNull() ?: return location.take(18)
        val longitude = parts[1].toDoubleOrNull() ?: return location.take(18)
        var text = String.format(Locale.US, "%.3f,%.3f", latitude, longitude)
        if (text.length > 18) {
            text = String.format(Locale.US, "%.2f,%.2f", latitude, longitude)
        }
        return text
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
        advertising = false
        serviceAdded = false
        restartScheduled = false
        mainHandler.removeCallbacks(restartRunnable)
        stopLocationUpdates()
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            checkSelfPermission(Manifest.permission.BLUETOOTH_ADVERTISE) == PackageManager.PERMISSION_GRANTED
        ) {
            advertiser?.bluetoothLeAdvertiser?.stopAdvertising(advertiseCallback)
        }
        if (adapterNameChanged) {
            try {
                val manager = getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
                originalAdapterName?.let { manager.adapter?.name = it }
            } catch (_: Exception) {
            }
        }
        gattServer?.close()
        commandExecutor.shutdownNow()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_START_BEACON) {
            intent.getStringExtra(EXTRA_LOCATION)?.let { locationText = it }
            beaconMode = true
            startLocationUpdates()
            restartAdvertising()
        }
        return START_STICKY
    }

    companion object {
        val SERVICE_UUID: UUID = UUID.fromString("6a7c2000-2b47-4a2d-9d8b-59b33df40001")
        val COMMAND_CHARACTERISTIC_UUID: UUID =
            UUID.fromString("6a7c2001-2b47-4a2d-9d8b-59b33df40001")
        val LOCATION_CHARACTERISTIC_UUID: UUID =
            UUID.fromString("6a7c2002-2b47-4a2d-9d8b-59b33df40001")
        const val ACTION_START_BEACON = "com.example.scion_app.ble.START_BEACON"
        const val EXTRA_LOCATION = "location"
        private const val LOCATION_UPDATE_INTERVAL_MS = 5000L
        private const val SERVICE_CHANNEL_ID = "scion_bluetooth_control"
        private const val SERVICE_NOTIFICATION_ID = 4201

        @Volatile
        var locationText: String? = null

        @Volatile
        var running = false
            private set
    }
}
