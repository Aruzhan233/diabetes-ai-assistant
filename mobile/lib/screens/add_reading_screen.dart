import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/models.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import 'emergency_screen.dart';

/// Value, "When?" and "Save" (NFR-10). Carbs, insulin, symptoms and context
/// tags are added in DIP-29.
class AddReadingScreen extends StatefulWidget {
  const AddReadingScreen({super.key});

  @override
  State<AddReadingScreen> createState() => _AddReadingScreenState();
}

class _AddReadingScreenState extends State<AddReadingScreen> {
  final _value = TextEditingController();
  ReadingTag? _tag;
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
      measuredAt: DateTime.now(),
      tag: _tag,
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
    return Scaffold(
      appBar: AppBar(title: Text(l10n.addReading)),
      body: SafeArea(
        child: Column(
          children: [
            Expanded(
              child: ListView(
                padding: const EdgeInsets.all(20),
                children: [
                  AppCard(
                    child: TextField(
                      controller: _value,
                      autofocus: true,
                      keyboardType: const TextInputType.numberWithOptions(
                        decimal: true,
                      ),
                      inputFormatters: [
                        // Up to three digits and one decimal, as on meters.
                        TextInputFormatter.withFunction(
                          (oldValue, newValue) =>
                              RegExp(
                                r'^\d{0,3}([.,]\d?)?$',
                              ).hasMatch(newValue.text)
                              ? newValue
                              : oldValue,
                        ),
                      ],
                      style: const TextStyle(
                        fontSize: 44,
                        fontWeight: FontWeight.w800,
                      ),
                      decoration: InputDecoration(
                        labelText: l10n.glucoseFromMeter,
                        floatingLabelBehavior: FloatingLabelBehavior.always,
                        suffixText: unit.apiValue,
                        errorText: _error,
                        errorMaxLines: 4,
                      ),
                    ),
                  ),
                  const SizedBox(height: 20),
                  SectionTitle(l10n.whenMeasured),
                  ChoiceRow<ReadingTag>(
                    options: {
                      for (final tag in ReadingTag.values)
                        tag: tagLabel(l10n, tag),
                    },
                    selected: _tag,
                    onSelected: (tag) => setState(() => _tag = tag),
                  ),
                  const SizedBox(height: 20),
                  Text(
                    l10n.noDoseNotice,
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.muted,
                    ),
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 8, 20, 16),
              child: BusyButton(
                label: l10n.saveReading,
                busy: _busy,
                onPressed: _submit,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
