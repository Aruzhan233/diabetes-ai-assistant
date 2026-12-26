import 'dart:async';

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../l10n/app_localizations.dart';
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

  Future<void> _call() async {
    var opened = false;
    try {
      opened = await launchUrl(Uri(scheme: 'tel', path: '103'));
    } catch (_) {
      // Handled below: the number is shown to dial by hand.
    }
    if (!opened && mounted) {
      showMessage(context, AppLocalizations.of(context).callFailed);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    const white = TextStyle(color: Colors.white, fontSize: 15);
    final outlined = OutlinedButton.styleFrom(
      foregroundColor: Colors.white,
      side: const BorderSide(color: Colors.white, width: 2),
    );
    return Scaffold(
      backgroundColor: AppColors.emergency,
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(22),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(Icons.warning_amber_rounded, color: Colors.white),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      l10n.emergencyBadge,
                      style: white.copyWith(fontWeight: FontWeight.w800),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 14),
              Text(
                l10n.emergencyTitle,
                style: white.copyWith(
                  fontSize: 28,
                  fontWeight: FontWeight.w800,
                ),
              ),
              Text(
                '${widget.unit.format(widget.mmol)} ${widget.unit.apiValue}',
                style: white.copyWith(
                  fontSize: 44,
                  fontWeight: FontWeight.w800,
                ),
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
              Text(
                l10n.emergencyUnconscious,
                style: white.copyWith(fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 10),
              // True until the alert engine (DIP-26) can confirm a delivery.
              Text(l10n.parentNotNotified, style: white),
              const SizedBox(height: 18),
              _timer(l10n, white),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                style: outlined,
                onPressed: _call,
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
              Center(
                child: TextButton(
                  style: TextButton.styleFrom(foregroundColor: Colors.white),
                  onPressed: () => Navigator.of(context).pop(),
                  child: Text(l10n.backHome),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _timer(AppLocalizations l10n, TextStyle white) {
    final recheckAt = _recheckAt;
    if (recheckAt == null) {
      return FilledButton(
        style: FilledButton.styleFrom(
          backgroundColor: Colors.white,
          foregroundColor: AppColors.emergency,
        ),
        onPressed: _startTimer,
        child: Text(l10n.startTimer, textAlign: TextAlign.center),
      );
    }
    final left = recheckAt.difference(DateTime.now()).inSeconds;
    final bold = white.copyWith(fontSize: 20, fontWeight: FontWeight.w800);
    if (left <= 0) return Text(l10n.timerDone, style: bold);
    final time =
        '${left ~/ 60}:${(left % 60).toString().padLeft(2, '0')}';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(l10n.timerRunning(time: time), style: bold),
        const SizedBox(height: 4),
        Text(l10n.timerKeepOpen, style: white),
      ],
    );
  }
}
