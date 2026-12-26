import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/common.dart';
import '../widgets/drop_logo.dart';

/// Shown once, before the first sign-in.
class IntroScreen extends StatefulWidget {
  const IntroScreen({super.key});

  @override
  State<IntroScreen> createState() => _IntroScreenState();
}

class _IntroScreenState extends State<IntroScreen> {
  final _pages = PageController();
  int _page = 0;

  @override
  void dispose() {
    _pages.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final session = AppScope.of(context).session;
    final pages = [
      (Icons.edit_note, l10n.introLogTitle, l10n.introLogText),
      (Icons.show_chart, l10n.introTrendsTitle, l10n.introTrendsText),
      (Icons.family_restroom, l10n.introShareTitle, l10n.introShareText),
    ];
    final last = _page == pages.length - 1;
    return Scaffold(
      body: SafeArea(
        child: Column(
          children: [
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(
                onPressed: session.finishIntro,
                child: Text(l10n.skip),
              ),
            ),
            Expanded(
              child: PageView(
                controller: _pages,
                onPageChanged: (page) => setState(() => _page = page),
                children: [
                  for (final (icon, title, text) in pages)
                    ListView(
                      padding: const EdgeInsets.all(28),
                      children: [
                        CircleAvatar(
                          radius: 76,
                          backgroundColor: AppColors.primaryLight,
                          child: Icon(icon, size: 76, color: AppColors.primary),
                        ),
                        const SizedBox(height: 28),
                        Text(
                          title,
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                            fontSize: 24,
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        const SizedBox(height: 12),
                        Text(
                          text,
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                            fontSize: 16,
                            color: AppColors.muted,
                          ),
                        ),
                      ],
                    ),
                ],
              ),
            ),
            const LanguageChoice(),
            const SizedBox(height: 12),
            Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                for (var i = 0; i < pages.length; i++)
                  Padding(
                    padding: const EdgeInsets.all(4),
                    child: CircleAvatar(
                      radius: 4,
                      backgroundColor: i == _page
                          ? AppColors.primary
                          : AppColors.primaryLight,
                    ),
                  ),
              ],
            ),
            Padding(
              padding: const EdgeInsets.all(20),
              child: FilledButton(
                onPressed: last
                    ? session.finishIntro
                    : () => _pages.nextPage(
                        duration: const Duration(milliseconds: 250),
                        curve: Curves.easeOut,
                      ),
                child: Text(last ? l10n.getStarted : l10n.next),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Shown while the saved session is being read.
class SplashScreen extends StatelessWidget {
  const SplashScreen({super.key});

  @override
  Widget build(BuildContext context) => const Scaffold(
    body: Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          DropLogo(size: 110),
          SizedBox(height: 20),
          Text(
            'DiaDos',
            style: TextStyle(fontSize: 30, fontWeight: FontWeight.w800),
          ),
          Text('Diabetes AI Assistant'),
        ],
      ),
    ),
  );
}
