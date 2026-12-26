import 'package:diados/domain/glucose.dart';
import 'package:diados/domain/models.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('classifies the boundary values from FR-04', () {
    expect(classify(2.9), GlucoseLevel.urgentLow);
    expect(classify(3.0), GlucoseLevel.low);
    expect(classify(3.8), GlucoseLevel.low);
    expect(classify(3.9), GlucoseLevel.inRange);
    expect(classify(10.0), GlucoseLevel.inRange);
    expect(classify(10.1), GlucoseLevel.high);
    expect(classify(13.9), GlucoseLevel.high);
    expect(classify(14.0), GlucoseLevel.veryHigh);
  });

  test('mg/dL values fall on the same side of the limits', () {
    GlucoseLevel level(double value) =>
        classify(GlucoseUnit.mgDl.toMmol(value));
    expect(level(53), GlucoseLevel.urgentLow);
    expect(level(54), GlucoseLevel.low);
    expect(level(69), GlucoseLevel.low);
    expect(level(70), GlucoseLevel.inRange);
    expect(level(180), GlucoseLevel.inRange);
  });

  test('personal thresholds never hide a critical low', () {
    const limits = Thresholds(low: 5.0, high: 8.0);
    expect(classify(4.5, limits), GlucoseLevel.low);
    expect(classify(8.5, limits), GlucoseLevel.high);
    expect(classify(2.8, limits), GlucoseLevel.urgentLow);
    expect(Thresholds.fromJson({'low': 2.0}).low, 3.9);
  });

  test('thresholds saved in mg/dL are converted', () {
    final limits = Thresholds.fromJson({'low': 70, 'high': 180});
    expect(limits.low, 3.9);
    expect(limits.high, 10.0);
  });

  test('accepts only values that a meter can show', () {
    InputProblem? problem(String text) =>
        checkInput(text, GlucoseUnit.mmol).problem;
    expect(problem('1.1'), isNull);
    expect(problem('33.3'), isNull);
    expect(problem('6,4'), isNull);
    expect(problem('1.0'), InputProblem.outOfRange);
    expect(problem(''), InputProblem.notANumber);
    expect(problem('.'), InputProblem.notANumber);
  });

  test('asks about the unit when it may be wrong', () {
    final mixUp = checkInput('120', GlucoseUnit.mmol);
    expect(mixUp.problem, InputProblem.wrongUnit);
    expect(mixUp.mmol, isNull);

    expect(
      checkInput('6.4', GlucoseUnit.mgDl).problem,
      InputProblem.wrongUnit,
    );
    expect(
      checkInput('25', GlucoseUnit.mgDl).problem,
      InputProblem.confirmUnit,
    );
    expect(checkInput('120', GlucoseUnit.mgDl).problem, isNull);
  });

  test('a new client_uuid is a valid and unique version 4 UUID', () {
    final uuid = newUuid();
    expect(
      uuid,
      matches(
        RegExp(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-'
            r'[0-9a-f]{12}$'),
      ),
    );
    expect(newUuid(), isNot(uuid));
  });
}
