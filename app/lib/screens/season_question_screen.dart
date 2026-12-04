import 'package:flutter/material.dart';

import '../design/design.dart';
import '../services/me_service.dart';
import '../services/season_question_api.dart';

/// Release switch for the season Q&A screen (`--dart-define=AGRICARBON_AI_QA_ENABLED=true`),
/// the app's counterpart of the web `VITE_AI_QA_ENABLED`. Default OFF.
///
/// The build switch alone never shows the screen: the entry point also needs the
/// server's verdict for the signed-in account (`GET /v1/me` -> `ai_qa_available`),
/// and the server keeps every gate of its own (cohort, rate limit, 20 s deadline,
/// tenant scope, READ-only lock). This is a separate release path; the QA-only
/// debug screen of PR #79 and its guards are not touched.
const bool kSeasonQuestionsBuildEnabled =
    bool.fromEnvironment('AGRICARBON_AI_QA_ENABLED');

/// Round 19: FAOSTAT reference statistics are a LOCAL-DEMO feature until the
/// publication rights are verified (the server answers only when its operator
/// configures the file). The suggestion is shown only in a build that sets
/// `--dart-define=AGRICARBON_AI_QA_REFERENCE_STATISTICS=true` (parity with the
/// web flag `VITE_AI_QA_REFERENCE_STATISTICS_ENABLED`).
const bool kReferenceStatisticsBuildEnabled =
    bool.fromEnvironment('AGRICARBON_AI_QA_REFERENCE_STATISTICS');

/// Entry-point policy: build switch on AND the server says this account may ask.
bool seasonQuestionsAvailable(
        {required bool buildEnabled, required MeProfile? me}) =>
    buildEnabled && me != null && me.aiQaAvailable;

/// The "Gợi ý hành động" intent: only for an account the server lists for stored
/// rule recommendations. The server refuses it (503) for everyone else anyway.
bool seasonRuleRecommendationsAvailable(
        {required bool buildEnabled, required MeProfile? me}) =>
    seasonQuestionsAvailable(buildEnabled: buildEnabled, me: me) &&
    me!.aiQaRuleRecommendations;

/// A11 notice, approved text (same as web `QA_PRIVACY_NOTICE`).
const kQaPrivacyNotice =
    'Tính năng hỏi đáp đang trong giai đoạn thử nghiệm, hỗ trợ giải thích dữ liệu vụ mùa thuộc phạm vi được phép truy cập. '
    'Hệ thống không gửi nội dung câu hỏi đến mô hình AI bên ngoài trong chế độ hiện tại và chưa cung cấp khuyến nghị canh tác tự động. '
    'Hệ thống có giới hạn tần suất sử dụng và lưu thông tin vận hành cần thiết để bảo đảm an toàn, ổn định dịch vụ. '
    'Nội dung câu hỏi không được lưu; hệ thống chỉ ghi tài khoản và thời điểm hỏi để giới hạn tần suất. '
    'Số liệu Carbon là ước tính nội bộ, chưa đạt yêu cầu MRV. '
    'Nếu câu trả lời sai hoặc hiển thị dữ liệu không thuộc về bạn, hãy ngừng sử dụng và báo cho quản trị viên HTX.';

/// Round 18 variant for an account with stored rule recommendations (same as web
/// `QA_PRIVACY_NOTICE_RULES`; direction accepted by the owner in Round 19: the
/// notice follows the account's rights, the data-protection clauses unchanged).
final kQaPrivacyNoticeRules = kQaPrivacyNotice.replaceFirst(
    'Hệ thống không gửi nội dung câu hỏi đến mô hình AI bên ngoài trong chế độ hiện tại và chưa cung cấp khuyến nghị canh tác tự động. ',
    'Hệ thống không gửi nội dung câu hỏi đến mô hình AI bên ngoài trong chế độ hiện tại. '
        'Mục "Gợi ý hành động" chỉ hiển thị các khuyến nghị đã lưu do hệ thống quy tắc của Carbon Engine tính từ dữ liệu đã ghi nhận của vụ; '
        'đây là gợi ý tham khảo, không phải khuyến nghị canh tác chính thức. ');

