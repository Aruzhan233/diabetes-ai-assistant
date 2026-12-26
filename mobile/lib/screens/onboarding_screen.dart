import 'package:flutter/material.dart';

import '../domain/glucose.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';

/// Diabetes type, treatment, units and language (FR-01). It is shown until the
/// profile is complete, so closing the app in the middle loses nothing.
class OnboardingScreen extends StatefulWidget {
  const OnboardingScreen({super.key});

  @override
  State<OnboardingScreen> createState() => _OnboardingScreenState();
}

class _OnboardingScreenState extends State<OnboardingScreen> {
  String? _type;
  String? _treatment;
  GlucoseUnit _unit = GlucoseUnit.mmol;
  DateTime? _birthDate;
  bool _busy = false;

  Future<void> _pickBirthDate() async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: _birthDate ?? DateTime(now.year - 14, now.month),
      firstDate: DateTime(1920),
      lastDate: now,
      initialDatePickerMode: DatePickerMode.year,
    );
    if (picked != null && mounted) setState(() => _birthDate = picked);
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    if (_type == null || _treatment == null) {
      showMessage(context, l10n.chooseAll);
      return;
    }
    final session = AppScope.of(context).session;
    setState(() => _busy = true);
    try {
      await session.updateProfile({
        'diabetes_type': _type,
        'treatment_type': _treatment,
        'units': _unit.apiValue,
        'language': session.language,
        if (_birthDate != null)
          'date_of_birth': _birthDate!.toIso8601String().substring(0, 10),
      });
    } catch (error) {
      if (mounted) showMessage(context, errorText(l10n, error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final session = AppScope.of(context).session;
    final birthDate = _birthDate;
    const gap = SizedBox(height: 20);
    return Scaffold(
      appBar: AppBar(
        title: Text(l10n.onboardingTitle),
        actions: [
          IconButton(
            tooltip: l10n.signOut,
            onPressed: session.signOut,
            icon: const Icon(Icons.logout),
          ),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            Text(l10n.onboardingSubtitle),
            gap,
            SectionTitle(l10n.language),
            const LanguageChoice(),
            gap,
            SectionTitle(l10n.diabetesType),
            ChoiceRow<String>(
              options: {'1': l10n.type1, '2': l10n.type2},
              selected: _type,
              onSelected: (value) => setState(() => _type = value),
            ),
            gap,
            SectionTitle(l10n.treatment),
            ChoiceRow<String>(
              options: {
                'insulin': l10n.treatmentInsulin,
                'tablets': l10n.treatmentTablets,
              },
              selected: _treatment,
              onSelected: (value) => setState(() => _treatment = value),
            ),
            gap,
            SectionTitle(l10n.units),
            ChoiceRow<GlucoseUnit>(
              options: {
                for (final unit in GlucoseUnit.values) unit: unit.apiValue,
              },
              selected: _unit,
              onSelected: (value) => setState(() => _unit = value),
            ),
            gap,
            SectionTitle(l10n.birthDate),
            OutlinedButton(
              onPressed: _pickBirthDate,
              child: Text(
                birthDate == null
                    ? l10n.choose
                    : MaterialLocalizations.of(
                        context,
                      ).formatCompactDate(birthDate),
              ),
            ),
            const SizedBox(height: 6),
            Text(l10n.birthDateHint, style: const TextStyle(fontSize: 12)),
            gap,
            BusyButton(
              label: l10n.continueAction,
              busy: _busy,
              onPressed: _submit,
            ),
          ],
        ),
      ),
    );
  }
}
