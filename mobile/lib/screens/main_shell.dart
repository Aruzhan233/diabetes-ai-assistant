import 'package:flutter/material.dart';

import '../l10n/app_localizations.dart';
import 'coach_screen.dart';
import 'home_screen.dart';
import 'journal_screen.dart';
import 'settings_screen.dart';
import 'trends_screen.dart';

/// Bottom navigation of the patient app.
class MainShell extends StatefulWidget {
  const MainShell({super.key});

  static const trendsTab = 2;

  @override
  State<MainShell> createState() => _MainShellState();
}

class _MainShellState extends State<MainShell> {
  int _tab = 0;

  void _open(int tab) => setState(() => _tab = tab);

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      body: switch (_tab) {
        0 => HomeScreen(onOpenTrends: () => _open(MainShell.trendsTab)),
        1 => const JournalScreen(),
        MainShell.trendsTab => const TrendsScreen(),
        3 => const CoachScreen(),
        _ => const SettingsScreen(),
      },
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: _open,
        destinations: [
          NavigationDestination(
            icon: const Icon(Icons.home_outlined),
            selectedIcon: const Icon(Icons.home),
            label: l10n.tabHome,
          ),
          NavigationDestination(
            icon: const Icon(Icons.list_alt),
            label: l10n.tabJournal,
          ),
          NavigationDestination(
            icon: const Icon(Icons.show_chart),
            label: l10n.tabTrends,
          ),
          NavigationDestination(
            icon: const Icon(Icons.chat_bubble_outline),
            label: l10n.tabCoach,
          ),
          NavigationDestination(
            icon: const Icon(Icons.person_outline),
            label: l10n.tabProfile,
          ),
        ],
      ),
    );
  }
}