/// Suggested questions (same wording as the web farmer panel).
const kSeasonQuestionSuggestions = <(String, SeasonQuestionIntent)>[
  ('Vụ này đang thế nào?', SeasonQuestionIntent.explain),
  ('Vụ này còn thiếu dữ liệu gì?', SeasonQuestionIntent.dataGap),
  ('Tài liệu nào nói về tưới ngập khô xen kẽ?', SeasonQuestionIntent.evidence),
  ('So với vụ trước của ruộng này thì sao?', SeasonQuestionIntent.compare),
  (
    'Giải thích kết quả phát thải CO2e của vụ này',
    SeasonQuestionIntent.explain
  ),
];

/// Only with [kReferenceStatisticsBuildEnabled] (see there).
const kFaostatSuggestion = (
  'Phát thải mê-tan từ lúa của Việt Nam năm 2019 theo FAOSTAT?',
  SeasonQuestionIntent.explain
);
const kSeasonActionSuggestion = (
  'Tôi nên làm gì để giảm phát thải cho vụ này?',
  SeasonQuestionIntent.recommend
);

/// `insufficient_reason` codes of the API, in the backend's own wording
/// (`INSUFFICIENT_MESSAGES`); a code is never shown to the farmer.
const _insufficientMessages = {
  'no_evidence_retrieved':
      'Chưa có tài liệu đã duyệt đủ để trả lời câu hỏi này.',
  'no_comparison_basis':
      'Không có benchmark hoặc vụ đối chiếu đủ điều kiện để so sánh.',
  'no_rule_signal':
      'Vụ này chưa có khuyến nghị nào do hệ thống quy tắc ghi nhận, nên trợ lý không đưa ra gợi ý hành động. '
          'Trợ lý chỉ giải thích khuyến nghị đã có, không tự tạo khuyến nghị mới.',
};

/// Round 21: the answer's source, in the same words as the web panel.
const _answerKindLabels = {
  'season_data': 'Dữ liệu nhật ký nông hộ',
  'carbon_engine': 'Carbon Engine',
  'knowledge': 'Tài liệu chuyên môn đã duyệt',
  'reference_statistics': 'Số liệu thống kê công khai',
};

String? seasonAnswerKindLabel(String? kind) => _answerKindLabels[kind];

/// What the card says when an answer cites no document (same text as web
/// `noCitationText`): "no approved document matched" only where documents are
/// a condition of the answer.
String seasonQuestionNoCitationText(
    {required bool evidenceRequired, String? answerKind}) {
  if (evidenceRequired) {
    return 'Chưa có tài liệu đã duyệt nào khớp với câu hỏi này.';
  }
  return switch (answerKind) {
    'season_data' =>
      'Câu trả lời lấy từ nhật ký canh tác của vụ, không cần trích dẫn tài liệu.',
    'carbon_engine' =>
      'Câu trả lời lấy từ kết quả của Carbon Engine, không cần trích dẫn tài liệu.',
    'reference_statistics' =>
      'Câu trả lời lấy từ số liệu thống kê công khai, không cần trích dẫn tài liệu.',
    _ => 'Câu trả lời này không trích dẫn tài liệu.',
  };
}

String seasonQuestionInsufficientMessage(String? code) =>
    _insufficientMessages[code] ??
    'Chưa đủ dữ liệu hoặc tài liệu đã duyệt để trả lời câu hỏi này.';

const _sourceTypeLabels = {
  'guideline': 'Hướng dẫn',
  'policy': 'Chính sách',
  'methodology': 'Phương pháp luận',
  'research': 'Nghiên cứu',
  'tenant_document': 'Tài liệu nội bộ HTX',
};

/// Lower-case, strip Vietnamese diacritics, collapse spaces.
String foldVietnamese(String text) {
  const from =
      'àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ';
  const to =
      'aaaaaaaaaaaaaaaaaeeeeeeeeeeeiiiiiooooooooooooooooouuuuuuuuuuuyyyyyd';
  final lower = text.toLowerCase();
  final out = StringBuffer();
  for (final rune in lower.runes) {
    final ch = String.fromCharCode(rune);
    final i = from.indexOf(ch);
    out.write(i >= 0 ? to[i] : ch);
  }
  return out.toString().replaceAll(RegExp(r'\s+'), ' ').trim();
}

