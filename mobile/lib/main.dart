import 'dart:async';

import 'package:flutter/material.dart';

import 'app.dart';
import 'core/api_client.dart';
import 'core/config.dart';
import 'core/local_store.dart';
import 'state/log_controller.dart';
import 'state/readings_controller.dart';
import 'state/session_controller.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final api = ApiClient(baseUrl: apiBaseUrl);
  final store = SecureLocalStore();
  final session = SessionController(api: api, store: store);
  final readings = ReadingsController(
    api: api,
    store: store,
    syncProfileId: () => session.syncProfileId,
  );
  final logs = LogController(
    api: api,
    syncProfileId: () => session.syncProfileId,
  );
  runApp(DiaDosApp(session: session, readings: readings, logs: logs));
  final device = WidgetsBinding.instance.platformDispatcher.locale.languageCode;
  unawaited(_start(session, device));
}

Future<void> _start(SessionController session, String deviceLanguage) async {
  await session.restore(deviceLanguage: deviceLanguage);
  try {
    await session.refreshProfile();
  } on Exception {
    // Offline or an expired token: the cached profile is used.
  }
}
