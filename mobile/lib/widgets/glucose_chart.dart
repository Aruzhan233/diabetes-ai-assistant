import 'dart:math';

import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../domain/glucose.dart';
import '../domain/models.dart';

/// Meter readings over time with the target range as a green band.
class GlucoseChart extends StatelessWidget {
  const GlucoseChart({
    super.key,
    required this.readings,
    required this.days,
    required this.now,
    required this.limits,
    required this.unit,
    required this.description,
  });

  final List<GlucoseReading> readings;
  final int days;
  final DateTime now;
  final Thresholds limits;
  final GlucoseUnit unit;

  /// Read by screen readers instead of the picture.
  final String description;

  @override
  Widget build(BuildContext context) => Semantics(
    label: description,
    child: SizedBox(
      height: 230,
      width: double.infinity,
      child: CustomPaint(
        painter: _ChartPainter(
          readings: [...readings]
            ..sort((a, b) => a.measuredAt.compareTo(b.measuredAt)),
          start: now.subtract(Duration(days: days)),
          end: now,
          days: days,
          limits: limits,
          unit: unit,
        ),
      ),
    ),
  );
}

class _ChartPainter extends CustomPainter {
  _ChartPainter({
    required this.readings,
    required this.start,
    required this.end,
    required this.days,
    required this.limits,
    required this.unit,
  });

  final List<GlucoseReading> readings;
  final DateTime start;
  final DateTime end;
  final int days;
  final Thresholds limits;
  final GlucoseUnit unit;

  static const _left = 34.0;
  static const _bottom = 24.0;
  static const _top = 8.0;
  static const _right = 8.0;

  @override
  void paint(Canvas canvas, Size size) {
    final plot = Rect.fromLTRB(
      _left,
      _top,
      size.width - _right,
      size.height - _bottom,
    );
    final highest = readings.fold(0.0, (top, r) => max(top, r.mmol));
    final top = max(15, (highest / 3).ceil() * 3).toDouble();
    double y(double mmol) => plot.bottom - plot.height * mmol / top;
    double x(DateTime at) =>
        plot.left +
        plot.width *
            at.difference(start).inSeconds /
            end.difference(start).inSeconds;

    canvas.drawRect(
      Rect.fromLTRB(plot.left, y(limits.high), plot.right, y(limits.low)),
      Paint()..color = AppColors.okBackground,
    );

    final grid = Paint()
      ..color = AppColors.border
      ..strokeWidth = 1;
    final step = top > 18 ? 6.0 : 3.0;
    for (var value = 0.0; value <= top; value += step) {
      canvas.drawLine(
        Offset(plot.left, y(value)),
        Offset(plot.right, y(value)),
        grid,
      );
      final label = unit == GlucoseUnit.mmol
          ? value.toStringAsFixed(0)
          : unit.format(value);
      _text(canvas, label, Offset(plot.left - 6, y(value)), alignRight: true);
    }

    for (final mark in _timeMarks()) {
      _text(canvas, mark.label, Offset(x(mark.at), plot.bottom + 13));
    }

    final line = Path();
    for (var i = 0; i < readings.length; i++) {
      final point = Offset(x(readings[i].measuredAt), y(readings[i].mmol));
      i == 0
          ? line.moveTo(point.dx, point.dy)
          : line.lineTo(point.dx, point.dy);
    }
    canvas.drawPath(
      line,
      Paint()
        ..color = AppColors.primarySoft
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );
    for (final reading in readings) {
      final point = Offset(x(reading.measuredAt), y(reading.mmol));
      canvas.drawCircle(point, 5, Paint()..color = Colors.white);
      canvas.drawCircle(
        point,
        4,
        Paint()..color = _color(classify(reading.mmol, limits)),
      );
    }
  }

  Color _color(GlucoseLevel level) => switch (level) {
    GlucoseLevel.urgentLow || GlucoseLevel.low => AppColors.danger,
    GlucoseLevel.inRange => AppColors.primary,
    GlucoseLevel.high || GlucoseLevel.veryHigh => AppColors.warningText,
  };

  /// Hours for one day, otherwise dates at midnight.
  List<({DateTime at, String label})> _timeMarks() {
    final marks = <({DateTime at, String label})>[];
    if (days == 1) {
      for (var hour = 0; hour <= 48; hour += 6) {
        final at = DateTime(start.year, start.month, start.day, hour);
        if (at.isAfter(start) && at.isBefore(end)) {
          marks.add((at: at, label: '${at.hour}:00'));
        }
      }
      return marks;
    }
    final step = days > 7 ? 6 : 1;
    for (var day = 1; day <= days; day += step) {
      final at = DateTime(start.year, start.month, start.day + day);
      final month = at.month.toString().padLeft(2, '0');
      marks.add((at: at, label: '${at.day}.$month'));
    }
    return marks;
  }

  void _text(
    Canvas canvas,
    String text,
    Offset center, {
    bool alignRight = false,
  }) {
    final painter = TextPainter(
      text: TextSpan(
        text: text,
        style: const TextStyle(fontSize: 11, color: AppColors.muted),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
    final dx = alignRight ? painter.width : painter.width / 2;
    painter.paint(canvas, center - Offset(dx, painter.height / 2));
    painter.dispose();
  }

  @override
  bool shouldRepaint(_ChartPainter oldDelegate) => true;
}
