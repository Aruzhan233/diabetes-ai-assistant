/// Glucose rules that must work without the server: units, input checks and
/// classification (FR-04, FR-07; verification plan 2.3).
library;

const double mgDlPerMmol = 18.0182;

/// Range that glucose meters can show, in mmol/L (same limits as the backend).
const double minMeterMmol = 1.1;
const double maxMeterMmol = 33.3;

/// Fixed safety limit. Personal thresholds never change it.
const double urgentLowMmol = 3.0;
const double veryHighMmol = 13.9;

enum GlucoseUnit {
  mmol('mmol/L'),
  mgDl('mg/dL');

  const GlucoseUnit(this.apiValue);

  final String apiValue;

  static GlucoseUnit fromApi(Object? value) =>
      value == mgDl.apiValue ? mgDl : mmol;

  double toMmol(double value) => this == mmol ? value : value / mgDlPerMmol;

  /// Value as the user's meter shows it: "6.4" or "115".
  String format(double mmolValue) => this == mmol
      ? mmolValue.toStringAsFixed(1)
      : (mmolValue * mgDlPerMmol).round().toString();
}

enum GlucoseLevel { urgentLow, low, inRange, high, veryHigh }

/// Personal limits, always kept in mmol/L.
class Thresholds {
  const Thresholds({this.low = 3.9, this.high = 10.0});

  /// Allowed limits for the settings screen. A lower limit below 3.9 would
  /// hide level 1 lows, so it can only be raised.
  static const double lowMin = 3.9;
  static const double lowMax = 6.0;
  static const double highMin = 7.0;
  static const double highMax = 13.9;

  final double low;
  final double high;

  factory Thresholds.fromJson(Map<String, dynamic>? json) {
    double read(String key, double fallback, double min, double max) {
      final raw = json?[key];
      if (raw is! num) return fallback;
      var value = raw.toDouble();
      // The API does not name the unit. No limit in mmol/L is above 33.3, so
      // a larger number (for example 70) can only be mg/dL.
      if (value > maxMeterMmol) value /= mgDlPerMmol;
      return _oneDecimal(value).clamp(min, max).toDouble();
    }

    return Thresholds(
      low: read('low', 3.9, lowMin, lowMax),
      high: read('high', 10.0, highMin, highMax),
    );
  }

  Map<String, double> toJson() => {
    'low': _oneDecimal(low),
    'high': _oneDecimal(high),
  };
}

double _oneDecimal(double value) => (value * 10).round() / 10;

/// Meters show one decimal in mmol/L, so the value is compared with that
/// precision. This keeps 54 and 70 mg/dL on the same side as 3.0 and 3.9.
GlucoseLevel classify(double mmol, [Thresholds limits = const Thresholds()]) {
  final value = _oneDecimal(mmol);
  if (value < urgentLowMmol) return GlucoseLevel.urgentLow;
  if (value < limits.low) return GlucoseLevel.low;
  if (value > veryHighMmol) return GlucoseLevel.veryHigh;
  if (value > limits.high) return GlucoseLevel.high;
  return GlucoseLevel.inRange;
}

enum InputProblem {
  /// Empty or not a number.
  notANumber,

  /// No meter shows this value.
  outOfRange,

  /// Impossible in the selected unit, but plausible in the other one.
  wrongUnit,

  /// Possible in mg/dL, but it may be a value in mmol/L.
  confirmUnit,
}

class InputCheck {
  const InputCheck({this.mmol, this.problem});

  /// Set when the value can be used (after confirmation for [confirmUnit]).
  final double? mmol;
  final InputProblem? problem;
}

/// Checks what the user typed. Nothing is saved while [InputCheck.problem] is
/// set, so an implausible value never reaches the diary silently.
InputCheck checkInput(String text, GlucoseUnit unit) {
  final value = double.tryParse(text.trim().replaceAll(',', '.'));
  if (value == null || !value.isFinite) {
    return const InputCheck(problem: InputProblem.notANumber);
  }
  final mmol = unit.toMmol(value);
  if (_isMeterValue(mmol)) {
    final maybeMmol = unit == GlucoseUnit.mgDl && value <= maxMeterMmol;
    return InputCheck(
      mmol: mmol,
      problem: maybeMmol ? InputProblem.confirmUnit : null,
    );
  }
  final other = unit == GlucoseUnit.mmol ? GlucoseUnit.mgDl : GlucoseUnit.mmol;
  return InputCheck(
    problem: _isMeterValue(other.toMmol(value))
        ? InputProblem.wrongUnit
        : InputProblem.outOfRange,
  );
}

bool _isMeterValue(double mmol) {
  // Two decimals, as stored by the backend: 600 mg/dL is 33.30 mmol/L.
  final value = (mmol * 100).round() / 100;
  return value >= minMeterMmol && value <= maxMeterMmol;
}
