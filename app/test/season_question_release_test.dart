import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:agricarbon_app/design/design.dart';
import 'package:agricarbon_app/screens/season_question_screen.dart';
import 'package:agricarbon_app/services/me_service.dart';
import 'package:agricarbon_app/services/read_api.dart';
import 'package:agricarbon_app/services/season_question_api.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

const _season = '11111111-1111-4111-8111-111111111111';

Map<String, dynamic> _answerJson({
  String intent = 'explain',
  List<Map<String, dynamic>> facts = const [],
  List<Map<String, dynamic>> signals = const [],
  List<Map<String, dynamic>> citations = const [],
}) =>
    {
      'status': 'generated',
      'intent': intent,
      'mode': 'ask',
      'crop_season_id': _season,
      'answer': 'Vụ đã ghi 3 hoạt động.',
      'insufficient_reason': null,
      'limitations': ['Chỉ dựa trên dữ liệu đã đồng bộ.'],
      'citations': citations,
      'trusted_facts': facts,
      'signals': signals,
      'recommendations': [],
      'provenance': {
        'answer_source': 'system_composed',
        'llm_calls': 0,
        'persisted': false
      },
    };

const _faoFact = {
  'fact_id': 'reference.faostat_vn_rice.2019.ch4_kt',
  'kind': 'reference_statistic',
  'value': 1315.193,
  'unit': 'kt CH4',
  'provenance': {
    'source': 'FAOSTAT (FAO)',
    'dataset': 'FAOSTAT Emissions totals, rice cultivation, Viet Nam (M49 704)',
    'method': 'FAO TIER 1',
    'emission_flag': 'Estimated value',
    'licence': 'CC BY 4.0',
  },
};

const _signal = {
  'rule_code': 'AWD_SWITCH',
  'type': 'optimization',
  'title': 'Chuyển sang tưới ướt khô xen kẽ (AWD)',
  'reason': 'Vụ đang ngập liên tục.',
  'co2e_total_kg_before': 5123.4,
  'co2e_total_kg_after': 3480.0,
};

http.Response _json(Object body, int status, {Map<String, String>? headers}) =>
    http.Response.bytes(utf8.encode(jsonEncode(body)), status,
        headers: {'content-type': 'application/json', ...?headers});

Future<Object> _failureOf(SeasonQuestionRequest r) async {
  try {
    await r.future;
    return 'no error';
  } catch (e) {
    return e;
  }
}

SeasonQuestionApi _api(MockClientHandler handler,
        {String? token = 'tkn', Duration? timeout}) =>
    SeasonQuestionApi(() => token,
        clientFactory: () => MockClient(handler),
        baseUrl: 'https://api.test',
        timeout: timeout ?? const Duration(seconds: 45));

/// Hand-driven asker: each ask() returns a request the test completes.
class _FakeAsker implements SeasonQuestionAsker {
  final calls = <(String, String, SeasonQuestionIntent)>[];
  final pending = <Completer<SeasonQuestionAnswer>>[];
  int cancels = 0;

  @override
  SeasonQuestionRequest ask(String cropSeasonId,
      {required String question, required SeasonQuestionIntent intent}) {
    calls.add((cropSeasonId, question, intent));
    final c = Completer<SeasonQuestionAnswer>();
    pending.add(c);
    return SeasonQuestionRequest(c.future, () {
      cancels++;
      if (!c.isCompleted) c.completeError(const SeasonQuestionCancelled());
    });
  }
}

class _Scope extends ChangeNotifier {
  String? user = 'u1';
  void switchTo(String? u) {
    user = u;
    notifyListeners();
  }
}

Finder _chip(String text) => find.widgetWithText(OutlinedButton, text);

Widget _host(Widget child) =>
    MaterialApp(theme: AgriCarbonTheme.light(), home: child);

MeProfile _me({bool qa = true, bool rules = false}) => MeProfile(
    userId: 'u1',
    fullName: null,
    roles: const ['farmer'],
    aiQaAvailable: qa,
    aiQaRuleRecommendations: rules);

