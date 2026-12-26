import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/health_log.dart';
import '../domain/models.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import '../widgets/entry_form.dart';
import 'emergency_screen.dart';
import 'log_form.dart';

/// New diary entry. Glucose is selected first, so a reading still takes three
/// taps: value, "When?" and "Save" (NFR-10).
class AddReadingScreen extends StatefulWidget {
  const AddReadingScreen({super.key});

  @override
  State<AddReadingScreen> createState() => _AddReadingScreenState();
}

class _AddReadingScreenState extends State<AddReadingScreen> {
  /// Null means glucose.
  LogKind? _kind;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final kind = _kind;
    final header = ChoiceRow<LogKind?>(
      options: {
        null: l10n.glucose,
        for (final kind in LogKind.values) kind: kindLabel(l10n, kind),
      },
      selected: kind,
      onSelected: (value) => setState(() => _kind = value),
    );
    return Scaffold(
      appBar: AppBar(title: Text(l10n.newEntry)),
      body: SafeArea(
        child: kind == null
            ? _GlucoseForm(header: header)
            : LogForm(key: ValueKey(kind), kind: kind, header: header),
      ),
    );
  }
}

class _GlucoseForm extends StatefulWidget {
  const _GlucoseForm({required this.header});

  final Widget header;

  @override
  State<_GlucoseForm> createState() => _GlucoseFormState();
}

class _GlucoseFormState extends State<_GlucoseForm> {
  final _value = TextEditingController();
  final _context = <ReadingContext>{};
  ReadingTag? _tag;
  DateTime? _at;
  String? _error;
  bool _busy = false;

  @override
  void dispose() {
    _value.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    final profile = AppScope.of(context).session.profile;
    final unit = profile?.unit ?? GlucoseUnit.mmol;
    final check = checkInput(_value.text, unit);
    setState(() => _error = null);

    switch (check.problem) {
      case null:
        await _save(check.mmol!, unit);
      case InputProblem.notANumber:
        setState(() => _error = l10n.enterNumber);
      case InputProblem.outOfRange:
        setState(() => _error = l10n.unusualText);
      case InputProblem.wrongUnit || InputProblem.confirmUnit:
        final chosen = await _askUnit(unit);
        if (chosen == null || !mounted) return;
        // Checked again in the chosen unit. A value that is impossible there
        // is still not saved.
        final checked = checkInput(_value.text, chosen);
        if (checked.mmol == null) {
          setState(() => _error = l10n.unusualText);
        } else {
          await _save(checked.mmol!, chosen);
        }
    }
  }

  Future<GlucoseUnit?> _askUnit(GlucoseUnit current) {
    final l10n = AppLocalizations.of(context);
    final other = current == GlucoseUnit.mmol
        ? GlucoseUnit.mgDl
        : GlucoseUnit.mmol;
    return showDialog<GlucoseUnit>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(l10n.unusualTitle),
        content: Text(
          l10n.wrongUnitQuestion(
            value: _value.text.trim(),
            other: other.apiValue,
            current: current.apiValue,
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: Text(l10n.editValue),
          ),
          for (final unit in GlucoseUnit.values)
            TextButton(
              onPressed: () => Navigator.of(context).pop(unit),
              child: Text(unit.apiValue),
            ),
        ],
      ),
    );
  }

  Future<void> _save(double mmol, GlucoseUnit unit) async {
    final l10n = AppLocalizations.of(context);
    final scope = AppScope.of(context);
    final messenger = ScaffoldMessenger.of(context);
    final navigator = Navigator.of(context);
    final limits = scope.session.profile?.thresholds ?? const Thresholds();
    final reading = GlucoseReading.create(
      mmol: mmol,
      measuredAt: _at ?? DateTime.now(),
      tag: _tag,
      context: {..._context},
    );
    final level = classify(reading.mmol, limits);

    if (level == GlucoseLevel.urgentLow) {
      // Help comes first: the screen opens without waiting for the storage or
      // the network. If saving fails, the user is told about it.
      unawaited(
        scope.readings.add(reading).catchError((Object _) {
          messenger.showSnackBar(SnackBar(content: Text(l10n.saveFailed)));
        }),
      );
      unawaited(
        navigator.pushReplacement(
          MaterialPageRoute<void>(
            builder: (_) => EmergencyScreen(mmol: reading.mmol, unit: unit),
          ),
        ),
      );
      return;
    }

    setState(() => _busy = true);
    try {
      await scope.readings.add(reading);
    } catch (_) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = l10n.saveFailed;
        });
      }
      return;
    }
    if (!mounted) return;
    setState(() => _busy = false);
    await showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('${unit.format(reading.mmol)} ${unit.apiValue}'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            LevelBadge(level),
            const SizedBox(height: 12),
            Text(_advice(l10n, level)),
            const SizedBox(height: 12),
            Text(l10n.valueSaved),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: Text(l10n.done),
          ),
        ],
      ),
    );
    if (mounted) navigator.pop();
  }

  String _advice(AppLocalizations l10n, GlucoseLevel level) => switch (level) {
    GlucoseLevel.urgentLow || GlucoseLevel.low => l10n.adviceLow,
    GlucoseLevel.inRange => l10n.adviceInRange,
    GlucoseLevel.high => l10n.adviceHigh,
    GlucoseLevel.veryHigh => l10n.adviceVeryHigh,
  };

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final unit =
        AppScope.of(context).session.profile?.unit ?? GlucoseUnit.mmol;
    return EntryForm(
      busy: _busy,
      onSave: _submit,
      children: [
        widget.header,
        const SizedBox(height: 16),
        AppCard(
          child: TextField(
            controller: _value,
            autofocus: true,
            textAlign: TextAlign.center,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [
              // Up to three digits and one decimal, as on meters.
              TextInputFormatter.withFunction(
                (oldValue, newValue) =>
                    RegExp(r'^\d{0,3}([.,]\d?)?$').hasMatch(newValue.text)
                    ? newValue
                    : oldValue,
              ),
            ],
            style: const TextStyle(fontSize: 44, fontWeight: FontWeight.w800),
            decoration: InputDecoration(
              filled: false,
              border: InputBorder.none,
              enabledBorder: InputBorder.none,
              hintText: '0',
              labelText: '${l10n.glucoseFromMeter}, ${unit.apiValue}',
              floatingLabelBehavior: FloatingLabelBehavior.always,
              errorText: _error,
              errorMaxLines: 4,
            ),
          ),
        ),
        const SizedBox(height: 16),
        SectionTitle(l10n.whenMeasured),
        ChoiceRow<ReadingTag>(
          options: {
            for (final tag in ReadingTag.values) tag: tagLabel(l10n, tag),
          },
          selected: _tag,
          onSelected: (tag) => setState(() => _tag = tag),
        ),
        const SizedBox(height: 16),
        SectionTitle(l10n.time),
        WhenField(
          value: _at,
          onChanged: (value) => setState(() => _at = value),
        ),
        const SizedBox(height: 16),
        SectionTitle(l10n.optionalField(name: l10n.contextTitle)),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: [
            for (final item in ReadingContext.values)
              FilterChip(
                label: Text(contextLabel(l10n, item)),
                selected: _context.contains(item),
                onSelected: (selected) => setState(
                  () => selected ? _context.add(item) : _context.remove(item),
                ),
              ),
          ],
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
