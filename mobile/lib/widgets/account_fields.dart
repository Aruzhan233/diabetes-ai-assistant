import 'dart:convert';

import 'package:flutter/material.dart';

import '../l10n/app_localizations.dart';

class EmailField extends StatelessWidget {
  const EmailField(this.controller, {super.key});

  final TextEditingController controller;

  static final _pattern = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return TextFormField(
      controller: controller,
      keyboardType: TextInputType.emailAddress,
      autocorrect: false,
      autofillHints: const [AutofillHints.email],
      decoration: InputDecoration(
        labelText: l10n.email,
        border: const OutlineInputBorder(),
      ),
      validator: (value) =>
          _pattern.hasMatch((value ?? '').trim()) ? null : l10n.emailInvalid,
    );
  }
}

class PasswordField extends StatelessWidget {
  const PasswordField(this.controller, {super.key, this.isNew = false});

  final TextEditingController controller;
  final bool isNew;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return TextFormField(
      controller: controller,
      obscureText: true,
      autofillHints: [
        isNew ? AutofillHints.newPassword : AutofillHints.password,
      ],
      decoration: InputDecoration(
        labelText: l10n.password,
        border: const OutlineInputBorder(),
      ),
      // Same limits as the backend: 8 characters and 72 bytes (bcrypt).
      validator: (value) {
        final password = value ?? '';
        if (password.length < 8) return l10n.passwordShort;
        if (utf8.encode(password).length > 72) return l10n.passwordLong;
        return null;
      },
    );
  }
}
