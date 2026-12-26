import 'package:flutter/material.dart';

import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import 'login_screen.dart';

/// Shown to parents until the parent view is built (DIP-30) and to doctors,
/// who will use the web panel (DIP-33).
class OtherRoleScreen extends StatelessWidget {
  const OtherRoleScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final session = AppScope.of(context).session;
    final isParent = session.user?.role == 'parent';
    return Scaffold(
      appBar: AppBar(title: const Text('DiaDos')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            AppCard(child: Text(isParent ? l10n.parentSoon : l10n.useWebPanel)),
            const SizedBox(height: 20),
            const LanguageChoice(),
            const SizedBox(height: 20),
            OutlinedButton(
              onPressed: session.signOut,
              child: Text(l10n.signOut),
            ),
          ],
        ),
      ),
    );
  }
}

/// The user is signed in, but the profile has never been loaded.
class ProfileRetryScreen extends StatefulWidget {
  const ProfileRetryScreen({super.key});

  @override
  State<ProfileRetryScreen> createState() => _ProfileRetryScreenState();
}

class _ProfileRetryScreenState extends State<ProfileRetryScreen> {
  bool _busy = false;

  Future<void> _retry() async {
    final session = AppScope.of(context).session;
    if (session.needsSignIn) {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => LoginScreen(email: session.user?.email ?? ''),
        ),
      );
      return;
    }
    setState(() => _busy = true);
    try {
      await session.refreshProfile();
    } catch (error) {
      if (mounted) {
        showMessage(context, errorText(AppLocalizations.of(context), error));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('DiaDos')),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            children: [
              AppCard(child: Text(l10n.profileNotLoaded)),
              const SizedBox(height: 20),
              BusyButton(label: l10n.retry, busy: _busy, onPressed: _retry),
              const SizedBox(height: 12),
              OutlinedButton(
                onPressed: AppScope.of(context).session.signOut,
                child: Text(l10n.signOut),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
