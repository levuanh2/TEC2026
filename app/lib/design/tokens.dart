// Shared AgriCarbon palette — "Phù Sa", aligned with the web dashboard (2026-12).
//
// Quy tắc: KHÔNG viết mã màu / khoảng cách / bo góc trực tiếp trong screen —
// mọi giá trị hình thức phải đi qua đây hoặc qua ThemeData ở `theme.dart`.
//
// Frame tham chiếu của SVG là 430×932 (một máy Android tầm trung). Các hằng
// `kRef*` chỉ để hiểu bố cục gốc — layout thật phải co giãn (xem
// `AppBreakpoints`, `AppScaffold`), KHÔNG hardcode kích thước toàn màn hình.

import 'package:flutter/material.dart';

/// Kích thước khung thiết kế gốc — chỉ dùng để đối chiếu tỷ lệ, không khoá layout.
const double kRefFrameWidth = 430;
const double kRefFrameHeight = 932;
const double kRefHeaderHeight = 86;
const double kRefBottomNavHeight = 82;

/// Vùng chạm tối thiểu (Material accessibility) — mọi nút/again phải ≥ 48×48.
const double kMinTouchTarget = 48;

class AppColors {
  const AppColors._();

  // "Phù Sa" (2026-12) — cùng bảng màu với web dashboard: giấy trung tính,
  // mực gần đen, MỘT khối rừng tối cho con số quan trọng, xanh lá cho hành
  // động chính, vàng lúa chín cho "bạn đang ở đây / việc cần làm".

  /// Nền chính của mọi màn hình (giấy trung tính).
  static const background = Color(0xFFF3F4F0);

  /// Khối rừng tối — panel tiêu điểm, snackbar, thẻ nổi bật.
  static const headerDark = Color(0xFF0F3D2E);
  static const headerDeep = Color(0xFF0B2E22);
  static const forest = headerDark;

  /// Chữ chính trên nền sáng (mực).
  static const textPrimary = Color(0xFF101915);

  /// Chữ phụ / mô tả trên nền sáng.
  static const textSecondary = Color(0xFF5B6861);

  /// Hành động chính — nút, link, trạng thái tốt.
  static const primary = Color(0xFF157347);

  /// Nền xanh nhạt cho trạng thái tốt.
  static const primarySurface = Color(0xFFE5F1E8);

  /// Viền card, đường kẻ; viền ô nhập đậm hơn để đủ tương phản.
  static const border = Color(0xFFE3E6E0);
  static const controlLine = Color(0xFF7F8A83);

  // Màu theo loại công việc — tách riêng khỏi cảnh báo / lỗi.
  static const leafSurface = Color(0xFFE5F1E8);
  static const waterSurface = Color(0xFFE6F0FB);
  static const grainSurface = Color(0xFFFBF0D6);
  static const earthSurface = Color(0xFFF3ECE3);
  static const infoSurface = Color(0xFFECEFFA);
  static const leafInk = Color(0xFF145C3D);
  static const waterInk = Color(0xFF1D4F96);
  static const grainInk = Color(0xFF7A4F00);
  static const earthInk = Color(0xFF6B4A2E);

  /// Vàng lúa chín — "bạn đang ở đây", nút trên khối rừng, điểm nghẽn.
  static const brandGold = Color(0xFFE0A21B);
  static const grain = brandGold;
  static const shadow = Color(0x0A101915);

  /// Bề mặt trắng (card, ô nhập).
  static const surface = Color(0xFFFFFFFF);

  /// Cảnh báo / "cần kiểm tra" — nền + chữ (đi theo cặp).
  static const warningSurface = Color(0xFFFFF2D6);
  static const warningText = Color(0xFF6E4300);

  /// Lỗi thật (mất phiên, không có quyền, 500...) — tách khỏi cảnh báo.
  static const error = Color(0xFFB42318);
  static const errorSurface = Color(0xFFFDECEA);

  /// Chữ trên khối rừng tối.
  static const onHeaderPrimary = Color(0xFFFFFFFF);
  static const onHeaderSecondary = Color(0xFFBFD3C8);

  /// Chấm trạng thái mạng ở header (header sáng): có mạng = xanh lá.
  static const onHeaderDot = primary;