/// Deterministic intent hint for a typed question (no model, no network); the
/// phrase rules of web `questionIntent.ts`. `recommend` is suggested only when
/// [allowAction]; it is never an authorization boundary (the server decides).
SeasonQuestionIntent? suggestSeasonQuestionIntent(String text,
    {bool allowAction = false}) {
  final folded = foldVietnamese(text);
  if (folded.isEmpty) return null;
  const rules = <(SeasonQuestionIntent, List<String>)>[
    (
      SeasonQuestionIntent.dataGap,
      [
        'con thieu', 'thieu du lieu', 'thieu gi', 'dang thieu', 'bi thieu', //
        'bo sung', 'chua du', 'chua nhap', 'can nhap', 'can ghi', 'du lieu gi'
      ]
    ),
    (
      SeasonQuestionIntent.compare,
      ['so sanh', 'so voi', 'vu truoc', 'vu khac', 'chenh lech', 'hon hay kem']
    ),
    (
      SeasonQuestionIntent.recommend,
      [
        'nen lam', 'lam gi', 'goi y', 'khuyen nghi', 'cach giam', //
        'lam sao de', 'lam the nao de', 'co nen'
      ]
    ),
    (
      SeasonQuestionIntent.evidence,
      [
        'tai lieu', 'nguon', 'huong dan', 'quy trinh', 'can cu', //
        'trich dan', 'quy dinh'
      ]
    ),
    (
      SeasonQuestionIntent.explain,
      [
        'the nao', 'ra sao', 'tom tat', 'giai thich', 'tinh hinh', //
        'bao nhieu', 'la gi'
      ]
    ),
  ];
  for (final (intent, phrases) in rules) {
    if (!phrases.any(folded.contains)) continue;
    if (intent == SeasonQuestionIntent.recommend && !allowAction) return null;
    return intent;
  }
  return null;
}

String seasonQuestionFailureMessage(SeasonQuestionException e) =>
    switch (e.failure) {
      SeasonQuestionFailure.offline =>
        'Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.',
      SeasonQuestionFailure.timeout =>
        'Quá thời gian chờ câu trả lời. Bạn có thể thử lại.',
      SeasonQuestionFailure.unauthenticated =>
        'Phiên đăng nhập đã hết. Hãy đăng nhập lại.',
      SeasonQuestionFailure.notFound =>
        'Không tìm thấy vụ, hoặc bạn không có quyền xem vụ này.',
      SeasonQuestionFailure.notEnabled =>
        'Tài khoản này chưa được mở tính năng hỏi đáp.',
      SeasonQuestionFailure.actionUnavailable =>
        'Giai đoạn thử nghiệm chỉ hỗ trợ câu hỏi giải thích số liệu; chưa có gợi ý hành động.',
      SeasonQuestionFailure.invalid =>
        'Câu hỏi chưa hợp lệ. Hãy viết ngắn gọn hơn và chọn loại câu hỏi.',
      SeasonQuestionFailure.disabled =>
        'Trợ lý hỏi đáp chưa được bật cho hệ thống này.',
      SeasonQuestionFailure.generationUnavailable =>
        'Loại câu hỏi này cần trợ lý AI, hiện chưa sẵn sàng. Hãy chọn loại câu hỏi khác.',
      SeasonQuestionFailure.citationBlocked =>
        'Câu trả lời bị chặn vì không qua được bước kiểm tra nguồn dẫn. Bạn có thể thử lại.',
      SeasonQuestionFailure.quota => e.retryAfterSeconds != null &&
              e.retryAfterSeconds! > 0 &&
              e.retryAfterSeconds! <= 300
          ? 'Bạn đã hỏi quá nhiều câu trong thời gian ngắn. Vui lòng thử lại sau ${e.retryAfterSeconds} giây.'
          : 'Bạn đã hỏi quá nhiều câu hoặc đã hết lượt hỏi trong ngày. Vui lòng thử lại sau.',
      SeasonQuestionFailure.server =>
        'Hệ thống chưa trả lời được. Vui lòng thử lại.',
    };

/// Vietnamese number, one decimal (1234.5 -> "1.234,5").
String vnNumber(double n) {
  final tenths = (n.abs() * 10).round();
  final whole = (tenths ~/ 10)
      .toString()
      .replaceAllMapped(RegExp(r'\B(?=(\d{3})+(?!\d))'), (_) => '.');
  final frac = tenths % 10;
  return '${n < 0 && tenths > 0 ? '-' : ''}$whole${frac == 0 ? '' : ',$frac'}';
}