void main() {
  group('release gate', () {
    test('build switch is OFF unless the define is set', () {
      expect(kSeasonQuestionsBuildEnabled, isFalse);
    });

    test('entry needs the build switch AND the server verdict', () {
      expect(seasonQuestionsAvailable(buildEnabled: true, me: _me()), isTrue);
      expect(seasonQuestionsAvailable(buildEnabled: false, me: _me()), isFalse);
      expect(seasonQuestionsAvailable(buildEnabled: true, me: _me(qa: false)),
          isFalse);
      expect(seasonQuestionsAvailable(buildEnabled: true, me: null), isFalse);
    });

    test('action intent only for an account listed for rule recommendations',
        () {
      expect(
          seasonRuleRecommendationsAvailable(
              buildEnabled: true, me: _me(rules: true)),
          isTrue);
      expect(seasonRuleRecommendationsAvailable(buildEnabled: true, me: _me()),
          isFalse);
      expect(
          seasonRuleRecommendationsAvailable(
              buildEnabled: true, me: _me(qa: false, rules: true)),
          isFalse);
      expect(
          seasonRuleRecommendationsAvailable(
              buildEnabled: false, me: _me(rules: true)),
          isFalse);
    });
  });

  group('MeService capability parsing (fails closed)', () {
    Future<MeProfile> fetch(Map<String, dynamic> extra) =>
        MeService(ReadApi(() => 'tkn',
            httpClient: MockClient((_) async =>
                _json({'user_id': 'u1', 'roles': [], ...extra}, 200)))).fetch();

    test('absent fields mean no capability', () async {
      final me = await fetch({});
      expect(me.aiQaAvailable, isFalse);
      expect(me.aiQaRuleRecommendations, isFalse);
    });
    test('only boolean true counts', () async {
      final me = await fetch(
          {'ai_qa_available': 'true', 'ai_qa_rule_recommendations': 1});
      expect(me.aiQaAvailable, isFalse);
      expect(me.aiQaRuleRecommendations, isFalse);
    });
    test('rule capability needs Q&A availability', () async {
      expect(
          (await fetch({
            'ai_qa_available': false,
            'ai_qa_rule_recommendations': true
          }))
              .aiQaRuleRecommendations,
          isFalse);
      final both = await fetch(
          {'ai_qa_available': true, 'ai_qa_rule_recommendations': true});
      expect(both.aiQaAvailable, isTrue);
      expect(both.aiQaRuleRecommendations, isTrue);
    });
  });

  group('SeasonQuestionApi', () {
    test('sends only question + intent with the bearer token', () async {
      late http.Request seen;
      final a = await _api((r) async {
        seen = r;
        return _json(_answerJson(facts: [_faoFact], signals: [_signal]), 200);
      })
          .ask(_season,
              question: 'Hỏi?', intent: SeasonQuestionIntent.recommend)
          .future;
      expect(seen.url.path, '/v1/crop-seasons/$_season/questions');
      expect(seen.headers['Authorization'], 'Bearer tkn');
      expect(
          jsonDecode(seen.body), {'question': 'Hỏi?', 'intent': 'recommend'});
      expect(a.llmCalls, 0);
      expect(a.systemComposed, isTrue);
      expect(a.facts.single.isReferenceStatistic, isTrue);
      expect(a.storedRecommendations.single.ruleCode, 'AWD_SWITCH');
      expect(a.storedRecommendations.single.co2eAfterKg, 3480.0);
    });

    test('429 carries Retry-After', () async {
      final e = await _failureOf(_api((_) async => _json(
              {
                'detail': {
                  'error': {'code': 'question_rate_limited'}
                }
              },
              429,
              headers: {'retry-after': '56'}))
          .ask(_season, question: 'q', intent: SeasonQuestionIntent.explain));
      expect(e, isA<SeasonQuestionException>());
      e as SeasonQuestionException;
      expect(e.failure, SeasonQuestionFailure.quota);
      expect(e.retryAfterSeconds, 56);
      expect(e.retryable, isFalse);
      expect(seasonQuestionFailureMessage(e), contains('56 giây'));
    });

    for (final (status, code, failure) in [
      (503, 'action_tier_disabled', SeasonQuestionFailure.actionUnavailable),
      (503, 'question_timeout', SeasonQuestionFailure.timeout),
      (403, 'question_not_enabled', SeasonQuestionFailure.notEnabled),
      (503, 'backend_not_configured', SeasonQuestionFailure.disabled),
      (404, 'not_found', SeasonQuestionFailure.notFound),
      (401, 'unauthorized', SeasonQuestionFailure.unauthenticated),
      (500, 'internal', SeasonQuestionFailure.server),
    ]) {
      test('$status $code -> $failure', () async {
        final e = await _failureOf(_api((_) async => _json({
                  'detail': {
                    'error': {'code': code}
                  }
                }, status))
            .ask(_season, question: 'q', intent: SeasonQuestionIntent.explain));
        expect((e as SeasonQuestionException).failure, failure);
      });
    }

    test('offline -> offline, never the socket text', () async {
      final e = await _failureOf(
          _api((_) async => throw const SocketException('https://secret.host'))
              .ask(_season,
                  question: 'q', intent: SeasonQuestionIntent.explain));
      expect((e as SeasonQuestionException).failure,
          SeasonQuestionFailure.offline);
      expect(seasonQuestionFailureMessage(e), isNot(contains('secret')));
    });

    test('client timeout -> timeout, retryable', () async {
      final e = await _failureOf(_api((_) => Completer<http.Response>().future,
              timeout: const Duration(milliseconds: 20))
          .ask(_season, question: 'q', intent: SeasonQuestionIntent.explain));
      expect((e as SeasonQuestionException).failure,
          SeasonQuestionFailure.timeout);
      expect(e.retryable, isTrue);
    });

    test('signed out -> unauthenticated, no request', () async {
      var calls = 0;
      final e = await _failureOf(_api((_) async {
        calls++;
        return _json({}, 200);
      }, token: null)
          .ask(_season, question: 'q', intent: SeasonQuestionIntent.explain));
      expect((e as SeasonQuestionException).failure,
          SeasonQuestionFailure.unauthenticated);
      expect(calls, 0);
    });
  });

  test('vnNumber', () {
    expect(vnNumber(5123.4), '5.123,4');
    expect(vnNumber(3480), '3.480');
    expect(vnNumber(0.04), '0');
  });

  group('screen', () {
    testWidgets('READ-only account: approved notice, no action intent',
        (tester) async {
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: _FakeAsker(), cropSeasonId: _season, seasonLabel: 'DX')));
      expect(find.text(kQaPrivacyNotice), findsOneWidget);
      expect(find.text('Gợi ý hành động'), findsNothing);
      expect(find.text(kSeasonActionSuggestion.$1), findsNothing);
    });

    testWidgets(
        'rule account: rules notice + action intent, recommendations shown',
        (tester) async {
      final asker = _FakeAsker();
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: asker,
          cropSeasonId: _season,
          seasonLabel: 'DX',
          allowAction: true)));
      expect(find.text(kQaPrivacyNoticeRules), findsOneWidget);
      expect(kQaPrivacyNoticeRules,
          isNot(contains('chưa cung cấp khuyến nghị canh tác tự động')));
      expect(find.text('Gợi ý hành động'), findsOneWidget);
      await tester.ensureVisible(_chip(kSeasonActionSuggestion.$1));
      await tester.tap(_chip(kSeasonActionSuggestion.$1));
      await tester.pump();
      expect(asker.calls.single.$3, SeasonQuestionIntent.recommend);
      expect(find.text('Đang soạn câu trả lời…'), findsOneWidget);
      asker.pending.single.complete(SeasonQuestionAnswer.fromJson(
          _answerJson(intent: 'recommend', signals: [_signal])));
      await tester.pumpAndSettle();
      expect(
          find.text('Khuyến nghị đã lưu của hệ thống quy tắc'), findsOneWidget);
      expect(find.textContaining('5.123,4 → 3.480 kg CO2e'), findsOneWidget);
    });

    testWidgets(
        'typed action question is not routed to recommend for READ-only',
        (tester) async {
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: _FakeAsker(), cropSeasonId: _season, seasonLabel: 'DX')));
      await tester.enterText(find.byKey(const Key('season-question-input')),
          'Tôi nên làm gì để giảm phát thải?');
      await tester.pump();
      expect(find.textContaining('Gợi ý hành động'), findsNothing);
    });

    testWidgets(
        'Round 21: a rule recommendation never shows "no approved document"',
        (tester) async {
      final asker = _FakeAsker();
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: asker,
          cropSeasonId: _season,
          seasonLabel: 'DX',
          allowAction: true)));
      await tester.ensureVisible(_chip(kSeasonActionSuggestion.$1));
      await tester.tap(_chip(kSeasonActionSuggestion.$1));
      await tester.pump();
      asker.pending.single.complete(SeasonQuestionAnswer.fromJson({
        ..._answerJson(intent: 'recommend', signals: [_signal]),
        'answer':
            'Dưới đây là các khuyến nghị do hệ thống quy tắc của Carbon Engine.',
        'answer_kind': 'carbon_engine',
        'evidence_required': false,
      }));
      await tester.pumpAndSettle();
      expect(find.textContaining('Chưa có tài liệu đã duyệt'), findsNothing);
      expect(
          find.textContaining('Nguồn trả lời: Carbon Engine'), findsOneWidget);
      expect(
          find.text(
              'Câu trả lời lấy từ kết quả của Carbon Engine, không cần trích dẫn tài liệu.'),
          findsOneWidget);
    });

    testWidgets(
        'Round 21: an insufficient answer is shown once, without a second notice',
        (tester) async {
      final asker = _FakeAsker();
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: asker, cropSeasonId: _season, seasonLabel: 'DX')));
      await tester.ensureVisible(_chip(kSeasonQuestionSuggestions.first.$1));
      await tester.tap(_chip(kSeasonQuestionSuggestions.first.$1));
      await tester.pump();
      // An older server's out-of-scope answer: reason code != the answer text.
      asker.pending.single.complete(SeasonQuestionAnswer.fromJson({
        ..._answerJson(intent: 'recommend'),
        'status': 'insufficient_evidence',
        'insufficient_reason': 'no_evidence_retrieved',
        'answer': 'Câu hỏi này nằm ngoài phạm vi.',
      }));
      await tester.pumpAndSettle();
      expect(find.text('Câu hỏi này nằm ngoài phạm vi.'), findsOneWidget);
      expect(find.text('Chưa có tài liệu đã duyệt đủ để trả lời câu hỏi này.'),
          findsNothing);
    });

    test('Round 21: answer_kind / evidence_required, and an older server body',
        () {
      SeasonQuestionAnswer parse(Map<String, dynamic> extra,
              {String intent = 'explain',
              List<Map<String, dynamic>> signals = const []}) =>
          SeasonQuestionAnswer.fromJson(
              {..._answerJson(intent: intent, signals: signals), ...extra});
      final evidence =
          parse({'answer_kind': 'knowledge', 'evidence_required': true});
      expect(evidence.answerKind, 'knowledge');
      expect(evidence.evidenceRequired, isTrue);
      expect(parse({'answer_kind': 'bogus'}).answerKind, isNull);
      expect(parse({}, intent: 'data_gap').answerKind, 'season_data');
      expect(parse({}, intent: 'evidence').evidenceRequired, isTrue);
      final rules = parse({}, intent: 'recommend', signals: [_signal]);
      expect(rules.answerKind, 'carbon_engine');
      expect(rules.evidenceRequired, isFalse);
      expect(
          seasonQuestionNoCitationText(
              evidenceRequired: true, answerKind: 'carbon_engine'),
          'Chưa có tài liệu đã duyệt nào khớp với câu hỏi này.');
      expect(
          seasonQuestionNoCitationText(
              evidenceRequired: false, answerKind: 'season_data'),
          contains('nhật ký canh tác'));
    });

    test('insufficient reasons are shown as text, never as a code', () {
      expect(seasonQuestionInsufficientMessage('no_evidence_retrieved'),
          startsWith('Chưa có tài liệu đã duyệt'));
      expect(seasonQuestionInsufficientMessage('no_rule_signal'),
          contains('chưa có khuyến nghị'));
      for (final code in ['no_comparison_basis', 'generator_declined', null]) {
        expect(seasonQuestionInsufficientMessage(code), isNot(contains('_')));
      }
    });

    testWidgets('FAOSTAT suggestion is hidden unless the build enables it',
        (tester) async {
      expect(kReferenceStatisticsBuildEnabled, isFalse);
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: _FakeAsker(), cropSeasonId: _season, seasonLabel: 'DX')));
      expect(_chip(kFaostatSuggestion.$1), findsNothing);
      expect(_chip(kSeasonQuestionSuggestions.first.$1), findsOneWidget);
    });

    testWidgets('FAOSTAT answer shows the statistics source block',
        (tester) async {
      final asker = _FakeAsker();
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: asker,
          cropSeasonId: _season,
          seasonLabel: 'DX',
          referenceStatistics: true)));
      await tester.ensureVisible(_chip(kFaostatSuggestion.$1));
      await tester.tap(_chip(kFaostatSuggestion.$1));
      await tester.pump();
      asker.pending.single.complete(
          SeasonQuestionAnswer.fromJson(_answerJson(facts: [_faoFact])));
      await tester.pumpAndSettle();
      expect(find.text('Nguồn số liệu thống kê'), findsOneWidget);
      expect(find.textContaining('giá trị ước tính · giấy phép CC BY 4.0'),
          findsOneWidget);
      expect(
          find.text('Câu trả lời này không trích dẫn tài liệu.'), findsNothing);
    });

    testWidgets('429: wait message, no retry; timeout: retry asks again',
        (tester) async {
      final asker = _FakeAsker();
      await tester.pumpWidget(_host(SeasonQuestionScreen(
          asker: asker, cropSeasonId: _season, seasonLabel: 'DX')));
      await tester.tap(_chip(kSeasonQuestionSuggestions.first.$1));
      await tester.pump();
      asker.pending.last.completeError(const SeasonQuestionException(
          SeasonQuestionFailure.quota,
          statusCode: 429,
          retryAfterSeconds: 40));
      await tester.pumpAndSettle();
      expect(find.textContaining('40 giây'), findsOneWidget);
      expect(find.text('Thử lại'), findsNothing);

      await tester.tap(_chip(kSeasonQuestionSuggestions.first.$1));
      await tester.pump();
      asker.pending.last.completeError(
          const SeasonQuestionException(SeasonQuestionFailure.timeout));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('Thử lại'));
      await tester.tap(find.text('Thử lại'));
      await tester.pump();
      expect(asker.calls.length, 3);
    });

    testWidgets('account switch or sign-out closes the screen and cancels',
        (tester) async {
      final scope = _Scope();
      final asker = _FakeAsker();
      await tester.pumpWidget(_host(Builder(
          builder: (context) => Scaffold(
                body: TextButton(
                  onPressed: () => Navigator.of(context).push(MaterialPageRoute(
                      builder: (_) => SeasonQuestionScreen(
                          asker: asker,
                          cropSeasonId: _season,
                          seasonLabel: 'DX',
                          scope: scope,
                          scopeKey: () => scope.user))),
                  child: const Text('open'),
                ),
              ))));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      await tester.tap(_chip(kSeasonQuestionSuggestions.first.$1));
      await tester.pump();
      scope.switchTo('u2');
      await tester.pumpAndSettle();
      expect(find.byType(SeasonQuestionScreen), findsNothing);
      expect(asker.cancels, 1);
    });

    testWidgets(
        '320 dp, large text, keyboard open: no overflow, input reachable',
        (tester) async {
      tester.view.physicalSize = const Size(320, 640);
      tester.view.devicePixelRatio = 1;
      tester.view.viewInsets = const FakeViewPadding(bottom: 300);
      addTearDown(tester.view.reset);
      await tester.pumpWidget(MediaQuery(
        data: const MediaQueryData(
            size: Size(320, 640), textScaler: TextScaler.linear(1.5)),
        child: _host(SeasonQuestionScreen(
            asker: _FakeAsker(),
            cropSeasonId: _season,
            seasonLabel: 'DX',
            allowAction: true)),
      ));
      await tester.pumpAndSettle();
      await tester
          .ensureVisible(find.byKey(const Key('season-question-input')));
      await tester.enterText(
          find.byKey(const Key('season-question-input')), 'Vụ này thế nào?');
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    });
  });
}
