import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/theme.dart';
import '../domain/glucose.dart';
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