/// Ask questions about one synced crop season. Nothing is stored: the last
/// answer lives in this State only and is dropped when the screen is closed,
/// when the season changes or when the signed-in account changes.
class SeasonQuestionScreen extends StatefulWidget {
  const SeasonQuestionScreen({
    super.key,
    required this.asker,
    required this.cropSeasonId,
    required this.seasonLabel,
    this.allowAction = false,
    this.referenceStatistics = kReferenceStatisticsBuildEnabled,
    this.scope,
    this.scopeKey,
  });

  final SeasonQuestionAsker asker;

  /// Server `crop_seasons.id` (never a local client id).
  final String cropSeasonId;
  final String seasonLabel;

  /// `ai_qa_rule_recommendations` of the verified account.
  final bool allowAction;

  /// Offer the FAOSTAT suggestion (build flag; the server decides the answer).
  final bool referenceStatistics;

  /// Notifies on auth changes; [scopeKey] returns the current account id (or
  /// null when signed out). A different key closes the screen.
  final Listenable? scope;
  final String? Function()? scopeKey;

  @override
  State<SeasonQuestionScreen> createState() => _SeasonQuestionScreenState();
}

sealed class _View {
  const _View();
}

class _Idle extends _View {
  const _Idle();
}

class _Loading extends _View {
  const _Loading(this.question);
  final String question;
}

class _Answered extends _View {
  const _Answered(this.question, this.answer);
  final String question;
  final SeasonQuestionAnswer answer;
}

class _Failed extends _View {
  const _Failed(this.question, this.intent, this.error);
  final String question;
  final SeasonQuestionIntent intent;
  final SeasonQuestionException error;
}

class _SeasonQuestionScreenState extends State<SeasonQuestionScreen> {
  final _controller = TextEditingController();
  SeasonQuestionIntent _intent = SeasonQuestionIntent.explain;
  bool _intentChosen = false;
  SeasonQuestionIntent? _autoPicked;
  _View _view = const _Idle();
  SeasonQuestionRequest? _inFlight;
  int _generation = 0;
  String? _scopeAtOpen;

  List<SeasonQuestionIntent> get _intents => [
        ...SeasonQuestionIntent.readIntents,
        if (widget.allowAction) SeasonQuestionIntent.recommend,
      ];

  @override
  void initState() {
    super.initState();
    _scopeAtOpen = widget.scopeKey?.call();
    widget.scope?.addListener(_onScopeChanged);
  }

  @override
  void didUpdateWidget(SeasonQuestionScreen old) {
    super.didUpdateWidget(old);
    if (old.cropSeasonId != widget.cropSeasonId) _reset();
    if (old.scope != widget.scope) {
      old.scope?.removeListener(_onScopeChanged);
      widget.scope?.addListener(_onScopeChanged);
    }
  }

  @override
  void dispose() {
    widget.scope?.removeListener(_onScopeChanged);
    _generation++;
    _inFlight?.cancel();
    _controller.dispose();
    super.dispose();
  }

  void _reset() {
    _generation++;
    _inFlight?.cancel();
    _inFlight = null;
    if (mounted) setState(() => _view = const _Idle());
  }

  void _onScopeChanged() {
    if (widget.scopeKey?.call() == _scopeAtOpen) return;
    // Account signed out or switched: drop everything and leave.
    _reset();
    if (mounted) Navigator.of(context).maybePop();
  }

  Future<void> _ask(String text, SeasonQuestionIntent intent) async {
    final question = text.trim();
    if (question.isEmpty) return;
    FocusScope.of(context).unfocus();
    _inFlight?.cancel();
    final mine = ++_generation;
    final request = widget.asker
        .ask(widget.cropSeasonId, question: question, intent: intent);
    _inFlight = request;
    setState(() => _view = _Loading(question));
    try {
      final answer = await request.future;
      if (!mounted || mine != _generation) return;
      if (answer.cropSeasonId != widget.cropSeasonId) {
        setState(() => _view = _Failed(question, intent,
            const SeasonQuestionException(SeasonQuestionFailure.server)));
        return;
      }
      setState(() => _view = _Answered(question, answer));
    } on SeasonQuestionCancelled {
      return;
    } on SeasonQuestionException catch (e) {
      if (!mounted || mine != _generation) return;
      setState(() => _view = _Failed(question, intent, e));
    } finally {
      if (identical(_inFlight, request)) _inFlight = null;
    }
  }

