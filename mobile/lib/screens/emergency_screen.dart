import 'dart:async';

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import 'add_reading_screen.dart';

/// Critical low (< 3.0 mmol/L). Works without internet (FR-07).
///
/// The wording has to be reviewed by a doctor before real use.
class EmergencyScreen extends StatefulWidget {
  const EmergencyScreen({super.key, required this.mmol, required this.unit});

  final double mmol;
  final GlucoseUnit unit;

  @override
  State<EmergencyScreen> createState() => _EmergencyScreenState();
}

class _EmergencyScreenState extends State<EmergencyScreen> {
  static const _recheckAfter = Duration(minutes: 15);

  DateTime? _recheckAt;
  Timer? _ticker;

  @override
  void dispose() {
    _ticker?.cancel();
    super.dispose();
  }

  void _startTimer() {
    _ticker?.cancel();
    setState(() => _recheckAt = DateTime.now().add(_recheckAfter));
    // The time left is taken from the clock, so it stays right after the app
    // was in the background.
    _ticker = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!DateTime.now().isBefore(_recheckAt!)) timer.cancel();
      setState(() {});
    });
  }

  Future<void> _call(String number) async {
    var opened = false;
    try {
      opened = await launchUrl(Uri(scheme: 'tel', path: number));
    } catch (_) {
      // Handled below: the number is shown to dial by hand.
    }
    if (!opened && mounted) {
      showMessage(
        context,
        AppLocalizations.of(context).callFailed(number: number),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final phone = AppScope.of(context).session.emergencyPhone;
    const body = TextStyle(color: AppColors.dangerText, fontSize: 15);
    final bold = body.copyWith(fontWeight: FontWeight.w800);
    final outlined = OutlinedButton.styleFrom(
      foregroundColor: AppColors.dangerText,
    );
    final filled = FilledButton.styleFrom(backgroundColor: AppColors.danger);
    return Scaffold(
      backgroundColor: AppColors.dangerBackground,
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(22),
          child: Column(
            children: [
              const Icon(
                Icons.warning_rounded,
                size: 84,
                color: AppColors.danger,
              ),
              Text(
                l10n.emergencyBadge,
                textAlign: TextAlign.center,
                style: bold,
              ),
              const SizedBox(height: 6),
              Text(
                l10n.emergencyTitle,
                textAlign: TextAlign.center,
                style: bold.copyWith(fontSize: 26),
              ),
              Text(
                '${widget.unit.format(widget.mmol)} ${widget.unit.apiValue}',
                style: bold.copyWith(fontSize: 42, color: AppColors.danger),
              ),
              const SizedBox(height: 14),
              AppCard(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '1. ${l10n.emergencyStep1}',
                      style: const TextStyle(
                        fontSize: 17,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 10),
                    Text('2. ${l10n.emergencyStep2}'),
                    const SizedBox(height: 10),
                    Text('3. ${l10n.emergencyStep3}'),
                  ],
                ),
              ),
              const SizedBox(height: 14),
              _timer(l10n),
              const SizedBox(height: 14),
              Text(l10n.emergencyUnconscious, style: bold),
              const SizedBox(height: 10),
              // True until the alert engine (DIP-26) can confirm a delivery.
              Text(l10n.parentNotNotified, style: body),
              const SizedBox(height: 14),
              if (phone != null) ...[
                FilledButton.icon(
                  style: filled,
                  onPressed: () => _call(phone),
                  icon: const Icon(Icons.phone),
                  label: Text(l10n.callContact),
                ),
                const SizedBox(height: 12),
              ],
              OutlinedButton.icon(
                style: outlined,
                onPressed: () => _call('103'),
                icon: const Icon(Icons.phone),
                label: Text(l10n.call103),
              ),
              const SizedBox(height: 12),
              OutlinedButton(
                style: outlined,
                onPressed: () => Navigator.of(context).pushReplacement(
                  MaterialPageRoute<void>(
                    builder: (_) => const AddReadingScreen(),
                  ),
                ),
                child: Text(l10n.measureAgain),
              ),
              TextButton(
                style: TextButton.styleFrom(
                  foregroundColor: AppColors.dangerText,
                ),
                onPressed: () => Navigator.of(context).pop(),
                child: Text(l10n.backHome),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _timer(AppLocalizations l10n) {
    final recheckAt = _recheckAt;
    if (recheckAt == null) {
      return FilledButton(
        style: FilledButton.styleFrom(backgroundColor: AppColors.danger),
        onPressed: _startTimer,
        child: Text(l10n.startTimer, textAlign: TextAlign.center),
      );
    }
    const bold = TextStyle(
      fontSize: 20,
      fontWeight: FontWeight.w800,
      color: AppColors.dangerText,
    );
    final left = recheckAt.difference(DateTime.now()).inSeconds;
    if (left <= 0) return Text(l10n.timerDone, style: bold);
    final time = '${left ~/ 60}:${(left % 60).toString().padLeft(2, '0')}';
    return Column(
      children: [
        Text(l10n.timerRunning(time: time), style: bold),
        const SizedBox(height: 4),
        Text(l10n.timerKeepOpen, textAlign: TextAlign.center),
      ],
    );
  }
}
