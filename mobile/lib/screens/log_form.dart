import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/theme.dart';
import '../domain/health_log.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import '../widgets/entry_form.dart';

enum _Input { text, decimal, integer }

class _Field {
  const _Field(
    this.key,
    this.label, {
    this.input = _Input.text,
    this.optional = false,
    this.allowZero = false,
    this.max = 0,
    this.maxLength = 100,
  });

  /// Name in the API.
  final String key;
  final String label;
  final _Input input;
  final bool optional;
  final bool allowZero;

  /// Largest number that the API accepts. This is an input check, not a
  /// medical limit.
  final num max;
  final int maxLength;
}

typedef _Choice = ({String key, String label, Map<String, String> options});

/// Meal, insulin, activity, symptom or medication. The app only records what
/// has already happened and never suggests a dose.
class LogForm extends StatefulWidget {
  const LogForm({super.key, required this.kind, required this.header});

  final LogKind kind;
  final Widget header;

  @override
  State<LogForm> createState() => _LogFormState();
}

class _LogFormState extends State<LogForm> {
  final _controllers = <String, TextEditingController>{};
  final _errors = <String, String>{};
  String? _choice;
  DateTime? _at;
  bool _busy = false;

  @override
  void dispose() {
    for (final controller in _controllers.values) {
      controller.dispose();
    }
    super.dispose();
  }

  List<_Field> _fields(AppLocalizations l10n) => [
    ...switch (widget.kind) {
      LogKind.meal => [
        _Field('description', l10n.mealDescription, maxLength: 200),
        _Field(
          'carbs_g',
          l10n.mealCarbs,
          input: _Input.decimal,
          allowZero: true,
          max: 1000,
        ),
      ],
      LogKind.insulin => [
        _Field(
          'dose_units',
          l10n.insulinDose,
          input: _Input.decimal,
          max: 1000,
        ),
        _Field('insulin_name', l10n.insulinName, optional: true),
      ],
      LogKind.activity => [
        _Field('activity_type', l10n.activityType),
        _Field(
          'duration_minutes',
          l10n.durationMinutes,
          input: _Input.integer,
          max: 1440,
        ),
      ],
      LogKind.symptom => [
        _Field('name', l10n.symptomName),
        _Field(
          'duration_minutes',
          l10n.durationMinutes,
          input: _Input.integer,
          optional: true,
          max: 1440,
        ),
      ],
      LogKind.medication => [
        _Field('name', l10n.medicationName, maxLength: 200),
        _Field(
          'dose',
          l10n.medicationDose,
          input: _Input.decimal,
          max: 100000,
        ),
        _Field('dose_unit', l10n.medicationUnit, maxLength: 20),
      ],
    },
    _Field('notes', l10n.notes, optional: true, maxLength: 1000),
  ];

  _Choice? _choiceFor(AppLocalizations l10n) => switch (widget.kind) {
    LogKind.insulin => (
      key: 'insulin_type',
      label: l10n.insulinType,
      options: insulinTypes(l10n),
    ),
    LogKind.activity => (
      key: 'intensity',
      label: l10n.intensity,
      options: intensities(l10n),
    ),
    LogKind.symptom => (
      key: 'severity',
      label: l10n.severity,
      options: severities(l10n),
    ),
    LogKind.meal || LogKind.medication => null,
  };

  /// Returns the value for the API, or null after adding an error.
  Object? _read(_Field field, String text, AppLocalizations l10n) {
    if (field.input == _Input.text) return text;
    final number = field.input == _Input.integer
        ? int.tryParse(text)
        : double.tryParse(text.replaceAll(',', '.'));
    if (number == null ||
        !number.isFinite ||
        number < 0 ||
        (number == 0 && !field.allowZero) ||
        number > field.max) {
      _errors[field.key] = l10n.checkNumber;
      return null;
    }
    return number;
  }

  Future<void> _save() async {
    final l10n = AppLocalizations.of(context);
    final choice = _choiceFor(l10n);
    final details = <String, dynamic>{};
    _errors.clear();
    for (final field in _fields(l10n)) {
      final text = _controllers[field.key]?.text.trim() ?? '';
      if (text.isEmpty) {
        if (!field.optional) _errors[field.key] = l10n.fillField;
        continue;
      }
      final value = _read(field, text, l10n);
      if (value != null) details[field.key] = value;
    }
    if (choice != null) {
      if (_choice == null) {
        _errors[choice.key] = l10n.chooseOption;
      } else {
        details[choice.key] = _choice;
      }
    }
    setState(() {});
    if (_errors.isNotEmpty) return;

    final logs = AppScope.of(context).logs;
    final messenger = ScaffoldMessenger.of(context);
    final navigator = Navigator.of(context);
    setState(() => _busy = true);
    try {
      await logs.add(widget.kind, _at ?? DateTime.now(), details);
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      // After a broken connection the entry may already be on the server, so
      // the user checks the diary before sending it again.
      showMessage(
        context,
        error is NetworkException ? l10n.logNotConfirmed : errorText(l10n, error),
      );
      return;
    }
    if (!mounted) return;
    messenger.showSnackBar(SnackBar(content: Text(l10n.entrySaved)));
    navigator.pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final choice = _choiceFor(l10n);
    final choiceError = choice == null ? null : _errors[choice.key];
    return EntryForm(
      busy: _busy,
      onSave: _save,
      children: [
        widget.header,
        const SizedBox(height: 16),
        for (final field in _fields(l10n)) ...[
          TextField(
            controller: _controllers[field.key] ??= TextEditingController(),
            maxLength: field.maxLength,
            keyboardType: switch (field.input) {
              _Input.text => TextInputType.text,
              _Input.integer => TextInputType.number,
              _Input.decimal => const TextInputType.numberWithOptions(
                decimal: true,
              ),
            },
            decoration: InputDecoration(
              labelText: field.optional
                  ? l10n.optionalField(name: field.label)
                  : field.label,
              errorText: _errors[field.key],
              counterText: '',
            ),
          ),
          const SizedBox(height: 14),
        ],
        if (choice != null) ...[
          SectionTitle(choice.label),
          ChoiceRow<String>(
            options: choice.options,
            selected: _choice,
            onSelected: (value) => setState(() => _choice = value),
          ),
          if (choiceError != null)
            Text(choiceError, style: const TextStyle(color: AppColors.danger)),
          const SizedBox(height: 16),
        ],
        SectionTitle(l10n.time),
        WhenField(
          value: _at,
          onChanged: (value) => setState(() => _at = value),
        ),
        const SizedBox(height: 16),
        Text(
          l10n.noDoseNotice,
          style: const TextStyle(fontSize: 12, color: AppColors.muted),
        ),
      ],
    );
  }
}

Map<String, String> insulinTypes(AppLocalizations l10n) => {
  'rapid_acting': l10n.insulinRapid,
  'short_acting': l10n.insulinShort,
  'intermediate_acting': l10n.insulinIntermediate,
  'long_acting': l10n.insulinLong,
  'ultra_long_acting': l10n.insulinUltraLong,
  'premixed': l10n.insulinPremixed,
  'other': l10n.other,
};

Map<String, String> intensities(AppLocalizations l10n) => {
  'low': l10n.intensityLow,
  'moderate': l10n.intensityModerate,
  'high': l10n.intensityHigh,
};

Map<String, String> severities(AppLocalizations l10n) => {
  'mild': l10n.severityMild,
  'moderate': l10n.severityModerate,
  'severe': l10n.severitySevere,
};
