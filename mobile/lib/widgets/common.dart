import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/health_log.dart';
import '../domain/models.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';

/// White rounded block used on every screen.
class AppCard extends StatelessWidget {
  const AppCard({super.key, required this.child, this.color = Colors.white});

  final Widget child;
  final Color color;

  @override
  Widget build(BuildContext context) => Card(
    margin: EdgeInsets.zero,
    elevation: 0,
    color: color,
    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
    child: SizedBox(
      width: double.infinity,
      child: Padding(padding: const EdgeInsets.all(18), child: child),
    ),
  );
}

class SectionTitle extends StatelessWidget {
  const SectionTitle(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: Text(
      text,
      style: const TextStyle(
        fontSize: 14,
        fontWeight: FontWeight.w600,
        color: AppColors.muted,
      ),
    ),
  );
}

/// Several options where one can be selected.
class ChoiceRow<T> extends StatelessWidget {
  const ChoiceRow({
    super.key,
    required this.options,
    required this.selected,
    required this.onSelected,
  });

  final Map<T, String> options;
  final T? selected;
  final ValueChanged<T> onSelected;

  @override
  Widget build(BuildContext context) => Wrap(
    spacing: 8,
    runSpacing: 4,
    children: [
      for (final option in options.entries)
        ChoiceChip(
          label: Text(option.value),
          selected: option.key == selected,
          onSelected: (_) => onSelected(option.key),
        ),
    ],
  );
}

class LanguageChoice extends StatelessWidget {
  const LanguageChoice({super.key});

  @override
  Widget build(BuildContext context) {
    final session = AppScope.of(context).session;
    return ListenableBuilder(
      listenable: session,
      builder: (context, _) => ChoiceRow<String>(
        options: const {'ru': 'Русский', 'kk': 'Қазақша', 'en': 'English'},
        selected: session.language,
        onSelected: session.setLanguage,
      ),
    );
  }
}

/// Button that shows progress and cannot be pressed twice.
class BusyButton extends StatelessWidget {
  const BusyButton({
    super.key,
    required this.label,
    required this.busy,
    required this.onPressed,
  });

  final String label;
  final bool busy;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) => FilledButton(
    onPressed: busy ? null : onPressed,
    child: busy
        ? const SizedBox.square(
            dimension: 22,
            child: CircularProgressIndicator(strokeWidth: 2.5),
          )
        : Text(label, textAlign: TextAlign.center),
  );
}

/// Glucose zone: always a colour together with a text label.
class LevelBadge extends StatelessWidget {
  const LevelBadge(this.level, {super.key});

  final GlucoseLevel level;

  @override
  Widget build(BuildContext context) {
    final (background, foreground) = switch (level) {
      GlucoseLevel.urgentLow => (AppColors.danger, Colors.white),
      GlucoseLevel.inRange => (AppColors.okBackground, AppColors.okText),
      GlucoseLevel.low || GlucoseLevel.high || GlucoseLevel.veryHigh => (
        AppColors.warningBackground,
        AppColors.warningText,
      ),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        levelLabel(AppLocalizations.of(context), level),
        style: TextStyle(
          color: foreground,
          fontSize: 13,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

String levelLabel(AppLocalizations l10n, GlucoseLevel level) => switch (level) {
  GlucoseLevel.urgentLow => l10n.levelUrgentLow,
  GlucoseLevel.low => l10n.levelLow,
  GlucoseLevel.inRange => l10n.levelInRange,
  GlucoseLevel.high => l10n.levelHigh,
  GlucoseLevel.veryHigh => l10n.levelVeryHigh,
};

String tagLabel(AppLocalizations l10n, ReadingTag tag) => switch (tag) {
  ReadingTag.fasting => l10n.tagFasting,
  ReadingTag.beforeMeal => l10n.tagBeforeMeal,
  ReadingTag.afterMeal => l10n.tagAfterMeal,
  ReadingTag.bedtime => l10n.tagBedtime,
  ReadingTag.night => l10n.tagNight,
};

String contextLabel(AppLocalizations l10n, ReadingContext item) =>
    switch (item) {
      ReadingContext.stress => l10n.contextStress,
      ReadingContext.sport => l10n.contextSport,
      ReadingContext.sleep => l10n.contextSleep,
    };

String kindLabel(AppLocalizations l10n, LogKind kind) => switch (kind) {
  LogKind.meal => l10n.kindMeal,
  LogKind.insulin => l10n.kindInsulin,
  LogKind.activity => l10n.kindActivity,
  LogKind.symptom => l10n.kindSymptom,
  LogKind.medication => l10n.kindMedication,
};

IconData kindIcon(LogKind kind) => switch (kind) {
  LogKind.meal => Icons.restaurant,
  LogKind.insulin => Icons.vaccines_outlined,
  LogKind.activity => Icons.directions_run,
  LogKind.symptom => Icons.sentiment_dissatisfied_outlined,
  LogKind.medication => Icons.medication_outlined,
};

/// "26 Dec, 10:30" in the interface language, always with a 24-hour clock.
String formatDateTime(BuildContext context, DateTime at) {
  final material = MaterialLocalizations.of(context);
  return '${material.formatShortMonthDay(at)}, ${formatTime(context, at)}';
}

String formatTime(BuildContext context, DateTime at) =>
    MaterialLocalizations.of(context).formatTimeOfDay(
      TimeOfDay.fromDateTime(at),
      alwaysUse24HourFormat: true,
    );

Future<bool> confirm(
  BuildContext context, {
  required String text,
  required String action,
}) async {
  final l10n = AppLocalizations.of(context);
  final confirmed = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      content: Text(text),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(false),
          child: Text(l10n.cancel),
        ),
        TextButton(
          onPressed: () => Navigator.of(context).pop(true),
          child: Text(action),
        ),
      ],
    ),
  );
  return confirmed ?? false;
}

String errorText(AppLocalizations l10n, Object error) {
  if (error is NetworkException) return l10n.errorNetwork;
  if (error is ApiException && error.status == 401) return l10n.sessionExpired;
  return l10n.errorUnknown;
}

void showMessage(BuildContext context, String text) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text)));
}