  void _onChanged(String text) {
    if (_intentChosen) return;
    final hint =
        suggestSeasonQuestionIntent(text, allowAction: widget.allowAction);
    setState(() {
      if (hint != null) _intent = hint;
      _autoPicked = hint;
    });
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    final busy = _view is _Loading;
    final suggestions = [
      ...kSeasonQuestionSuggestions,
      if (widget.referenceStatistics) kFaostatSuggestion,
      if (widget.allowAction) kSeasonActionSuggestion,
    ];
    return AppScaffold(
      header: AppHeader(
        title: 'Hỏi đáp về vụ mùa',
        subtitle: widget.seasonLabel,
        showBackButton: true,
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Semantics(
            container: true,
            label: 'Thông báo quyền riêng tư',
            child: AppCard(
              key: const Key('season-question-notice'),
              child: Text(
                widget.allowAction ? kQaPrivacyNoticeRules : kQaPrivacyNotice,
                style: text.bodySmall?.copyWith(color: AppColors.textSecondary),
              ),
            ),
          ),
          const SizedBox(height: AppSpacing.md),
          Text('Câu hỏi gợi ý', style: text.titleSmall),
          const SizedBox(height: AppSpacing.xs),
          // Full-width, wrapping buttons: chips cannot wrap a long
          // Vietnamese question and overflow at 320 dp.
          for (final (q, intent) in suggestions)
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.xs),
              child: OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  alignment: Alignment.centerLeft,
                  minimumSize: const Size.fromHeight(48),
                  padding: const EdgeInsets.symmetric(
                      horizontal: AppSpacing.sm, vertical: AppSpacing.xs),
                ),
                icon: const Icon(Icons.chat_bubble_outline, size: 18),
                label: Text(q, textAlign: TextAlign.start),
                onPressed: busy
                    ? null
                    : () {
                        _controller.text = q;
                        setState(() {
                          _intent = intent;
                          _autoPicked = null;
                        });
                        _ask(q, intent);
                      },
              ),
            ),
          const SizedBox(height: AppSpacing.md),
          Text('Loại câu hỏi', style: text.titleSmall),
          const SizedBox(height: AppSpacing.xxs),
          for (final i in _intents)
            _IntentOption(
              intent: i,
              selected: _intent == i,
              onSelect: busy
                  ? null
                  : () => setState(() {
                        _intent = i;
                        _intentChosen = true;
                        _autoPicked = null;
                      }),
            ),
          const SizedBox(height: AppSpacing.md),
          TextField(
            key: const Key('season-question-input'),
            controller: _controller,
            enabled: !busy,
            maxLength: 2000,
            minLines: 2,
            maxLines: 5,
            textInputAction: TextInputAction.send,
            onChanged: _onChanged,
            onSubmitted: (v) => _ask(v, _intent),
            scrollPadding: const EdgeInsets.only(bottom: 160),
            decoration: const InputDecoration(
              labelText: 'Câu hỏi của bạn',
              hintText: 'Ví dụ: Vụ này còn thiếu dữ liệu gì?',
            ),
          ),
          if (_autoPicked != null)
            Text(
              'Đã chọn loại câu hỏi “${_autoPicked!.label}” theo nội dung câu hỏi. Bạn có thể đổi.',
              style: text.bodySmall?.copyWith(color: AppColors.textSecondary),
            ),
          const SizedBox(height: AppSpacing.sm),
          ValueListenableBuilder<TextEditingValue>(
            valueListenable: _controller,
            builder: (context, value, _) => PrimaryButton(
              label: busy ? 'Đang trả lời…' : 'Gửi câu hỏi',
              icon: Icons.send_outlined,
              loading: busy,
              onPressed: busy || value.text.trim().isEmpty
                  ? null
                  : () => _ask(value.text, _intent),
            ),
          ),
          const SizedBox(height: AppSpacing.lg),
          _result(context),
        ],
      ),
    );
  }

  Widget _result(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return switch (_view) {
      _Idle() => const SizedBox.shrink(),
      _Loading() => Semantics(
          liveRegion: true,
          child: LoadingState(message: 'Đang soạn câu trả lời…'),
        ),
      _Failed(:final question, :final intent, :final error) => AppCard(
          key: const Key('season-question-error'),
          variant: AppCardVariant.highlight,
          child: Semantics(
            liveRegion: true,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(children: [
                  const ExcludeSemantics(
                      child: Icon(Icons.error_outline, color: AppColors.error)),
                  const SizedBox(width: AppSpacing.xs),
                  Expanded(
                    child: Text(seasonQuestionFailureMessage(error),
                        style: text.bodyMedium),
                  ),
                ]),
                if (error.retryable) ...[
                  const SizedBox(height: AppSpacing.sm),
                  SecondaryButton(
                    label: 'Thử lại',
                    icon: Icons.refresh,
                    expanded: true,
                    onPressed: () => _ask(question, intent),
                  ),
                ],
              ],
            ),
          ),
        ),
      _Answered(:final question, :final answer) =>
        _AnswerCard(question: question, answer: answer),
    };
  }
}

