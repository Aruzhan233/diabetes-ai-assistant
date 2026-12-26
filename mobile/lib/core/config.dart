import 'package:flutter/foundation.dart';

/// Backend address. Override it at build time:
/// `flutter run --dart-define=API_BASE_URL=http://192.168.1.10:8000`
String get apiBaseUrl {
  const fromBuild = String.fromEnvironment('API_BASE_URL');
  if (fromBuild.isNotEmpty) return fromBuild;
  // The Android emulator reaches the host computer through 10.0.2.2.
  if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) {
    return 'http://10.0.2.2:8000';
  }
  return 'http://localhost:8000';
}
