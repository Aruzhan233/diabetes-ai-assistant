import 'dart:async';

import 'package:flutter/material.dart';

import 'core/theme.dart';
import 'l10n/app_localizations.dart';
import 'screens/intro_screen.dart';
import 'screens/login_screen.dart';
import 'screens/main_shell.dart';
import 'screens/onboarding_screen.dart';
import 'screens/simple_screens.dart';
import 'state/app_scope.dart';
import 'state/log_controller.dart';
import 'state/readings_controller.dart';
import 'state/session_controller.dart';

class DiaDosApp extends StatefulWidget {
  const DiaDosApp({
    super.key,
    required this.session,
    required this.readings,
    required this.logs,
  });

  final SessionController session;
  final ReadingsController readings;
  final LogController logs;

  @override
  State<DiaDosApp> createState() => _DiaDosAppState();
}

class _DiaDosAppState extends State<DiaDosApp> {
  late final AppLifecycleListener _lifecycle;
  late final Timer _retry;

  @override
  void initState() {
    super.initState();
    widget.session.addListener(_onSession);
    _lifecycle = AppLifecycleListener(onResume: _sync);
    // The network can return while the app is open, so the queue is retried.
    _retry = Timer.periodic(const Duration(seconds: 60), (_) => _sync());
    _onSession();
  }

  @override
  void dispose() {
    _retry.cancel();
    _lifecycle.dispose();
    widget.session.removeListener(_onSession);
    super.dispose();
  }

  void _onSession() {
    final user = widget.session.user;
    final patientId = user != null && user.isPatient ? user.id : null;
    unawaited(widget.readings.bind(patientId));
    unawaited(
      widget.logs.bind(patientId == null ? null : widget.session.profile?.id),
    );
    _sync();
  }

  void _sync() => unawaited(widget.readings.sync());

  @override
  Widget build(BuildContext context) {
    return AppScope(
      session: widget.session,
      readings: widget.readings,
      logs: widget.logs,
      child: ListenableBuilder(
        listenable: widget.session,
        builder: (context, _) => MaterialApp(
          debugShowCheckedModeBanner: false,
          title: 'DiaDos',
          theme: buildTheme(),
          locale: Locale(widget.session.language),
          supportedLocales: AppLocalizations.supportedLocales,
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          home: _home(),
        ),
      ),
    );
  }

  Widget _home() {
    final session = widget.session;
    switch (session.status) {
      case SessionStatus.loading:
        return const SplashScreen();
      case SessionStatus.signedOut:
        return session.introSeen ? const LoginScreen() : const IntroScreen();
      case SessionStatus.signedIn:
        if (!session.user!.isPatient) return const OtherRoleScreen();
        final profile = session.profile;
        if (profile == null) return const ProfileRetryScreen();
        if (!profile.isOnboarded) return const OnboardingScreen();
        return const MainShell();
    }
  }
}