class _IntentOption extends StatelessWidget {
  const _IntentOption(
      {required this.intent, required this.selected, required this.onSelect});
  final SeasonQuestionIntent intent;
  final bool selected;
  final VoidCallback? onSelect;

  @override
  Widget build(BuildContext context) => Semantics(
        selected: selected,
        inMutuallyExclusiveGroup: true,
        button: true,
        child: InkWell(
          onTap: onSelect,
          borderRadius: AppRadii.allField,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 48),
            child: Row(children: [
              ExcludeSemantics(
                child: Icon(
                  selected
                      ? Icons.radio_button_checked
                      : Icons.radio_button_unchecked,
                  color: selected ? AppColors.primary : AppColors.controlLine,
                ),
              ),
              const SizedBox(width: AppSpacing.sm),
              Expanded(
                  child: Text(intent.label,
                      style: Theme.of(context).textTheme.bodyLarge)),
            ]),
          ),
        ),
      );
}

/// Distinct trusted sources of the reference statistics an answer used.
List<String> referenceSources(List<SeasonQuestionFact> facts) {
  final out = <String>{};
  for (final f in facts) {
    if (!f.isReferenceStatistic) continue;
    final p = f.provenance;
    final flag = p['emission_flag'] == 'Estimated value'
        ? 'giá trị ước tính'
        : p['emission_flag'];
    final parts = [
      p['source'],
      p['dataset'],
      p['method'],
      flag,
      if (p['licence'] is String) 'giấy phép ${p['licence']}',
    ].whereType<String>().where((s) => s.isNotEmpty).toList();
    if (parts.isNotEmpty) out.add(parts.join(' · '));
  }
  return out.toList();
}

