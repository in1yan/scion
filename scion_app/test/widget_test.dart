// This is a basic Flutter widget test.
//
// To perform an interaction with a widget in your test, use the WidgetTester
// utility in the flutter_test package. For example, you can send tap and scroll
// gestures. You can also use WidgetTester to find child widgets in the widget
// tree, read text, and verify that the values of widget properties are correct.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:scion_app/main.dart';

void main() {
  testWidgets('shows Shizuku setup actions', (WidgetTester tester) async {
    await tester.pumpWidget(const MyApp());

    expect(find.text('SCION Rescue Demo'), findsOneWidget);
    expect(find.text('Check service and permission'), findsOneWidget);
    expect(find.text('Request Shizuku permission'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Start laptop Bluetooth control'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Laptop Bluetooth control'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Start temporary local-only AP'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Local-only AP test'), findsOneWidget);
    expect(find.text('Stop local-only AP'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Schedule Wi-Fi search'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Schedule Wi-Fi search'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Minutes'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Minutes'), findsOneWidget);
    expect(find.text('Seconds'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Pause Wi-Fi search now'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Pause Wi-Fi search now'), findsOneWidget);
    expect(find.text('Enable Wi-Fi search now'), findsOneWidget);
  });

  testWidgets('shows an action to stop the rescue simulation', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(const MyApp());
    await tester.scrollUntilVisible(
      find.text('Enable local-only AP + Bluetooth now'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Enable local-only AP + Bluetooth now'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Stop simulation'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Stop simulation'), findsOneWidget);
  });
}
