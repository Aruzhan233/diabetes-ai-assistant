import 'package:flutter/widgets.dart';

import 'log_controller.dart';
import 'readings_controller.dart';
import 'session_controller.dart';

/// Gives every screen access to the controllers.
class AppScope extends InheritedWidget {
  const AppScope({
    super.key,
    required this.session,
    required this.readings,
    required this.logs,
    required super.child,
  });

  final SessionController session;
  final ReadingsController readings;
  final LogController logs;

  static AppScope of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<AppScope>()!;

  @override
  bool updateShouldNotify(AppScope oldWidget) =>
      session != oldWidget.session ||
      readings != oldWidget.readings ||
      logs != oldWidget.logs;
}
