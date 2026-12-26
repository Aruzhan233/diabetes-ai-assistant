import 'package:flutter/material.dart';

/// Colours from the UX prototype (docs/ux_prototype.md).
abstract final class AppColors {
  static const background = Color(0xFFF3F5F4);
  static const text = Color(0xFF17212B);
  static const muted = Color(0xFF4A5763);
  static const primary = Color(0xFF1D4E89);

  static const okText = Color(0xFF0B5D57);
  static const okBackground = Color(0xFFDDF1EE);
  static const warningText = Color(0xFF7A3E00);
  static const warningBackground = Color(0xFFFBE2BF);
  static const danger = Color(0xFF8E1B12);
  static const emergency = Color(0xFF7A160E);
  static const neutralBackground = Color(0xFFE3E9EE);
}

ThemeData buildTheme() {
  const buttonSize = Size.fromHeight(52);
  final shape = RoundedRectangleBorder(borderRadius: BorderRadius.circular(16));
  const label = TextStyle(fontSize: 16, fontWeight: FontWeight.w700);
  return ThemeData(
    colorScheme: ColorScheme.fromSeed(
      seedColor: AppColors.primary,
      primary: AppColors.primary,
      error: AppColors.danger,
    ),
    scaffoldBackgroundColor: AppColors.background,
    appBarTheme: const AppBarTheme(
      backgroundColor: AppColors.background,
      foregroundColor: AppColors.text,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: buttonSize,
        shape: shape,
        textStyle: label,
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        minimumSize: buttonSize,
        shape: shape,
        textStyle: label,
      ),
    ),
  );
}
