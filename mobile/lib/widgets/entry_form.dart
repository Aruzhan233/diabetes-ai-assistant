import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../l10n/app_localizations.dart';
import 'common.dart';

/// Scrollable fields with the save button always visible at the bottom.
class EntryForm extends StatelessWidget {
  const EntryForm({
    super.key,
    required this.children,
    required this.busy,
    required this.onSave,
  });

  final List<Widget> children;
  final bool busy;
  final VoidCallback onSave;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      Expanded(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
          children: children,
        ),
      ),
      Padding(
        padding: const EdgeInsets.fromLTRB(20, 8, 20, 16),
        child: BusyButton(
          label: AppLocalizations.of(context).saveReading,
          busy: busy,
          onPressed: onSave,
        ),
      ),
    ],
  );
}

/// Date and time of an entry. Null means "now"; the future cannot be chosen.
class WhenField extends StatelessWidget {
  const WhenField({super.key, required this.value, required this.onChanged});

  final DateTime? value;
  final ValueChanged<DateTime?> onChanged;

  Future<void> _pick(BuildContext context) async {
    final now = DateTime.now();
    final initial = value ?? now;
    final date = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: now.subtract(const Duration(days: 365)),
      lastDate: now,
    );
    if (date == null || !context.mounted) return;
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(initial),
    );
    if (time == null) return;
    final picked = DateTime(
      date.year,
      date.month,
      date.day,
      time.hour,
      time.minute,
    );
    onChanged(picked.isAfter(DateTime.now()) ? null : picked);
  }

  @override
  Widget build(BuildContext context) {
    final value = this.value;
    return OutlinedButton.icon(
      onPressed: () => _pick(context),
      icon: const Icon(Icons.schedule, color: AppColors.primary),
      label: Text(
        value == null
            ? AppLocalizations.of(context).now
            : formatDateTime(context, value),
      ),
    );
  }
}
