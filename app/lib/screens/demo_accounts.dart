import 'package:flutter/material.dart';

import '../design/design.dart';

/// Tài khoản DEMO/QA dùng để trình diễn nhanh — KHÔNG phải tài khoản thật,
/// KHÔNG dùng lại mật khẩu này cho môi trường production.
class DemoAccount {
  const DemoAccount({
    required this.label,
    required this.description,
    required this.email,
    required this.password,
    required this.icon,
  });

  final String label;
  final String description;
  final String email;
  final String password;
  final IconData icon;
}

const demoAccounts = <DemoAccount>[
  DemoAccount(
    label: 'Nông hộ',
    description: 'Ghi nhật ký canh tác của hộ',
    email: 'farmer@agricarbon.local',
    password: '20082005',
    icon: Icons.agriculture_outlined,
  ),
  DemoAccount(
    label: 'Quản lý HTX',
    description: 'Theo dõi nông hộ và mùa vụ của HTX',
    email: 'manager@agricarbon.local',
    password: '20082005',
    icon: Icons.groups_outlined,
  ),
];

/// Bảng chọn tài khoản demo; trả về tài khoản được chọn hoặc `null` nếu đóng.
Future<DemoAccount?> showDemoAccountsSheet(BuildContext context) {
  return showModalBottomSheet<DemoAccount>(
    context: context,
    showDragHandle: true,
    builder: (sheetContext) {
      final text = Theme.of(sheetContext).textTheme;
      return SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(
            AppSpacing.lg,
            0,
            AppSpacing.lg,
            AppSpacing.lg,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('Tài khoản demo', style: text.titleLarge),
              const SizedBox(height: AppSpacing.xxs),
              Text(
                'Chọn một tài khoản để đăng nhập nhanh.',
                style: text.bodySmall,
              ),
              const SizedBox(height: AppSpacing.sm),
              for (final account in demoAccounts)
                ListTile(
                  key: ValueKey('demo-account-${account.email}'),
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(account.icon, color: AppColors.primary),
                  title: Text(account.label),
                  subtitle: Text('${account.email}\n${account.description}'),
                  isThreeLine: true,
                  trailing: const Icon(Icons.login),
                  onTap: () => Navigator.of(sheetContext).pop(account),
                ),
            ],
          ),
        ),
      );
    },
  );
}
