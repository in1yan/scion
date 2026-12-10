import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_native_overlay/flutter_native_overlay.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:shizuku_api/shizuku_api.dart';

final _notifications = FlutterLocalNotificationsPlugin();
final _overlay = FlutterNativeOverlay();
const _wifiTimerChannel = MethodChannel('scion_app/wifi_timer');
const _bluetoothChannel = MethodChannel('scion_app/bluetooth_control');
const _triggerChannel = MethodChannel('scion_app/trigger');
const _localOnlyHotspotChannel = MethodChannel('scion_app/local_only_hotspot');

enum _WifiAction {
  enable(
    'Enable Wi-Fi search',
    'cmd -w wifi set-wifi-enabled enabled',
    'A disaster alert is detected . Wi-Fi enabled for the rescue/search in case of emergency.',
  ),
  disable(
    'Pause Wi-Fi search',
    'cmd -w wifi set-wifi-enabled disabled',
    'Wi-Fi paused; rescue search is unavailable.',
  );

  const _WifiAction(this.label, this.command, this.status);

  final String label;
  final String command;
  final String status;
}

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await _notifications.initialize(
    const InitializationSettings(
      android: AndroidInitializationSettings('ic_stat_wifi'),
    ),
  );
  runApp(const MyApp());
}

class MyApp extends StatelessWidget {
  const MyApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'SCION Rescue Demo',
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: Colors.indigo),
      ),
      home: const ShizukuPage(),
    );
  }
}

class ShizukuPage extends StatefulWidget {
  const ShizukuPage({super.key});

  @override
  State<ShizukuPage> createState() => _ShizukuPageState();
}

class _ShizukuPageState extends State<ShizukuPage> {
  final _shizuku = ShizukuApi();
  bool _serviceRunning = false;
  bool _permissionGranted = false;
  bool _bluetoothControlEnabled = false;
  bool _busy = false;
  String _message = 'Check Shizuku before changing Wi-Fi.';
  String? _commandOutput;
  final _minutesController = TextEditingController(text: '5');
  final _secondsController = TextEditingController(text: '0');
  _WifiAction _wifiAction = _WifiAction.disable;
  _WifiAction? _scheduledAction;
  DateTime? _deadline;
  Duration _remaining = Duration.zero;
  Timer? _timer;

  bool _triggerRunning = false;
  Map<Object?, Object?>? _triggerStatus;
  Timer? _triggerPoll;
  Map<Object?, Object?>? _localOnlyHotspot;

  @override
  void initState() {
    super.initState();
    _pollTriggerStatus();
  }

