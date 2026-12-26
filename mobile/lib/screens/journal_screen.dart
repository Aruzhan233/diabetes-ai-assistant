import 'dart:async';

import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/health_log.dart';
import '../domain/models.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import 'add_reading_screen.dart';
import 'log_form.dart';

/// One line of the diary.
typedef _Item = ({
  DateTime at,
  IconData icon,
  String title,
  String subtitle,
  Future<void> Function()? delete,
});

/// Readings and other entries together, newest first.
class JournalScreen extends StatefulWidget {
  const JournalScreen({super.key});

  @override
  State<JournalScreen> createState() => _JournalScreenState();
}

class _JournalScreenState extends State<JournalScreen> {
  bool _loaded = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_loaded) return;
    _loaded = true;
    // After this frame, because loading notifies the widgets being built.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_refresh());
    });
  }

  Future<void> _refresh() async {
    final scope = AppScope.of(context);
    await Future.wait([scope.readings.sync(), scope.logs.refresh()]);
  }

  Future<void> _delete(_Item item) async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await confirm(
      context,
      text: l10n.deleteEntryQuestion(entry: item.title),
      action: l10n.delete,
    );
    if (!confirmed) return;
    try {
      await item.delete!();
    } catch (error) {
      if (mounted) showMessage(context, errorText(l10n, error));
    }
  }

  List<_Item> _items(AppLocalizations l10n, AppScope scope) {
    final unit = scope.session.profile?.unit ?? GlucoseUnit.mmol;
    final limits = scope.session.profile?.thresholds ?? const Thresholds();
    return [
      for (final reading in scope.readings.items)
        (
          at: reading.measuredAt,
          icon: Icons.water_drop_outlined,
          title: '${unit.format(reading.mmol)} ${unit.apiValue}',
          subtitle: _readingDetails(l10n, reading, limits),
          delete: reading.serverId == null
              ? null
              : () => scope.readings.remove(reading),
        ),
      for (final entry in scope.logs.entries)
        (
          at: entry.at,
          icon: kindIcon(entry.kind),
          title: _logTitle(l10n, entry),
          subtitle: _logDetails(l10n, entry),
          delete: () => scope.logs.remove(entry),
        ),
    ]..sort((a, b) => b.at.compareTo(a.at));
  }

  String _readingDetails(
    AppLocalizations l10n,
    GlucoseReading reading,
    Thresholds limits,
  ) {
    final tag = reading.tag;
    return [
      levelLabel(l10n, classify(reading.mmol, limits)),
      if (tag != null) tagLabel(l10n, tag),
      for (final item in reading.context) contextLabel(l10n, item),
      if (!reading.synced) l10n.waitingToSend,
    ].join(' · ');
  }

  String _logTitle(AppLocalizations l10n, LogEntry entry) {
    final d = entry.details;
    final title = switch (entry.kind) {
      LogKind.meal => d['description'],
      LogKind.insulin => l10n.insulinUnits(dose: _number(d['dose_units'])),
      LogKind.activity => d['activity_type'],
      LogKind.symptom => d['name'],
      LogKind.medication => d['name'],
    };
    return title is String ? title : kindLabel(l10n, entry.kind);
  }

  String _logDetails(AppLocalizations l10n, LogEntry entry) {
    final d = entry.details;
    final minutes = d['duration_minutes'];
    final notes = d['notes'];
    return [
      kindLabel(l10n, entry.kind),
      if (d['carbs_g'] != null) l10n.carbsGrams(grams: _number(d['carbs_g'])),
      ?insulinTypes(l10n)[d['insulin_type']],
      ?intensities(l10n)[d['intensity']],
      ?severities(l10n)[d['severity']],
      if (minutes != null) l10n.minutes(count: _number(minutes)),
      if (d['dose'] != null) '${_number(d['dose'])} ${d['dose_unit'] ?? ''}',
      if (notes is String) notes,
    ].join(' · ');
  }

  /// "6" instead of "6.0".
  static String _number(Object? value) =>
      '${value is double && value == value.roundToDouble() ? value.toInt() : value ?? ''}';

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scope = AppScope.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.tabJournal)),
      floatingActionButton: FloatingActionButton(
        tooltip: l10n.newEntry,
        onPressed: () => Navigator.of(context).push(
          MaterialPageRoute<void>(builder: (_) => const AddReadingScreen()),
        ),
        child: const Icon(Icons.add),
      ),
      body: ListenableBuilder(
        listenable: Listenable.merge([
          scope.session,
          scope.readings,
          scope.logs,
        ]),
        builder: (context, _) {
          final items = _items(l10n, scope);
          final error = scope.logs.error;
          return RefreshIndicator(
            onRefresh: _refresh,
            child: ListView.builder(
              padding: const EdgeInsets.fromLTRB(20, 12, 20, 90),
              itemCount: items.length + 1,
              itemBuilder: (context, index) {
                if (index == 0) {
                  return Column(
                    children: [
                      if (error != null)
                        AppCard(
                          color: AppColors.warningBackground,
                          child: Text(
                            '${l10n.journalNotLoaded} '
                            '${errorText(l10n, error)}',
                            style: const TextStyle(
                              color: AppColors.warningText,
                            ),
                          ),
                        ),
                      if (items.isEmpty && !scope.logs.loading)
                        Padding(
                          padding: const EdgeInsets.only(top: 12),
                          child: AppCard(child: Text(l10n.journalEmpty)),
                        ),
                    ],
                  );
                }
                final item = items[index - 1];
                final newDay =
                    index == 1 ||
                    !DateUtils.isSameDay(item.at, items[index - 2].at);
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (newDay)
                      Padding(
                        padding: const EdgeInsets.only(top: 16),
                        child: SectionTitle(
                          MaterialLocalizations.of(
                            context,
                          ).formatMediumDate(item.at),
                        ),
                      ),
                    Card(
                      elevation: 0,
                      color: Colors.white,
                      margin: const EdgeInsets.only(bottom: 8),
                      child: ListTile(
                        leading: Icon(item.icon, color: AppColors.primary),
                        title: Text(item.title),
                        subtitle: Text(
                          '${formatTime(context, item.at)} · ${item.subtitle}',
                        ),
                        trailing: item.delete == null
                            ? null
                            : IconButton(
                                tooltip: l10n.delete,
                                onPressed: () => _delete(item),
                                icon: const Icon(Icons.delete_outline),
                              ),
                      ),
                    ),
                  ],
                );
              },
            ),
          );
        },
      ),
    );
  }
}
