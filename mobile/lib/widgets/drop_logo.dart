import 'package:flutter/material.dart';

import '../core/theme.dart';

/// The app logo: a drop with a pulse line.
class DropLogo extends StatelessWidget {
  const DropLogo({super.key, this.size = 96});

  final double size;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: CustomPaint(
      size: Size(size * 0.8, size),
      painter: const _DropPainter(),
    ),
  );
}

class _DropPainter extends CustomPainter {
  const _DropPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width;
    final h = size.height;
    final drop = Path()
      ..moveTo(w * 0.5, 0)
      ..cubicTo(w * 0.62, h * 0.2, w, h * 0.42, w, h * 0.64)
      ..cubicTo(w, h * 0.86, w * 0.78, h, w * 0.5, h)
      ..cubicTo(w * 0.22, h, 0, h * 0.86, 0, h * 0.64)
      ..cubicTo(0, h * 0.42, w * 0.38, h * 0.2, w * 0.5, 0)
      ..close();
    canvas.drawPath(
      drop,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [AppColors.primarySoft, AppColors.primary],
        ).createShader(Offset.zero & size),
    );
    final pulse = Path()
      ..moveTo(w * 0.18, h * 0.65)
      ..lineTo(w * 0.36, h * 0.65)
      ..lineTo(w * 0.45, h * 0.5)
      ..lineTo(w * 0.56, h * 0.8)
      ..lineTo(w * 0.65, h * 0.65)
      ..lineTo(w * 0.82, h * 0.65);
    canvas.drawPath(
      pulse,
      Paint()
        ..color = Colors.white
        ..style = PaintingStyle.stroke
        ..strokeWidth = w * 0.05
        ..strokeCap = StrokeCap.round
        ..strokeJoin = StrokeJoin.round,
    );
  }

  @override
  bool shouldRepaint(_DropPainter oldDelegate) => false;
}
