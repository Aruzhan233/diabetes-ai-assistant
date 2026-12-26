import 'dart:convert';

import 'package:diados/app.dart';
import 'package:diados/core/api_client.dart';
import 'package:diados/screens/emergency_screen.dart';
import 'package:diados/state/readings_controller.dart';
import 'package:diados/state/session_controller.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'fakes.dart';

void main() {
  late ReadingsController readings;

  /// Opens the app without internet, as a patient who signed in earlier.
  Future<void> openOffline(WidgetTester tester) async {
    final store = MemoryStore();
    store.data['session'] = jsonEncode({
      'token': 'abc',
      'user': {'id': 'u1', 'email': 'a@b.kz', 'role': 'patient'},
      'profile': {
        'id': 'p1',
        'diabetes_type': '1',
        'treatment_type': 'insulin',
        'units': 'mmol/L',
      },
    });
    final api = ApiClient(
      baseUrl: 'http://test',
      client: MockClient((_) async => throw http.ClientException('offline')),
    );
    final session = SessionController(api: api, store: store);
    readings = ReadingsController(
      api: api,
      store: store,
      syncProfileId: () => session.syncProfileId,
    );
    await tester.pumpWidget(DiaDosApp(session: session, readings: readings));
    await session.restore();
    await tester.pumpAndSettle();
  }

  Future<void> enter(WidgetTester tester, String value) async {
    await tester.tap(find.text('Добавить показание'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), value);
    await tester.tap(find.text('Перед сном'));
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
  }

  testWidgets('2.8 opens the emergency screen without internet', (
    tester,
  ) async {
    await openOffline(tester);
    expect(find.text('Недостаточно данных'), findsOneWidget);

    await enter(tester, '2.8');
    expect(find.byType(EmergencyScreen), findsOneWidget);
    expect(find.text('Позвонить 103'), findsOneWidget);
    expect(readings.pendingCount, 1);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('6.4 is saved and shown on the home screen', (tester) async {
    await openOffline(tester);
    await enter(tester, '6.4');
    expect(find.byType(EmergencyScreen), findsNothing);
    await tester.tap(find.text('Готово'));
    await tester.pumpAndSettle();
    expect(find.textContaining('6.4'), findsOneWidget);
    expect(find.text('В норме'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a possible unit mix-up is not saved silently', (tester) async {
    await openOffline(tester);
    await enter(tester, '120');
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(readings.items, isEmpty);
    await tester.pumpWidget(const SizedBox());
  });
}
