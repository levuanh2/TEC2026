import 'read_api.dart';

/// Hồ sơ người dùng hiện tại — từ `GET /v1/me` (`MeResponse`, xem
/// `backend/infrastructure/read_repo.py::me()`). Vai trò LẤY TỪ DB, không tin
/// client. `/v1/me` KHÔNG trả điện thoại / địa chỉ — màn hình phải xử lý điều đó
/// bằng "Chưa có thông tin", không bịa.
class MeProfile {
  const MeProfile({
    required this.userId,
    required this.fullName,
    required this.roles,
    this.farmMembershipCount = 0,
    this.orgMembershipCount = 0,
    this.writableFarmIds = const {},
    this.aiQaAvailable = false,
    this.aiQaRuleRecommendations = false,
  });

  final String userId;

  /// `null` nếu người dùng chưa đặt tên trong hồ sơ — màn hình phải xử lý null,
  /// KHÔNG hiện tên bịa.
  final String? fullName;

  /// Union đã sort của `organization_role` + `farm_role` (module dùng để suy
  /// quyền hiển thị).
  final List<String> roles;

  /// Số bản ghi `farm_memberships` / `organization_memberships` (chỉ để hiển
  /// thị "tham gia N hộ / N tổ chức"; chi tiết farm lấy từ DB local).
  final int farmMembershipCount;
  final int orgMembershipCount;

  /// Farm (server id) mà người dùng được GHI: `farm_role` owner/editor — cùng
  /// nguồn Farmer Web dùng (`web-dashboard/src/api/me.ts`). Chỉ để ẩn/hiện nút;
  /// quyền thật vẫn do RLS / backend quyết định.
  final Set<String> writableFarmIds;

  /// `ai_qa_available`: the server lets THIS account ask season questions
  /// (Q&A switch on, account in the cohort). Fails closed: absent = false.
  final bool aiQaAvailable;

  /// `ai_qa_rule_recommendations`: stored rule recommendations are on for this
  /// account (only meaningful with [aiQaAvailable]).
  final bool aiQaRuleRecommendations;

  bool get isFarmer => roles.contains('farmer');

  bool canWriteFarm(String farmServerId) => writableFarmIds.contains(farmServerId);
}

const _kWriteFarmRoles = {'owner', 'editor'};

class MeService {
  MeService(this._api);
  final ReadApi _api;

  Future<MeProfile> fetch() async {
    final json = await _api.getJson('/v1/me');
    final rawName = json['full_name'] as String?;
    return MeProfile(
      userId: json['user_id'] as String? ?? '',
      fullName:
          (rawName == null || rawName.trim().isEmpty) ? null : rawName.trim(),
      roles: ((json['roles'] as List?) ?? const [])
          .map((e) => e.toString())
          .toList(),
      farmMembershipCount: (json['farm_memberships'] as List?)?.length ?? 0,
      writableFarmIds: {
        for (final m in (json['farm_memberships'] as List?) ?? const [])
          if (m is Map &&
              m['farm_id'] is String &&
              _kWriteFarmRoles.contains(m['farm_role']))
            m['farm_id'] as String,
      },
      orgMembershipCount:
          (json['organization_memberships'] as List?)?.length ?? 0,
      aiQaAvailable: json['ai_qa_available'] == true,
      aiQaRuleRecommendations: json['ai_qa_available'] == true &&
          json['ai_qa_rule_recommendations'] == true,
    );
  }
}
