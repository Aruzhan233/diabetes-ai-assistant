import 'package:cross_file/cross_file.dart'; // ignore: unnecessary_import
import 'package:flutter/material.dart';
import 'package:share_plus/share_plus.dart';

import '../core/api_client.dart';
import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/models.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../state/session_controller.dart';
import '../widgets/common.dart';
import 'sharing_screen.dart';

class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final session = AppScope.of(context).session;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.tabProfile)),
      body: SafeArea(
        child: ListenableBuilder(
          listenable: session,
          builder: (context, _) {
            final profile = session.profile;
            // Null for a moment while the user is signing out.
            if (profile == null) return const SizedBox.shrink();
            return ListView(
              padding: const EdgeInsets.all(20),
              children: [
                Text(
                  session.user?.email ?? '',
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 14),
                Card(
                  elevation: 0,
                  color: Colors.white,
                  margin: EdgeInsets.zero,
                  child: Column(
                    children: [
                      ListTile(
                        leading: const Icon(
                          Icons.group_outlined,
                          color: AppColors.primary,
                        ),
                        title: Text(l10n.sharingTitle),
                        trailing: const Icon(Icons.chevron_right),
                        onTap: () => Navigator.of(context).push(
                          MaterialPageRoute<void>(
                            builder: (_) => const SharingScreen(),
                          ),
                        ),
                      ),
                      ListTile(
                        leading: const Icon(
                          Icons.phone_outlined,
                          color: AppColors.primary,
                        ),
                        title: Text(l10n.emergencyContact),
                        subtitle: Text(
                          session.emergencyPhone ?? l10n.notSet,
                        ),
                        trailing: const Icon(Icons.chevron_right),
                        onTap: () => showDialog<void>(
                          context: context,
                          builder: (_) => _PhoneDialog(session),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 20),
                SectionTitle(l10n.language),
                const LanguageChoice(),
                const SizedBox(height: 20),
                _GlucoseSettings(profile),
                const SizedBox(height: 20),
                const _AccountActions(),
                const SizedBox(height: 20),
                Text(
                  l10n.researchNotice,
                  style: const TextStyle(fontSize: 12, color: AppColors.muted),
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

class _GlucoseSettings extends StatefulWidget {
  const _GlucoseSettings(this.profile);

  final PatientProfile profile;

  @override
  State<_GlucoseSettings> createState() => _GlucoseSettingsState();
}

class _GlucoseSettingsState extends State<_GlucoseSettings> {
  late GlucoseUnit _unit = widget.profile.unit;
  late double _low = widget.profile.thresholds.low;
  late double _high = widget.profile.thresholds.high;
  late bool _quiet = widget.profile.quietHours != null;
  late TimeOfDay _start = _parse(widget.profile.quietHours?.start, 22);
  late TimeOfDay _end = _parse(widget.profile.quietHours?.end, 7);
  bool _busy = false;

  static TimeOfDay _parse(String? text, int fallbackHour) {
    final parts = (text ?? '').split(':');
    final hour = int.tryParse(parts.first);
    final minute = parts.length > 1 ? int.tryParse(parts[1]) : null;
    if (hour == null || minute == null || hour > 23 || minute > 59) {
      return TimeOfDay(hour: fallbackHour, minute: 0);
    }
    return TimeOfDay(hour: hour, minute: minute);
  }

  static String _format(TimeOfDay time) =>
      '${time.hour.toString().padLeft(2, '0')}:'
      '${time.minute.toString().padLeft(2, '0')}';

  Future<void> _pick({required bool start}) async {
    final picked = await showTimePicker(
      context: context,
      initialTime: start ? _start : _end,
    );
    if (picked == null || !mounted) return;
    setState(() {
      if (start) {
        _start = picked;
      } else {
        _end = picked;
      }
    });
  }

  Future<void> _save() async {
    final l10n = AppLocalizations.of(context);
    final session = AppScope.of(context).session;
    setState(() => _busy = true);
    try {
      await session.updateProfile({
        'units': _unit.apiValue,
        'thresholds': Thresholds(low: _low, high: _high).toJson(),
        'quiet_hours': _quiet
            ? {'start': _format(_start), 'end': _format(_end)}
            : null,
      });
      if (mounted) showMessage(context, l10n.saved);
    } catch (error) {
      if (mounted) showMessage(context, errorText(l10n, error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _limit({
    required String label,
    required double value,
    required double min,
    required double max,
    required ValueChanged<double> onChanged,
  }) {
    final text = '${_unit.format(value)} ${_unit.apiValue}';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('$label: $text'),
        Slider(
          value: value,
          min: min,
          max: max,
          divisions: ((max - min) * 10).round(),
          semanticFormatterCallback: (v) =>
              '${_unit.format(v)} ${_unit.apiValue}',
          onChanged: onChanged,
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionTitle(l10n.units),
          ChoiceRow<GlucoseUnit>(
            options: {
              for (final unit in GlucoseUnit.values) unit: unit.apiValue,
            },
            selected: _unit,
            onSelected: (unit) => setState(() => _unit = unit),
          ),
          const SizedBox(height: 18),
          SectionTitle(l10n.thresholds),
          _limit(
            label: l10n.thresholdLow,
            value: _low,
            min: Thresholds.lowMin,
            max: Thresholds.lowMax,
            onChanged: (value) => setState(() => _low = value),
          ),
          _limit(
            label: l10n.thresholdHigh,
            value: _high,
            min: Thresholds.highMin,
            max: Thresholds.highMax,
            onChanged: (value) => setState(() => _high = value),
          ),
          Text(
            l10n.thresholdsHint(
              value: _unit.format(urgentLowMmol),
              unit: _unit.apiValue,
            ),
            style: const TextStyle(fontSize: 12, color: AppColors.muted),
          ),
          const SizedBox(height: 10),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(l10n.quietHours),
            subtitle: Text(l10n.quietHoursHint),
            value: _quiet,
            onChanged: (value) => setState(() => _quiet = value),
          ),
          if (_quiet)
            Wrap(
              spacing: 8,
              children: [
                TextButton(
                  onPressed: () => _pick(start: true),
                  child: Text('${l10n.from}: ${_format(_start)}'),
                ),
                TextButton(
                  onPressed: () => _pick(start: false),
                  child: Text('${l10n.to}: ${_format(_end)}'),
                ),
              ],
            ),
          const SizedBox(height: 14),
          BusyButton(label: l10n.save, busy: _busy, onPressed: _save),
        ],
      ),
    );
  }
}

class _AccountActions extends StatefulWidget {
  const _AccountActions();

  @override
  State<_AccountActions> createState() => _AccountActionsState();
}

class _AccountActionsState extends State<_AccountActions> {
  bool _exporting = false;

  Future<void> _export() async {
    final l10n = AppLocalizations.of(context);
    final session = AppScope.of(context).session;
    // The iPad needs the place on the screen where the share sheet opens.
    final box = context.findRenderObject()! as RenderBox;
    final origin = box.localToGlobal(Offset.zero) & box.size;
    setState(() => _exporting = true);
    try {
      final bytes = await session.api.exportData();
      await SharePlus.instance.share(
        ShareParams(
          files: [XFile.fromData(bytes, mimeType: 'application/json')],
          fileNameOverrides: ['diados-data.json'],
          sharePositionOrigin: origin,
        ),
      );
    } catch (error) {
      if (mounted) showMessage(context, errorText(l10n, error));
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  Future<void> _signOut() async {
    final l10n = AppLocalizations.of(context);
    final scope = AppScope.of(context);
    final navigator = Navigator.of(context);
    final pending = scope.readings.pendingCount;
    if (pending > 0) {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          content: Text(l10n.signOutPending(count: '$pending')),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(context).pop(false),
              child: Text(l10n.cancel),
            ),
            TextButton(
              onPressed: () => Navigator.of(context).pop(true),
              child: Text(l10n.signOut),
            ),
          ],
        ),
      );
      if (confirmed != true) return;
    }
    navigator.popUntil((route) => route.isFirst);
    await scope.session.signOut();
  }

  Future<void> _delete() async {
    final scope = AppScope.of(context);
    final navigator = Navigator.of(context);
    final deleted = await showDialog<bool>(
      context: context,
      builder: (_) => _DeleteDialog(scope.session.api),
    );
    if (deleted != true) return;
    await scope.readings.clearLocal();
    await scope.session.setEmergencyPhone(null);
    navigator.popUntil((route) => route.isFirst);
    await scope.session.signOut();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionTitle(l10n.myData),
          OutlinedButton(
            onPressed: _exporting ? null : _export,
            child: Text(l10n.exportData),
          ),
          const SizedBox(height: 10),
          OutlinedButton(onPressed: _signOut, child: Text(l10n.signOut)),
          const SizedBox(height: 10),
          Center(
            child: TextButton(
              style: TextButton.styleFrom(foregroundColor: AppColors.danger),
              onPressed: _delete,
              child: Text(l10n.deleteAccount),
            ),
          ),
        ],
      ),
    );
  }
}

/// Phone number of a close person for the emergency screen.
class _PhoneDialog extends StatefulWidget {
  const _PhoneDialog(this.session);

  final SessionController session;

  @override
  State<_PhoneDialog> createState() => _PhoneDialogState();
}

class _PhoneDialogState extends State<_PhoneDialog> {
  late final _phone = TextEditingController(
    text: widget.session.emergencyPhone,
  );
  String? _error;

  @override
  void dispose() {
    _phone.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final l10n = AppLocalizations.of(context);
    final number = _phone.text.replaceAll(RegExp(r'[\s()-]'), '');
    if (number.isNotEmpty && !RegExp(r'^\+?\d{5,15}$').hasMatch(number)) {
      setState(() => _error = l10n.phoneInvalid);
      return;
    }
    await widget.session.setEmergencyPhone(number.isEmpty ? null : number);
    if (mounted) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AlertDialog(
      scrollable: true,
      title: Text(l10n.emergencyContact),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(l10n.emergencyContactHint),
          const SizedBox(height: 14),
          TextField(
            controller: _phone,
            keyboardType: TextInputType.phone,
            decoration: InputDecoration(
              hintText: '+7',
              errorText: _error,
              errorMaxLines: 2,
            ),
          ),
        ],
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(l10n.cancel),
        ),
        TextButton(onPressed: _save, child: Text(l10n.save)),
      ],
    );
  }
}

class _DeleteDialog extends StatefulWidget {
  const _DeleteDialog(this.api);

  final ApiClient api;

  @override
  State<_DeleteDialog> createState() => _DeleteDialogState();
}

class _DeleteDialogState extends State<_DeleteDialog> {
  final _password = TextEditingController();
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    if (_password.text.isEmpty) {
      setState(() => _error = l10n.enterPassword);
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.deleteAccount(_password.text);
      if (mounted) Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error is ApiException && error.status == 403
            ? l10n.wrongPassword
            : errorText(l10n, error);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return PopScope(
      // The result of a running request must not be lost.
      canPop: !_busy,
      child: AlertDialog(
        scrollable: true,
        title: Text(l10n.deleteAccount),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(l10n.deleteWarning),
            const SizedBox(height: 14),
            TextField(
              controller: _password,
              obscureText: true,
              decoration: InputDecoration(
                labelText: l10n.enterPassword,
                errorText: _error,
                errorMaxLines: 3,
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: _busy ? null : () => Navigator.of(context).pop(),
            child: Text(l10n.cancel),
          ),
          TextButton(
            style: TextButton.styleFrom(foregroundColor: AppColors.danger),
            onPressed: _busy ? null : _submit,
            child: Text(l10n.deleteAccount),
          ),
        ],
      ),
    );
  }
}
