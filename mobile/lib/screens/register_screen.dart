import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/theme.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/account_fields.dart';
import '../widgets/common.dart';

class RegisterScreen extends StatefulWidget {
  const RegisterScreen({super.key});

  @override
  State<RegisterScreen> createState() => _RegisterScreenState();
}

class _RegisterScreenState extends State<RegisterScreen> {
  final _form = GlobalKey<FormState>();
  final _email = TextEditingController();
  final _password = TextEditingController();
  String _role = 'patient';
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_form.currentState!.validate()) return;
    final session = AppScope.of(context).session;
    final navigator = Navigator.of(context);
    final email = _email.text.trim();
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await session.register(email, _password.text, _role);
      // Registration returns no token, so the new account signs in at once.
      await session.signIn(email, _password.text);
      if (navigator.mounted) navigator.popUntil((route) => route.isFirst);
    } catch (error) {
      if (!mounted) return;
      final l10n = AppLocalizations.of(context);
      setState(() {
        _error = error is ApiException && error.status == 409
            ? l10n.emailTaken
            : errorText(l10n, error);
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.registerTitle)),
      body: SafeArea(
        child: Form(
          key: _form,
          child: ListView(
            padding: const EdgeInsets.all(20),
            children: [
              SectionTitle(l10n.whoAreYou),
              ChoiceRow<String>(
                options: {
                  'patient': l10n.rolePatient,
                  'parent': l10n.roleParent,
                },
                selected: _role,
                onSelected: (role) => setState(() => _role = role),
              ),
              const SizedBox(height: 20),
              EmailField(_email),
              const SizedBox(height: 14),
              PasswordField(_password, isNew: true),
              if (_error != null) ...[
                const SizedBox(height: 14),
                Text(_error!, style: const TextStyle(color: AppColors.danger)),
              ],
              const SizedBox(height: 20),
              BusyButton(
                label: l10n.createAccount,
                busy: _busy,
                onPressed: _submit,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
