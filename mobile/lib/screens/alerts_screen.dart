import 'package:flutter/material.dart';

import '../domain/glucose.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';

/// Readings outside the target range. Real notifications come with the alert
/// engine (DIP-26).
class AlertsScreen extends StatelessWidget {
  const AlertsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scope = AppScope.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.alertsTitle)),
      body: ListenableBuilder(
        listenable: scope.readings,
        builder: (context, _) {
          final profile = scope.session.profile;
          final unit = profile?.unit ?? GlucoseUnit.mmol;
          final limits = profile?.thresholds ?? const Thresholds();
          final items = scope.readings.items
              .where((r) => classify(r.mmol, limits) != GlucoseLevel.inRange)
              .take(50)
              .toList();
          return ListView(
            padding: const EdgeInsets.all(20),
            children: [
              Text(l10n.alertsHint),
              const SizedBox(height: 14),
              if (items.isEmpty) AppCard(child: Text(l10n.alertsEmpty)),
              for (final reading in items) ...[
                AppCard(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      LevelBadge(classify(reading.mmol, limits)),
                      const SizedBox(height: 8),
                      Text(
                        '${unit.format(reading.mmol)} ${unit.apiValue}',
                        style: const TextStyle(
                          fontSize: 20,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      Text(formatDateTime(context, reading.measuredAt)),
                    ],
                  ),
                ),
                const SizedBox(height: 10),
              ],
            ],
          );
        },
      ),
    );
  }
}
