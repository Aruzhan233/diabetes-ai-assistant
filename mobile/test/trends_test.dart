import 'package:diados/domain/glucose.dart';
import 'package:diados/domain/models.dart';
import 'package:diados/domain/trends.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  GlucoseReading reading(double mmol, [ReadingTag? tag]) =>
      GlucoseReading.create(
        mmol: mmol,
        measuredAt: DateTime(2026, 12, 26),
        tag: tag,
      );

  test('summary of a period', () {
    final summary = summarize([
      reading(3.0, ReadingTag.bedtime),
      reading(5.0, ReadingTag.bedtime),
      reading(7.0),
      reading(13.0, ReadingTag.afterMeal),
    ], const Thresholds())!;
    expect(summary.count, 4);
    expect(summary.average, 7.0);
    expect(summary.min, 3.0);
    expect(summary.max, 13.0);
    expect(summary.inRangePercent, 50);
    expect(summary.averageByTag[ReadingTag.bedtime]!.average, 4.0);
    expect(summary.averageByTag[ReadingTag.bedtime]!.count, 2);
    expect(summary.averageByTag.containsKey(ReadingTag.night), isFalse);
  });

  test('no readings give no numbers', () {
    expect(summarize([], const Thresholds()), isNull);
  });
}
