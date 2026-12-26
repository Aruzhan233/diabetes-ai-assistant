import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/theme.dart';
import '../l10n/app_localizations.dart';
import '../state/app_scope.dart';
import '../widgets/account_fields.dart';
import '../widgets/common.dart';
import '../widgets/drop_logo.dart';
import 'register_screen.dart';

/// First screen for a signed-out user. With [email] it is opened on top of the
/// app to sign in again after the token has expired.
class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, this.email});

  final String? email;

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _form = GlobalKey<FormState>();
  late final _email = TextEditingController(text: widget.email);
  final _password = TextEditingController();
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
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await session.signIn(_email.text.trim(), _password.text);
      if (navigator.mounted) navigator.popUntil((route) => route.isFirst);
    } catch (error) {
      if (!mounted) return;
      final l10n = AppLocalizations.of(context);
      setState(() {
        _error = error is ApiException && error.status == 401
            ? l10n.wrongCredentials
            : errorText(l10n, error);
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final signInAgain = widget.email != null;
    return Scaffold(
      appBar: AppBar(title: Text(signInAgain ? l10n.loginTitle : 'DiaDos')),
      body: SafeArea(
        child: Form(
          key: _form,
          child: ListView(
            padding: const EdgeInsets.all(20),
            children: [
              if (!signInAgain) ...[
                const LanguageChoice(),
                const SizedBox(height: 20),
              ],
              const Center(child: DropLogo(size: 84)),
              const SizedBox(height: 14),
              Text(
                l10n.loginSubtitle,
                textAlign: TextAlign.center,
                style: Theme.of(context).textTheme.titleLarge,
              ),
              const SizedBox(height: 20),
              EmailField(_email),
              const SizedBox(height: 14),
              PasswordField(_password),
              if (_error != null) ...[
                const SizedBox(height: 14),
                Text(_error!, style: const TextStyle(color: AppColors.danger)),
              ],
              const SizedBox(height: 20),
              BusyButton(label: l10n.signIn, busy: _busy, onPressed: _submit),
              if (!signInAgain)
                TextButton(
                  onPressed: _busy
                      ? null
                      : () => Navigator.of(context).push(
                          MaterialPageRoute<void>(
                            builder: (_) => const RegisterScreen(),
                          ),
                        ),
                  child: Text(l10n.noAccount),
                ),
              const SizedBox(height: 20),
              Text(
                l10n.researchNotice,
                textAlign: TextAlign.center,
                style: const TextStyle(fontSize: 12, color: AppColors.muted),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
