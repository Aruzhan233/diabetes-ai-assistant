import 'package:flutter/material.dart';

import '../l10n/app_localizations.dart';
import '../widgets/common.dart';
import '../widgets/drop_logo.dart';

/// Placeholder until the AI coach is ready (DIP-34). It shows no invented
/// answers.
class CoachScreen extends StatelessWidget {
  const CoachScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.tabCoach)),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          const Center(child: DropLogo()),
          const SizedBox(height: 20),
          AppCard(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  l10n.coachSoon,
                  style: const TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 8),
                Text(l10n.coachText),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