  /// Rãnh nền của thanh tỷ lệ / progress khi chưa lấp đầy.
  static const track = Color(0xFFE6EAE3);
}

class AppBrand {
  const AppBrand._();
  static const fontFamily = 'BeVietnamPro';
  static const slogan = 'Số hóa canh tác - Xanh hóa tương lai';
  static const riceImage = 'assets/images/mekong-rice.webp';
  static const logoImage = 'assets/images/agricarbon-logo.png';
}

class AppGradients {
  const AppGradients._();

  /// Nền làm việc phẳng (giữ dạng gradient để không đổi API của component).
  static const workspace = LinearGradient(
    colors: [AppColors.background, AppColors.background],
  );

  /// Khối rừng tối — rất nhẹ, gần như phẳng.
  static const header = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: [AppColors.headerDark, AppColors.headerDeep],
  );
}

enum AppTone { neutral, leaf, water, grain, earth, carbon, info }

extension AppToneColors on AppTone {
  Color get surface => switch (this) {
        AppTone.neutral => AppColors.surface,
        AppTone.leaf => AppColors.leafSurface,
        AppTone.water => AppColors.waterSurface,
        AppTone.grain => AppColors.grainSurface,
        AppTone.earth => AppColors.earthSurface,
        AppTone.carbon => AppColors.primarySurface,
        AppTone.info => AppColors.infoSurface,
      };
  Color get ink => switch (this) {
        AppTone.leaf => AppColors.leafInk,
        AppTone.water => AppColors.waterInk,
        AppTone.grain => AppColors.grainInk,
        AppTone.earth => AppColors.earthInk,
        _ => AppColors.primary,
      };
}

AppTone activityTone(String? type) => switch (type) {
      'seeding' || 'pesticide' => AppTone.leaf,
      'irrigation' => AppTone.water,
      'straw_management' || 'harvest' => AppTone.grain,
      'fertilizer' || 'fuel' => AppTone.earth,
      _ => AppTone.carbon,
    };

/// Khoảng cách — thang 4pt. `screenH` là padding ngang chuẩn của mọi màn (SVG = 24).
class AppSpacing {
  const AppSpacing._();

  static const double xxs = 4;
  static const double xs = 8;
  static const double sm = 12;
  static const double md = 16;
  static const double lg = 24;
  static const double xl = 32;
  static const double xxl = 48;

  /// Padding ngang chuẩn của nội dung màn hình.
  static const double screenH = 24;

  /// Padding dọc mặc định giữa các nhóm nội dung.
  static const double sectionGap = 16;
}

/// Bo góc — đúng 6 mức trong SVG. Dùng [card]/[field]/[pill]/[sheet] theo ngữ
/// nghĩa thay vì nhớ số.
class AppRadii {
  const AppRadii._();

  static const double xs = 10; // ô nhập, nút
  static const double sm = 12; // card danh sách
  static const double md = 14; // card nhỏ
  static const double lg = 16; // card kết quả
  static const double xl = 18; // khối nhấn mạnh
  static const double xxl = 22; // panel lớn (màn đăng nhập)

  static const Radius field = Radius.circular(xs);
  static const Radius card = Radius.circular(lg);
  static const Radius pill = Radius.circular(999);

  static const BorderRadius allField = BorderRadius.all(field);
  static const BorderRadius allCard = BorderRadius.all(card);
  static const BorderRadius allPill = BorderRadius.all(pill);
}

/// Thời lượng animation dùng chung — giữ nhất quán, tránh mỗi chỗ một con số.
class AppDurations {
  const AppDurations._();

  static const fast = Duration(milliseconds: 150);
  static const normal = Duration(milliseconds: 250);
}

/// Ngưỡng chiều rộng để layout tự thích ứng (360 / 390 / 430 là các máy mục tiêu).
/// Không dùng để khoá kích thước — chỉ để quyết định số cột lưới, v.v.
class AppBreakpoints {
  const AppBreakpoints._();

  static const double compact = 360;
  static const double medium = 400;

  /// Số cột cho lưới nút "ghi nhanh": 1 cột khi máy rất hẹp, 2 cột còn lại.
  static int quickActionColumns(double width) => width < 320 ? 1 : 2;
}
