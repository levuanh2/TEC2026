import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../tokens.dart';

/// Decorative brand elements share the web assets; they never stand for farm data.
class BrandMark extends StatelessWidget {
  const BrandMark({super.key, this.size = 40});
  final double size;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
        child: Container(
          width: size,
          height: size,
          decoration: BoxDecoration(
            color: AppColors.surface,
            borderRadius: BorderRadius.circular(AppRadii.sm),
            border: Border.all(color: AppColors.primary.withValues(alpha: .16)),
          ),
          padding: EdgeInsets.all(size * .075),
          child: ClipRect(
            child: Transform.scale(
              scale: 1.04,
              child: Image.asset(AppBrand.logoImage,
                  fit: BoxFit.contain,
                  filterQuality: FilterQuality.high,
                  excludeFromSemantics: true),
            ),
          ),
        ),
      );
}

class AppIconTile extends StatelessWidget {
  const AppIconTile(
      {super.key,
      required this.icon,
      this.tone = AppTone.carbon,
      this.size = 40});
  final IconData icon;
  final AppTone tone;
  final double size;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
        child: Container(
          width: size,
          height: size,
          decoration: BoxDecoration(
            color: tone.surface,
            borderRadius: BorderRadius.circular(AppRadii.sm),
          ),
          child: Icon(icon, size: size * .55, color: tone.ink),
        ),
      );
}

/// Finite, non-blocking entrance; sensitive form state stays in its owner.
class BrandEntrance extends StatelessWidget {
  const BrandEntrance({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) {
    if (MediaQuery.disableAnimationsOf(context)) return child;
    return TweenAnimationBuilder<double>(
      tween: Tween(begin: 0, end: 1),
      duration: const Duration(milliseconds: 320),
      curve: Curves.easeOutCubic,
      child: child,
      builder: (context, value, child) => Opacity(
        opacity: value,
        child: Transform.translate(
            offset: Offset(0, (1 - value) * 6), child: child),
      ),
    );
  }
}

/// "Phù Sa": khối tiêu điểm DUY NHẤT của một màn — nền rừng tối với vân ruộng
/// lúa nhìn từ trên cao (vẽ bằng nét, không dùng ảnh). Chỉ để chứa con số /
/// bối cảnh quan trọng nhất; nội dung con tự dùng màu chữ sáng.
class FocalPanel extends StatelessWidget {
  const FocalPanel({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(AppSpacing.lg - 4),
    this.onTap,
  });
  final Widget child;
  final EdgeInsetsGeometry padding;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: AppColors.forest,
      borderRadius: BorderRadius.circular(AppRadii.xl),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Stack(children: [
          const Positioned.fill(
            child: ExcludeSemantics(
              child: CustomPaint(painter: PaddyTexturePainter()),
            ),
          ),
          Padding(padding: padding, child: child),
        ]),
      ),
    );
  }
}

/// Bờ ruộng + một con kênh, theo đúng hình vẽ của web (viewBox 800×300,
/// căn phải, phủ kín). Thuần trang trí.
class PaddyTexturePainter extends CustomPainter {
  const PaddyTexturePainter();

