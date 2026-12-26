import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/trends.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import '../widgets/glucose_chart.dart';

class TrendsScreen extends StatefulWidget {
  const TrendsScreen({super.key});

  @override
  State<TrendsScreen> createState() => _TrendsScreenState();
}

class _TrendsScreenState extends State<TrendsScreen> {
  int _days = 7;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scope = AppScope.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.tabTrends)),
      body: ListenableBuilder(
        listenable: Listenable.merge([scope.session, scope.readings]),
        builder: (context, _) {
          final profile = scope.session.profile;
          final unit = profile?.unit ?? GlucoseUnit.mmol;
          final limits = profile?.thresholds ?? const Thresholds();
          final now = DateTime.now();
          final start = now.subtract(Duration(days: _days));
          final all = scope.readings.items;
          final readings = all
              .where((r) => r.measuredAt.isAfter(start))
              .where((r) => !r.measuredAt.isAfter(now))
              .toList();
          final summary = summarize(readings, limits);
          // The phone holds the newest 200 readings, so a longer period may
          // be incomplete.
          final incomplete =
              all.length >= 200 && all.last.measuredAt.isAfter(start);
          return ListView(
            padding: const EdgeInsets.all(20),
            children: [
              ChoiceRow<int>(
                options: {
                  1: l10n.period1,
                  7: l10n.period7,
                  30: l10n.period30,
                },
                selected: _days,
                onSelected: (days) => setState(() => _days = days),
              ),
              const SizedBox(height: 14),
              if (summary == null)
                AppCard(child: Text(l10n.trendsEmpty))
              else
                ..._content(l10n, unit, limits, now, summary, [
                  AppCard(
                    child: GlucoseChart(
                      readings: readings,
                      days: _days,
                      now: now,
                      limits: limits,
                      unit: unit,
                      description: l10n.chartDescription(
                        count: '${summary.count}',
                        percent: '${summary.inRangePercent}',
                      ),
                    ),
                  ),
                  if (incomplete) ...[
                    const SizedBox(height: 8),
                    Text(l10n.trendsIncomplete),
                  ],
                ]),
            ],
          );
        },
      ),
    );
  }

  List<Widget> _content(
    AppLocalizations l10n,
    GlucoseUnit unit,
    Thresholds limits,
    DateTime now,
    TrendSummary summary,
    List<Widget> chart,
  ) => [
    ...chart,
    const SizedBox(height: 14),
    AppCard(
      color: AppColors.okBackground,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${summary.inRangePercent}%',
            style: const TextStyle(
              fontSize: 32,
              fontWeight: FontWeight.w800,
              color: AppColors.okText,
            ),
          ),
          Text(
            l10n.shareInRange(
              count: '${summary.count}',
              low: unit.format(limits.low),
              high: unit.format(limits.high),
              unit: unit.apiValue,
            ),
            style: const TextStyle(color: AppColors.okText),
          ),
        ],
      ),
    ),
    const SizedBox(height: 14),
    Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(child: _Number(l10n.average, unit.format(summary.average))),
        const SizedBox(width: 10),
        Expanded(child: _Number(l10n.minimum, unit.format(summary.min))),
        const SizedBox(width: 10),
        Expanded(child: _Number(l10n.maximum, unit.format(summary.max))),
      ],
    ),
    if (summary.averageByTag.isNotEmpty) ...[
      const SizedBox(height: 14),
      AppCard(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SectionTitle(l10n.averageByTag),
            for (final item in summary.averageByTag.entries)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        '${tagLabel(l10n, item.key)} (${item.value.count})',
                      ),
                    ),
                    Text(
                      '${unit.format(item.value.average)} ${unit.apiValue}',
                      style: const TextStyle(fontWeight: FontWeight.w700),
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    ],
  ];
}

class _Number extends StatelessWidget {
  const _Number(this.label, this.value);

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) => AppCard(
    child: Column(
      children: [
        Text(
          label,
          style: const TextStyle(fontSize: 12, color: AppColors.muted),
        ),
        Text(
          value,
          style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800),
        ),
      ],
    ),
  );
}
