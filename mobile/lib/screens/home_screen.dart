import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/models.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import 'add_reading_screen.dart';
import 'login_screen.dart';
import 'settings_screen.dart';

class HomeScreen extends StatelessWidget {
  const HomeScreen({super.key});

  void _open(BuildContext context, Widget screen) => Navigator.of(
    context,
  ).push(MaterialPageRoute<void>(builder: (_) => screen));

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scope = AppScope.of(context);
    final session = scope.session;
    final readings = scope.readings;
    return ListenableBuilder(
      listenable: Listenable.merge([session, readings]),
      builder: (context, _) {
        final now = DateTime.now();
        final today = readings.items
            .where((r) => DateUtils.isSameDay(r.measuredAt, now))
            .length;
        return Scaffold(
          appBar: AppBar(
            title: Text(
              MaterialLocalizations.of(context).formatMediumDate(now),
            ),
            actions: [
              IconButton(
                tooltip: l10n.settings,
                onPressed: () => _open(context, const SettingsScreen()),
                icon: const Icon(Icons.settings_outlined),
              ),
            ],
          ),
          body: SafeArea(
            child: Column(
              children: [
                Expanded(
                  child: ListView(
                    padding: const EdgeInsets.all(20),
                    children: [
                      if (session.needsSignIn) ...[
                        AppCard(
                          color: AppColors.neutralBackground,
                          child: Column(
                            children: [
                              Text(l10n.sessionExpired),
                              TextButton(
                                onPressed: () => _open(
                                  context,
                                  LoginScreen(email: session.user?.email ?? ''),
                                ),
                                child: Text(l10n.signIn),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 14),
                      ],
                      _LatestCard(
                        reading: readings.latest,
                        unit: session.profile?.unit ?? GlucoseUnit.mmol,
                        limits:
                            session.profile?.thresholds ?? const Thresholds(),
                      ),
                      const SizedBox(height: 14),
                      const _RiskCard(),
                      const SizedBox(height: 14),
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(
                            child: _Counter(l10n.readingsToday, today),
                          ),
                          const SizedBox(width: 12),
                          Expanded(
                            child: _Counter(
                              l10n.waitingToSend,
                              readings.pendingCount,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 8, 20, 16),
                  child: FilledButton.icon(
                    onPressed: () => _open(context, const AddReadingScreen()),
                    icon: const Icon(Icons.add),
                    label: Text(l10n.addReading),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _LatestCard extends StatelessWidget {
  const _LatestCard({
    required this.reading,
    required this.unit,
    required this.limits,
  });

  final GlucoseReading? reading;
  final GlucoseUnit unit;
  final Thresholds limits;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final reading = this.reading;
    if (reading == null) return AppCard(child: Text(l10n.noReadings));

    final material = MaterialLocalizations.of(context);
    final tag = reading.tag;
    // The date is always shown, so an old reading does not look current.
    final details = [
      if (tag != null) tagLabel(l10n, tag),
      material.formatShortMonthDay(reading.measuredAt),
      material.formatTimeOfDay(
        TimeOfDay.fromDateTime(reading.measuredAt),
        alwaysUse24HourFormat: true,
      ),
    ].join(' · ');
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionTitle(l10n.latestReading),
          Text.rich(
            TextSpan(
              text: unit.format(reading.mmol),
              style: const TextStyle(fontSize: 54, fontWeight: FontWeight.w800),
              children: [
                TextSpan(
                  text: ' ${unit.apiValue}',
                  style: const TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.w400,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 6),
          LevelBadge(classify(reading.mmol, limits)),
          const SizedBox(height: 8),
          Text(details, style: const TextStyle(color: AppColors.muted)),
        ],
      ),
    );
  }
}

/// Placeholder until the risk endpoint exists (DIP-32). It must say "not
/// enough data" and never look like a low risk.
class _RiskCard extends StatelessWidget {
  const _RiskCard();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AppCard(
      color: AppColors.neutralBackground,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionTitle(l10n.riskTitle),
          Text(
            l10n.riskNoData,
            style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 4),
          Text(l10n.riskNoDataText),
        ],
      ),
    );
  }
}

class _Counter extends StatelessWidget {
  const _Counter(this.label, this.value);

  final String label;
  final int value;

  @override
  Widget build(BuildContext context) => AppCard(
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          label,
          style: const TextStyle(fontSize: 12, color: AppColors.muted),
        ),
        Text(
          '$value',
          style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w700),
        ),
      ],
    ),
  );
}