  @override
  void paint(Canvas canvas, Size size) {
    final k = math.max(size.width / 800, size.height / 300);
    canvas.save();
    canvas.translate(size.width - 800 * k, (size.height - 300 * k) / 2);
    canvas.scale(k);
    final line = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2
      ..color = const Color(0x13FFFFFF);
    final path = Path();
    for (final (x1, x2) in const [
      (380.0, 360.0),
      (470.0, 455.0),
      (560.0, 548.0),
      (640.0, 638.0),
      (720.0, 726.0)
    ]) {
      path
        ..moveTo(x1, 0)
        ..lineTo(x2, 300);
    }
    for (final c in const [
      [360.0, 52.0, 450.0, 46.0, 560.0, 60.0, 800.0, 50.0],
      [357.0, 108.0, 470.0, 100.0, 590.0, 118.0, 800.0, 104.0],
      [352.0, 164.0, 480.0, 158.0, 600.0, 170.0, 800.0, 160.0],
      [348.0, 222.0, 470.0, 214.0, 610.0, 230.0, 800.0, 214.0],
      [470.0, 108.0, 480.0, 126.0, 476.0, 148.0, 470.0, 164.0],
      [640.0, 164.0, 650.0, 186.0, 648.0, 206.0, 642.0, 222.0],
      [560.0, 0.0, 570.0, 20.0, 566.0, 38.0, 560.0, 52.0],
    ]) {
      path
        ..moveTo(c[0], c[1])
        ..cubicTo(c[2], c[3], c[4], c[5], c[6], c[7]);
    }
    canvas.drawPath(path, line);
    final plot = Paint()..color = const Color(0x09FFFFFF);
    for (final q in const [
      [455.0, 164.0, 548.0, 170.0, 545.0, 222.0, 452.0, 216.0],
      [638.0, 52.0, 724.0, 50.0, 726.0, 104.0, 640.0, 108.0],
      [548.0, 222.0, 642.0, 222.0, 640.0, 300.0, 546.0, 300.0],
    ]) {
      canvas.drawPath(
          Path()
            ..moveTo(q[0], q[1])
            ..lineTo(q[2], q[3])
            ..lineTo(q[4], q[5])
            ..lineTo(q[6], q[7])
            ..close(),
          plot);
    }
    canvas.drawPath(
        Path()
          ..moveTo(300, 300)
          ..cubicTo(380, 240, 420, 200, 520, 190)
          ..cubicTo(620, 180, 700, 150, 800, 120),
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2
          ..color = const Color(0x47E0A21B));
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

class BrandLandscape extends StatelessWidget {
  const BrandLandscape({super.key, this.wide = false});
  final bool wide;

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return ClipRRect(
      borderRadius: BorderRadius.circular(AppRadii.xxl),
      child: Stack(children: [
        Positioned.fill(
            child: Image.asset(AppBrand.riceImage,
                fit: BoxFit.cover,
                alignment: const Alignment(.3, 0),
                excludeFromSemantics: true)),
        const Positioned.fill(
            child: DecoratedBox(
          decoration: BoxDecoration(
              gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [Color(0x660F3D2E), Color(0xEB0B2E22)],
          )),
        )),
        Padding(
          padding: const EdgeInsets.all(AppSpacing.lg),
          child:
              Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              const BrandMark(),
              const SizedBox(width: AppSpacing.sm),
              Expanded(
                  child: Text('AgriCarbon',
                      style:
                          text.headlineSmall?.copyWith(color: Colors.white))),
            ]),
            SizedBox(height: wide ? AppSpacing.xxl : AppSpacing.lg),
            Text('Số hóa canh tác',
                style: text.headlineMedium?.copyWith(
                    color: Colors.white, fontWeight: FontWeight.w600)),
            Text('Xanh hóa tương lai',
                style: text.headlineMedium?.copyWith(
                    color: AppColors.brandGold, fontWeight: FontWeight.w600)),
            const SizedBox(height: AppSpacing.sm),
            Text('Kết nối dữ liệu đồng ruộng, tài nguyên và carbon.',
                style: text.bodySmall?.copyWith(
                    color: AppColors.onHeaderSecondary, height: 1.8)),
          ]),
        ),
      ]),
    );
  }
}

/// Responsive presentation only: callers retain all input and auth behavior.
class BrandAuthFrame extends StatelessWidget {
  const BrandAuthFrame({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) => Scaffold(
        backgroundColor: AppColors.background,
        body: DecoratedBox(
          decoration: const BoxDecoration(gradient: AppGradients.workspace),
          child: SafeArea(child: LayoutBuilder(builder: (context, constraints) {
            final wide = constraints.maxWidth >= 720;
            const padding = AppSpacing.md;
            final form = BrandEntrance(child: child);
            final content = wide
                ? Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
                    Expanded(
                        child: ConstrainedBox(
                      constraints: BoxConstraints(
                          minHeight: math.min(
                              600,
                              math.max(
                                  420, constraints.maxHeight - 2 * padding))),
                      child: const BrandLandscape(wide: true),
                    )),
                    const SizedBox(width: AppSpacing.lg),
                    Expanded(child: form),
                  ])
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                        const BrandLandscape(),
                        const SizedBox(height: AppSpacing.md),
                        form,
                      ]);
            return SingleChildScrollView(
              padding: const EdgeInsets.all(padding),
              child: ConstrainedBox(
                constraints: BoxConstraints(
                    minHeight:
                        math.max(0, constraints.maxHeight - 2 * padding)),
                child: Center(
                    child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 1100),
                  child: content,
                )),
              ),
            );
          })),
        ),
      );
}