class _AnswerCard extends StatelessWidget {
  const _AnswerCard({required this.question, required this.answer});
  final String question;
  final SeasonQuestionAnswer answer;

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    final intentLabel =
        SeasonQuestionIntent.fromWire(answer.intent)?.label ?? answer.intent;
    final statSources = referenceSources(answer.facts);
    final kindLabel = seasonAnswerKindLabel(answer.answerKind);
    final answerText = answer.answer ?? '';
    return AppCard(
      key: const Key('season-question-answer'),
      child: Semantics(
        liveRegion: true,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Câu hỏi: $question',
                style:
                    text.bodySmall?.copyWith(color: AppColors.textSecondary)),
            const SizedBox(height: AppSpacing.xs),
            Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const ExcludeSemantics(
                  child: Icon(Icons.verified_outlined,
                      size: 18, color: AppColors.primary)),
              const SizedBox(width: AppSpacing.xs),
              Expanded(
                child: Text(
                  [
                    answer.systemComposed
                        ? 'Hệ thống soạn — không dùng AI'
                        : 'Trợ lý AI viết',
                    'Loại: $intentLabel',
                    if (kindLabel != null) 'Nguồn trả lời: $kindLabel',
                  ].join(' · '),
                  style: text.labelMedium?.copyWith(color: AppColors.primary),
                ),
              ),
            ]),
            const SizedBox(height: AppSpacing.md),
            // Round 21: an insufficient answer IS the server's explanation (the
            // web shows the same text); the reason code's wording is only a
            // fallback, so no second, possibly different notice sits above it.
            if (answer.insufficient)
              Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const ExcludeSemantics(
                    child:
                        Icon(Icons.info_outline, color: AppColors.warningText)),
                const SizedBox(width: AppSpacing.xs),
                Expanded(
                  child: SelectableText(
                    answerText.isNotEmpty
                        ? answerText
                        : seasonQuestionInsufficientMessage(
                            answer.insufficientReason),
                    style:
                        text.bodyLarge?.copyWith(color: AppColors.warningText),
                  ),
                ),
              ])
            else if (answerText.isNotEmpty)
              SelectableText(answerText, style: text.bodyLarge),
            if (answer.storedRecommendations.isNotEmpty) ...[
              const SizedBox(height: AppSpacing.md),
              Text('Khuyến nghị đã lưu của hệ thống quy tắc',
                  style: text.titleSmall),
              for (final r in answer.storedRecommendations)
                Padding(
                  padding: const EdgeInsets.only(top: AppSpacing.xs),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('• ${r.title}', style: text.bodyMedium),
                      if (r.reason != null && r.reason!.isNotEmpty)
                        Text(r.reason!, style: text.bodySmall),
                      if (r.co2eBeforeKg != null && r.co2eAfterKg != null)
                        Text(
                          'Carbon Engine ước tính: ${vnNumber(r.co2eBeforeKg!)} → ${vnNumber(r.co2eAfterKg!)} kg CO2e',
                          style: text.bodySmall
                              ?.copyWith(color: AppColors.textSecondary),
                        ),
                    ],
                  ),
                ),
              const SizedBox(height: AppSpacing.xs),
              Text(
                'Gợi ý tham khảo do hệ thống quy tắc tính từ dữ liệu đã ghi nhận, không phải khuyến nghị canh tác chính thức.',
                style: text.bodySmall?.copyWith(color: AppColors.textSecondary),
              ),
            ],
            if (answer.systemComposed) ...[
              const SizedBox(height: AppSpacing.sm),
              Text(
                'Hệ thống tự soạn từ số liệu đã ghi nhận, không dùng mô hình AI. Đây là câu trả lời theo mẫu cố định của loại câu hỏi đã chọn.',
                style: text.bodySmall?.copyWith(color: AppColors.textSecondary),
              ),
            ],
            if (answer.limitations.isNotEmpty) ...[
              const SizedBox(height: AppSpacing.md),
              Text('Giới hạn', style: text.titleSmall),
              for (final l in answer.limitations)
                Padding(
                  padding: const EdgeInsets.only(top: AppSpacing.xxs),
                  child: Text('• $l', style: text.bodySmall),
                ),
            ],
            if (statSources.isNotEmpty) ...[
              const SizedBox(height: AppSpacing.md),
              Text('Nguồn số liệu thống kê', style: text.titleSmall),
              for (final s in statSources)
                Padding(
                  padding: const EdgeInsets.only(top: AppSpacing.xxs),
                  child: Text(s, style: text.bodySmall),
                ),
            ],
            if (answer.citations.isNotEmpty) ...[
              const SizedBox(height: AppSpacing.md),
              Text('Nguồn tài liệu', style: text.titleSmall),
              for (final c in answer.citations)
                Padding(
                  padding: const EdgeInsets.only(top: AppSpacing.xs),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const ExcludeSemantics(
                          child: Icon(Icons.menu_book_outlined,
                              size: 18, color: AppColors.primary)),
                      const SizedBox(width: AppSpacing.xs),
                      Expanded(
                        child: Text(
                          [
                            c.title,
                            if (c.section != null && c.section!.isNotEmpty)
                              c.section!,
                            _sourceTypeLabels[c.sourceType] ?? c.sourceType,
                          ].join(' · '),
                          style: text.bodySmall,
                        ),
                      ),
                    ],
                  ),
                ),
            ] else ...[
              const SizedBox(height: AppSpacing.md),
              Text(
                  seasonQuestionNoCitationText(
                      evidenceRequired: answer.evidenceRequired,
                      answerKind: answer.answerKind),
                  key: const Key('season-question-no-citation'),
                  style:
                      text.bodySmall?.copyWith(color: AppColors.textSecondary)),
            ],
          ],
        ),
      ),
    );
  }
}
