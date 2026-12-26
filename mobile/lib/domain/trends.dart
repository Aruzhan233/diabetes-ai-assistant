import 'glucose.dart';
import 'models.dart';

/// Numbers for the trends screen (FR-16), calculated only from real readings.
class TrendSummary {
  const TrendSummary({
    required this.count,
    required this.average,
    required this.min,
    required this.max,
    required this.inRangePercent,
    required this.averageByTag,
  });

  final int count;
  final double average;
  final double min;
  final double max;

  /// Share of readings in range. It is not "time in range": a meter gives only
  /// a few points a day.
  final int inRangePercent;
  final Map<ReadingTag, ({int count, double average})> averageByTag;
}

/// Returns null when there are no readings.
TrendSummary? summarize(Iterable<GlucoseReading> readings, Thresholds limits) {
  final values = [for (final r in readings) r.mmol];
  if (values.isEmpty) return null;

  final byTag = <ReadingTag, List<double>>{};
  var inRange = 0;
  for (final reading in readings) {
    if (classify(reading.mmol, limits) == GlucoseLevel.inRange) inRange++;
    final tag = reading.tag;
    if (tag != null) (byTag[tag] ??= []).add(reading.mmol);
  }
  return TrendSummary(
    count: values.length,
    average: _average(values),
    min: values.reduce((a, b) => a < b ? a : b),
    max: values.reduce((a, b) => a > b ? a : b),
    inRangePercent: (inRange * 100 / values.length).round(),
    averageByTag: {
      for (final tag in ReadingTag.values)
        if (byTag[tag] case final list?)
          tag: (count: list.length, average: _average(list)),
    },
  );
}

double _average(List<double> values) =>
    values.reduce((a, b) => a + b) / values.length;
