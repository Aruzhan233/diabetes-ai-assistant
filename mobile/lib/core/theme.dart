import 'package:flutter/material.dart';

/// Colours from the team design (December 2026).
abstract final class AppColors {
  static const background = Color(0xFFF5F3FE);
  static const text = Color(0xFF1E1B3A);
  static const muted = Color(0xFF5F5B7A);
  static const border = Color(0xFFE4E0F7);
  static const primary = Color(0xFF6656D9);
  static const primaryLight = Color(0xFFE6E1FB);
  static const primarySoft = Color(0xFFA99DF0);

  static const okText = Color(0xFF14693A);
  static const okBackground = Color(0xFFDDF7E5);
  static const warningText = Color(0xFF7A4300);
  static const warningBackground = Color(0xFFFFEBC8);
  static const danger = Color(0xFFC0263A);
  static const dangerBackground = Color(0xFFFFE3E6);
  static const dangerText = Color(0xFF7A1020);
}

ThemeData buildTheme() {
  const buttonSize = Size.fromHeight(52);
  final shape = RoundedRectangleBorder(borderRadius: BorderRadius.circular(18));
  const label = TextStyle(fontSize: 16, fontWeight: FontWeight.w700);
  OutlineInputBorder inputBorder(Color color) => OutlineInputBorder(
    borderRadius: BorderRadius.circular(16),
    borderSide: BorderSide(color: color),
  );
  return ThemeData(
    colorScheme: ColorScheme.fromSeed(
      seedColor: AppColors.primary,
      primary: AppColors.primary,
      onSurface: AppColors.text,
      error: AppColors.danger,
    ),
    scaffoldBackgroundColor: AppColors.background,
    appBarTheme: const AppBarTheme(
      backgroundColor: AppColors.background,
      foregroundColor: AppColors.text,
      centerTitle: true,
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
        backgroundColor: Colors.white,
        side: const BorderSide(color: AppColors.border),
      ),
    ),
    chipTheme: const ChipThemeData(
      backgroundColor: Colors.white,
      selectedColor: AppColors.primaryLight,
      side: BorderSide(color: AppColors.border),
    ),
    navigationBarTheme: const NavigationBarThemeData(
      backgroundColor: Colors.white,
      indicatorColor: AppColors.primaryLight,
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Colors.white,
      border: inputBorder(AppColors.border),
      enabledBorder: inputBorder(AppColors.border),
    ),
  );
}
