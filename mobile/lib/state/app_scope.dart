import 'package:flutter/widgets.dart';

import 'readings_controller.dart';
import 'session_controller.dart';

/// Gives every screen access to the two controllers.
class AppScope extends InheritedWidget {
  const AppScope({
    super.key,
    required this.session,
    required this.readings,
    required super.child,
  });

  final SessionController session;
  final ReadingsController readings;

  static AppScope of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<AppScope>()!;

  @override
  bool updateShouldNotify(AppScope oldWidget) =>
      session != oldWidget.session || readings != oldWidget.readings;
}