  Future<void> _perform(Future<void> Function() action) async {
    setState(() => _busy = true);
    try {
      await action();
    } on PlatformException catch (error) {
      if (mounted) {
        setState(() {
          _message =
              'SCION Wi-Fi action failed: ${error.message ?? error.code}';
        });
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _checkService() => _perform(() async {
    final running = await _shizuku.pingBinder() ?? false;
    final permitted = running
        ? await _shizuku.checkPermission() ?? false
        : false;
    if (!mounted) return;
    setState(() {
      _serviceRunning = running;
      _permissionGranted = permitted;
      _message = running
          ? (permitted
                ? 'Shizuku is ready. SCION Wi-Fi controls are available.'
                : 'Shizuku is running. Grant permission for SCION Wi-Fi controls.')
          : 'Shizuku is not running. Start it to enable SCION Wi-Fi controls.';
    });
  });

  Future<void> _requestPermission() => _perform(() async {
    final granted = await _shizuku.requestPermission() ?? false;
    if (!mounted) return;
    setState(() {
      _permissionGranted = granted;
      _message = granted
          ? 'Shizuku permission granted. SCION Wi-Fi controls are ready.'
          : 'Permission was not granted. Check the Shizuku app.';
    });
  });

  Future<void> _openShizuku() => _perform(() async {
    final opened = await _shizuku.openShizukuApp() ?? false;
    if (!mounted) return;
    setState(() {
      _message = opened
          ? 'Opened the Shizuku app. Start its service, then check again.'
          : 'Shizuku is not installed.';
    });
  });

  Future<void> _toggleBluetoothControl() => _perform(() async {
    if (_bluetoothControlEnabled) {
      await _bluetoothChannel.invokeMethod<void>('stop');
      if (!mounted) return;
      setState(() {
        _bluetoothControlEnabled = false;
        _message = 'Laptop Bluetooth control stopped.';
      });
      return;
    }

    if (!_serviceRunning || !_permissionGranted) {
      if (mounted) {
        setState(
          () => _message = 'Start Shizuku and grant SCION permission before enabling laptop control.',
        );
      }
      return;
    }

    final permissions = await [
      Permission.bluetoothConnect,
      Permission.bluetoothAdvertise,
    ].request();
    if (permissions.values.any((status) => !status.isGranted)) {
      if (mounted) {
        setState(
          () => _message = 'Bluetooth connect and advertise permissions are required for laptop control.',
        );
      }
      return;
    }

    await _bluetoothChannel.invokeMethod<void>('start');
    if (!mounted) return;
    setState(() {
      _bluetoothControlEnabled = true;
      _message = 'BLE control is advertising. Pair your laptop, then run the Python CLI.';
    });
  });

  Future<bool> _ensureNotificationPermission() async {
    final androidNotifications = _notifications
        .resolvePlatformSpecificImplementation<
          AndroidFlutterLocalNotificationsPlugin
        >();
    var enabled =
        await androidNotifications?.areNotificationsEnabled() ?? false;
    if (!enabled) {
      await androidNotifications?.requestNotificationsPermission();
      enabled = await androidNotifications?.areNotificationsEnabled() ?? false;
    }
    if (!enabled && mounted) {
      setState(
        () => _message =
            'Allow notifications for this app in Android settings to continue.',
      );
    }
    return enabled;
  }

  Future<bool> _ensureOverlayPermission() async {
    if (await _overlay.checkOverlayPermission()) return true;
    await _overlay.requestOverlayPermission();
    if (mounted) {
      setState(
        () => _message = 'Allow SCION to display over other apps, then retry the Wi-Fi action.',
      );
    }
    return false;
  }

  Future<bool> _showWifiOverlay(_WifiAction action) => _overlay.showOverlay(
    title: 'SCION ALERT SYSTEM',
    content: action.status,
    isDraggable: false,
    duration: const Duration(seconds: 4),
    style: const NativeOverlayStyle(
      container: NativeContainerStyle(
        backgroundColor: Color(0xFF17324D),
        borderRadius: 16,
        position: OverlayPosition.top,
      ),
      content: NativeContentStyle(
        titleColor: Colors.white,
        textColor: Color(0xFFE0E7EF),
      ),
    ),
  );

  Future<void> _runWifiAction(_WifiAction action) => _perform(() async {
    if (!await _ensureOverlayPermission()) return;
    final notificationsEnabled = await _ensureNotificationPermission();
    final output = await _shizuku.runCommand(action.command);
    String? overlayError;
    try {
      if (!await _showWifiOverlay(action)) {
        overlayError = 'Global overlay could not be displayed.';
      }
    } on PlatformException catch (error) {
      overlayError = 'Overlay failed: ${error.message ?? error.code}';
    }
    if (notificationsEnabled) {
      await _notifications.show(
        DateTime.now().millisecondsSinceEpoch.remainder(1 << 31),
        'SCION rescue search updated',
        action.status,
        const NotificationDetails(
          android: AndroidNotificationDetails(
            'wifi_toggle',
            'Wi-Fi changes',
            channelDescription: 'Notifications after Wi-Fi is changed.',
          ),
        ),
      );
    }
    if (!mounted) return;
    setState(() {
      _commandOutput = output ?? 'Command returned no output.';
      _message =
          overlayError ??
          (notificationsEnabled
              ? '${action.label} completed; overlay and notification displayed.'
              : '${action.label} completed; overlay displayed, notifications are disabled.');
    });
  });

  Future<void> _scheduleWifiChange() async {
    final minutes = int.tryParse(_minutesController.text.trim());
    final seconds = int.tryParse(_secondsController.text.trim());
    if (minutes == null ||
        seconds == null ||
        minutes < 0 ||
        minutes > 1440 ||
        seconds < 0 ||
        seconds > 59 ||
        (minutes == 0 && seconds == 0) ||
        minutes * 60 + seconds > 24 * 60 * 60) {
      setState(() => _message = 'Enter a delay from 1 second to 24 hours.');
      return;
    }
    final delay = Duration(minutes: minutes, seconds: seconds);

    await _perform(() async {
      if (!await _ensureOverlayPermission()) return;
      final notificationsEnabled = await _ensureNotificationPermission();
      if (!mounted) return;
      await _wifiTimerChannel.invokeMethod<void>('schedule', {
        'enabled': _wifiAction == _WifiAction.enable,
        'delaySeconds': delay.inSeconds,
      });
      _scheduledAction = _wifiAction;
      _deadline = DateTime.now().add(delay);
      setState(() {
        _remaining = delay;
        _message = notificationsEnabled
            ? '${_wifiAction.label} scheduled in ${_formatDuration(delay)}.'
            : '${_wifiAction.label} scheduled; notifications are disabled.';
      });
      _timer = Timer.periodic(const Duration(seconds: 1), _updateTimer);
    });
  }

  void _updateTimer(Timer timer) {
    final remaining = _deadline!.difference(DateTime.now());
    if (remaining <= Duration.zero) {
      timer.cancel();
      final action = _scheduledAction!;
      setState(() {
        _timer = null;
        _deadline = null;
        _scheduledAction = null;
        _remaining = Duration.zero;
        _message = 'Timer finished. Android is applying ${action.label}.';
      });
      return;
    }
    setState(() => _remaining = remaining);
  }

  Future<void> _cancelTimer() => _perform(() async {
    await _wifiTimerChannel.invokeMethod<void>('cancel');
    _timer?.cancel();
    if (!mounted) return;
    setState(() {
      _timer = null;
      _deadline = null;
      _scheduledAction = null;
      _remaining = Duration.zero;
      _message = 'SCION Wi-Fi timer cancelled.';
    });
  });

  String _formatDuration(Duration duration) {
    final hours = duration.inHours.toString().padLeft(2, '0');
    final minutes = (duration.inMinutes % 60).toString().padLeft(2, '0');
    final seconds = (duration.inSeconds % 60).toString().padLeft(2, '0');
    return '$hours:$minutes:$seconds';
  }

  bool _statusBool(String key) => (_triggerStatus?[key] as bool?) ?? false;
  int _statusInt(String key, int fallback) =>
      (_triggerStatus?[key] as num?)?.toInt() ?? fallback;
  String _statusString(String key, String fallback) =>
      (_triggerStatus?[key] as String?) ?? fallback;

  String _formatTimestamp(int milliseconds) {
    final time = DateTime.fromMillisecondsSinceEpoch(milliseconds);
    String two(int value) => value.toString().padLeft(2, '0');
    return '${time.year}-${two(time.month)}-${two(time.day)} '
        '${two(time.hour)}:${two(time.minute)}:${two(time.second)}';
  }

  Future<void> _pollTriggerStatus() async {
    try {
      final status = await _triggerChannel.invokeMethod<Map<Object?, Object?>>(
        'status',
      );
      if (!mounted) return;
      setState(() {
        _triggerStatus = status;
        _triggerRunning = (status?['running'] as bool?) ?? false;
      });
      _syncTriggerPoll();
    } on MissingPluginException {
      // No native side (for example in widget tests); stay stopped.
    } catch (_) {
      // Transient channel errors should not break the UI.
    }
  }

  void _syncTriggerPoll() {
    if (_triggerRunning) {
      _triggerPoll ??= Timer.periodic(
        const Duration(seconds: 3),
        (_) => _pollTriggerStatus(),
      );
    } else {
      _triggerPoll?.cancel();
      _triggerPoll = null;
    }
  }

  Future<void> _startTrigger() => _perform(() async {
    if (!await _requestLocalOnlyHotspotPermission()) return;
    await _ensureNotificationPermission();
    await _ensureOverlayPermission();
    try {
      await Permission.sms.request();
    } catch (_) {
      // SMS is only a fallback trigger; continue without it.
    }
    await _triggerChannel.invokeMethod<void>('start');
    await Future<void>.delayed(const Duration(milliseconds: 300));
    await _pollTriggerStatus();
    if (mounted) {
      setState(
        () => _message = 'Rescue trigger listener started. Waiting for D2M or ESP32 Wi-Fi signals.',
      );
    }
  });

  Future<void> _stopTrigger() => _perform(() async {
    await _triggerChannel.invokeMethod<void>('stop');
    await Future<void>.delayed(const Duration(milliseconds: 200));
    await _pollTriggerStatus();
    if (mounted) {
      setState(() => _message = 'Rescue trigger listener stopped.');
    }
  });

  Future<void> _triggerNow(String source) => _perform(() async {
    if (!await _requestLocalOnlyHotspotPermission()) return;
    final ok = await _triggerChannel.invokeMethod<bool>('simulate', {
      'source': source,
    });
    await _pollTriggerStatus();
    await _refreshLocalOnlyHotspot();
    if (mounted) {
      setState(
        () => _message = ok == true
            ? 'Trigger ($source) applied: local-only AP + Bluetooth enabled; Wi-Fi unchanged.'
            : 'Trigger ($source) ran, but some radios could not be enabled. Check Shizuku.',
      );
    }
  });

  Future<void> _stopSimulation() => _perform(() async {
    final ok = await _triggerChannel.invokeMethod<bool>('stopSimulation');
    await _pollTriggerStatus();
    await _refreshLocalOnlyHotspot();
    if (mounted) {
      setState(
        () => _message = ok == true
            ? 'Simulation stopped: local-only AP and Bluetooth off; Wi-Fi unchanged.'
            : 'Could not stop all rescue radios. Check Shizuku and the trigger status.',
      );
    }
  });

  Future<void> _refreshLocalOnlyHotspot() async {
    final status = await _localOnlyHotspotChannel
        .invokeMapMethod<Object?, Object?>('status');
    if (!mounted) return;
    setState(() {
      _localOnlyHotspot = status?['active'] == true ? status : null;
    });
  }

  Future<bool> _requestLocalOnlyHotspotPermission() async {
    final sdkInt =
        await _localOnlyHotspotChannel.invokeMethod<int>('sdkInt') ?? 0;
    final permission = sdkInt >= 33
        ? await Permission.nearbyWifiDevices.request()
        : await Permission.locationWhenInUse.request();
    if (permission.isGranted) return true;
    if (mounted) {
      setState(
        () => _message =
            'Grant nearby Wi-Fi permission to start the local-only AP.',
      );
    }
    return false;
  }

  Future<void> _startLocalOnlyHotspot() => _perform(() async {
    if (!await _requestLocalOnlyHotspotPermission()) return;

    final credentials = await _localOnlyHotspotChannel
        .invokeMapMethod<Object?, Object?>('start');
    if (!mounted) return;
    setState(() {
      _localOnlyHotspot = credentials;
      _message = 'Temporary local-only AP started. It has no internet access.';
    });
  });

  Future<void> _stopLocalOnlyHotspot() => _perform(() async {
    await _localOnlyHotspotChannel.invokeMethod<void>('stop');
    if (!mounted) return;
    setState(() {
      _localOnlyHotspot = null;
      _message = 'Temporary local-only AP stopped.';
    });
  });

  List<Widget> _triggerSection(BuildContext context) {
    final port = _statusInt('port', 47474);
    final token = _statusString('token', 'SCION-RESCUE');
    final listening = _statusBool('listening');
    final shizukuReady = _statusBool('shizukuReady');
    final lastMs = _statusInt('lastTriggerMs', 0);
    final lastSource = _statusString('lastSource', '');
    final lastSuccess = _statusBool('lastSuccess');
    final lastDetail = _statusString('lastDetail', '');

    return [
      Text(
        'Automatic rescue trigger (D2M / ESP32 Wi-Fi)',
        style: Theme.of(context).textTheme.titleMedium,
      ),
      const Text(
        'When a D2M alert or an ESP32 Wi-Fi trigger arrives, the phone turns on '
        'its local-only AP and Bluetooth so rescuers can find it. Wi-Fi is not toggled. Keep the listener running.',
      ),
      const Text(
        'For the ESP32 Wi-Fi path, the phone and ESP32 must be on the same local network.',
      ),
      const SizedBox(height: 8),
      Text(
        _triggerRunning
            ? (listening
                  ? 'Listener: running, UDP port $port'
                  : 'Listener: service running, UDP port $port unavailable')
            : 'Listener: stopped',
      ),
      SelectableText(
        'ESP32 trigger: send a UDP packet to port $port with payload "$token".',
      ),
      const SelectableText(
        'D2M trigger: broadcast com.example.scion_app.D2M_ALERT (send it with '
        'the package set) or an SMS containing "SCION-RESCUE".',
      ),
      if (_triggerRunning && !shizukuReady)
        const Text(
          'Shizuku is not ready, so received triggers cannot change the radios yet.',
        ),
      const SizedBox(height: 8),
      FilledButton.tonal(
        onPressed: _busy
            ? null
            : (_triggerRunning ? _stopTrigger : _startTrigger),
        child: Text(
          _triggerRunning
              ? 'Stop rescue trigger listener'
              : 'Start rescue trigger listener',
        ),
      ),
      FilledButton(
        onPressed: _busy ? null : () => _triggerNow('manual'),
        child: const Text('Enable local-only AP + Bluetooth now'),
      ),
      OutlinedButton(
        onPressed: _busy ? null : _stopSimulation,
        child: const Text('Stop simulation'),
      ),
      OutlinedButton(
        onPressed: _busy ? null : () => _triggerNow('d2m'),
        child: const Text('Simulate D2M trigger'),
      ),
      OutlinedButton(
        onPressed: _busy ? null : () => _triggerNow('wifi'),
        child: const Text('Simulate ESP32 Wi-Fi trigger'),
      ),
      if (lastMs > 0)
        Text(
          'Last trigger: ${lastSource.isEmpty ? 'unknown' : lastSource} at '
          '${_formatTimestamp(lastMs)} - '
          '${lastSuccess ? 'success' : 'failed'}'
          '${lastDetail.isEmpty ? '' : ' ($lastDetail)'}',
        ),
      const SizedBox(height: 20),
    ];
  }

  List<Widget> _localOnlyHotspotSection(BuildContext context) => [
    Text('Local-only AP test', style: Theme.of(context).textTheme.titleMedium),
    const Text(
      'Starts a temporary Android local-only network for nearby devices. It has no internet access and ends when stopped or when Android releases the app reservation. Rescue triggers use this AP directly.',
    ),
    if (_localOnlyHotspot case final hotspot?)
      SelectableText(
        'Network: ${hotspot['ssid'] ?? 'Unknown'}\n'
        'Password: ${hotspot['passphrase']?.toString().isNotEmpty == true ? hotspot['passphrase'] : 'Open network'}',
      ),
    FilledButton.tonal(
      onPressed: _busy || _localOnlyHotspot != null
          ? null
          : _startLocalOnlyHotspot,
      child: const Text('Start temporary local-only AP'),
    ),
    OutlinedButton(
      onPressed: _busy || _localOnlyHotspot == null
          ? null
          : _stopLocalOnlyHotspot,
      child: const Text('Stop local-only AP'),
    ),
    const SizedBox(height: 20),
  ];

  @override
  void dispose() {
    _timer?.cancel();
    _triggerPoll?.cancel();
    _minutesController.dispose();
    _secondsController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('SCION Rescue Demo')),
      body: ListView(
        padding: const EdgeInsets.all(24),
        children: [
          const Text(
            'SCION is a disaster-response demo. A D2M alert or an ESP32 Wi-Fi '
            'trigger can turn on this phone\'s local-only AP and Bluetooth so rescuers '
            'can find it. Survivor detection itself is not implemented here.',
          ),
          const SizedBox(height: 8),
          const Text(
            'A brief global status overlay appears after a successful change. Allow Display over other apps when prompted.',
          ),
          const SizedBox(height: 12),
          Text(_message, style: Theme.of(context).textTheme.bodyLarge),
          const SizedBox(height: 20),
          FilledButton(
            onPressed: _busy ? null : _checkService,
            child: const Text('Check service and permission'),
          ),
          OutlinedButton(
            onPressed: _busy ? null : _openShizuku,
            child: const Text('Open Shizuku app'),
          ),
          FilledButton.tonal(
            onPressed: _busy || !_serviceRunning || _permissionGranted
                ? null
                : _requestPermission,
            child: const Text('Request Shizuku permission'),
          ),
          const SizedBox(height: 20),
          ..._triggerSection(context),
          ..._localOnlyHotspotSection(context),
          Text(
            'Laptop Bluetooth control',
            style: Theme.of(context).textTheme.titleMedium,
          ),
          Text(
            'Uses encrypted, paired BLE commands. Start the service, pair the laptop when prompted, then run `python ../scion_wifi_cli.py on` or `python ../scion_wifi_cli.py off` from this folder. Install the CLI dependency with `python -m pip install -r ../requirements.txt`.',
          ),
          FilledButton.tonal(
            onPressed: _busy ? null : _toggleBluetoothControl,
            child: Text(
              _bluetoothControlEnabled
                  ? 'Stop laptop Bluetooth control'
                  : 'Start laptop Bluetooth control',
            ),
          ),
          const SizedBox(height: 20),
          Text(
            'Schedule Wi-Fi search',
            style: Theme.of(context).textTheme.titleMedium,
          ),
          DropdownButton<_WifiAction>(
            value: _wifiAction,
            isExpanded: true,
            onChanged: _timer != null || _busy
                ? null
                : (action) {
                    if (action != null) setState(() => _wifiAction = action);
                  },
            items: _WifiAction.values
                .map(
                  (action) => DropdownMenuItem(
                    value: action,
                    child: Text(action.label),
                  ),
                )
                .toList(),
          ),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _minutesController,
                  enabled: _timer == null && !_busy,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(labelText: 'Minutes'),
                ),
              ),
              const SizedBox(width: 16),
              Expanded(
                child: TextField(
                  controller: _secondsController,
                  enabled: _timer == null && !_busy,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(labelText: 'Seconds'),
                ),
              ),
            ],
          ),
          const Text('Set a delay from 1 second up to 24 hours.'),
          if (_timer != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: Text(
                'Time until Wi-Fi search changes: ${_formatDuration(_remaining)}',
                textAlign: TextAlign.center,
                style: Theme.of(context).textTheme.headlineSmall,
              ),
            ),
          FilledButton(
            onPressed: _busy || !_permissionGranted || _timer != null
                ? null
                : _scheduleWifiChange,
            child: Text('Schedule ${_wifiAction.label}'),
          ),
          if (_timer != null)
            OutlinedButton(
              onPressed: _cancelTimer,
              child: const Text('Cancel timer'),
            ),
          const Text(
            'Android runs scheduled changes in the background. Battery saver may delay them; Shizuku must still be running.',
          ),
          FilledButton.tonal(
            onPressed: _busy || !_permissionGranted || _timer != null
                ? null
                : () => _runWifiAction(_WifiAction.disable),
            child: const Text('Pause Wi-Fi search now'),
          ),
          FilledButton.tonal(
            onPressed: _busy || !_permissionGranted || _timer != null
                ? null
                : () => _runWifiAction(_WifiAction.enable),
            child: const Text('Enable Wi-Fi search now'),
          ),
          if (_commandOutput != null) ...[
            const SizedBox(height: 16),
            const Text('Command output'),
            SelectableText(_commandOutput!),
          ],
        ],
      ),
    );
  }
}
