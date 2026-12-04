import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import '../config.dart';

/// Question intents, same wire values and labels as the web panel
/// (web-dashboard/src/features/aiQuestions.tsx). `recommend` is offered only to
/// an account whose `GET /v1/me` says `ai_qa_rule_recommendations: true`: the
/// server answers it WITHOUT a model, from the Carbon Engine's stored rule
/// recommendations, and refuses it (503 `action_tier_disabled`) for everyone
/// else. `what_if` is never sent by the app.
enum SeasonQuestionIntent {
  explain('explain', 'Giải thích vụ'),
  dataGap('data_gap', 'Dữ liệu còn thiếu'),
  evidence('evidence', 'Tài liệu tham khảo'),
  compare('compare', 'So sánh'),
  recommend('recommend', 'Gợi ý hành động');

  const SeasonQuestionIntent(this.wire, this.label);
  final String wire;
  final String label;

  static const readIntents = [explain, dataGap, evidence, compare];

  static SeasonQuestionIntent? fromWire(String? value) {
    for (final i in values) {
      if (i.wire == value) return i;
    }
    return null;
  }
}

class SeasonQuestionCitation {
  const SeasonQuestionCitation({
    required this.title,
    required this.sourceType,
    this.section,
    this.documentVersion,
  });
  final String title;
  final String sourceType;
  final String? section;
  final String? documentVersion;
}

class SeasonQuestionFact {
  const SeasonQuestionFact(
      {required this.kind, this.value, this.unit, this.provenance = const {}});
  final String kind;
  final Object? value;
  final String? unit;

  /// Source description of a fact (FAOSTAT: source, dataset, method, flag,
  /// licence, attribution, derivation). Shown as text only, never computed on.
  final Map<String, Object?> provenance;

  bool get isReferenceStatistic => kind == 'reference_statistic';
}

/// One stored rule recommendation (M05 `season_recommendations`), as the server
/// returns it in `signals`. The app shows it; it never creates or edits one.
class SeasonStoredRecommendation {
  const SeasonStoredRecommendation({
    required this.ruleCode,
    required this.title,
    this.category,
    this.reason,
    this.co2eBeforeKg,
    this.co2eAfterKg,
  });
  final String ruleCode;
  final String title;
  final String? category;
  final String? reason;
  final double? co2eBeforeKg;
  final double? co2eAfterKg;
}

/// One server answer, as returned. The app computes nothing from it.
class SeasonQuestionAnswer {
  const SeasonQuestionAnswer({
    required this.status,
    required this.intent,
    required this.cropSeasonId,
    required this.systemComposed,
    this.llmCalls = 0,
    this.answer,
    this.insufficientReason,
    this.limitations = const [],
    this.citations = const [],
    this.facts = const [],
    this.storedRecommendations = const [],
    this.answerKind,
    this.evidenceRequired = false,
  });

  /// `generated` | `insufficient_evidence` | `needs_clarification`.
  final String status;
  final String intent;
  final String cropSeasonId;
  final String? answer;
  final String? insufficientReason;
  final List<String> limitations;
  final List<SeasonQuestionCitation> citations;
  final List<SeasonQuestionFact> facts;
  final List<SeasonStoredRecommendation> storedRecommendations;

  /// `provenance.answer_source == system_composed` (no model was called).
  final bool systemComposed;
  final int llmCalls;

  /// Round 21: where the answer comes from: `season_data` (farm journal),
  /// `carbon_engine` (Carbon Engine results and its stored rule
  /// recommendations), `knowledge` (approved documents) or
  /// `reference_statistics` (public statistics); null when unknown.
  final String? answerKind;

  /// True only when approved documents are a condition of THIS answer: only
  /// then may the card say that no approved document matched.
  final bool evidenceRequired;

  bool get insufficient => status != 'generated';

  static const _answerKinds = {
    'season_data',
    'carbon_engine',
    'knowledge',
    'reference_statistics'
  };

  /// A server older than Round 21 sends no `answer_kind`: the same rule as
  /// backend `rag_qa.ANSWER_KINDS` (and web `questions.ts`).
  static String? _fallbackKind(String intent, {required bool ruleOnly}) =>
      switch (intent) {
        'data_gap' => 'season_data',
        'explain' || 'compare' || 'what_if' => 'carbon_engine',
        'evidence' => 'knowledge',
        'recommend' => ruleOnly ? 'carbon_engine' : 'knowledge',
        _ => null,
      };

  static SeasonQuestionAnswer fromJson(Map<String, dynamic> json) {
    List<Map<String, dynamic>> maps(Object? v) => v is List
        ? v.whereType<Map<String, dynamic>>().toList()
        : const <Map<String, dynamic>>[];
    double? number(Object? v) => v is num ? v.toDouble() : null;
    final provenance = json['provenance'];
    final systemComposed =
        provenance is! Map || provenance['answer_source'] != 'model_generated';
    final intent = (json['intent'] as String?) ?? '';
    final rawKind = json['answer_kind'];
    final String? answerKind = _answerKinds.contains(rawKind)
        ? rawKind as String
        : json.containsKey('answer_kind')
            ? null
            : _fallbackKind(intent,
                ruleOnly: systemComposed && maps(json['signals']).isNotEmpty);
    return SeasonQuestionAnswer(
      answerKind: answerKind,
      evidenceRequired: json['evidence_required'] is bool
          ? json['evidence_required'] as bool
          : answerKind == 'knowledge',
      status: (json['status'] as String?) ?? 'insufficient_evidence',
      intent: intent,
      cropSeasonId: (json['crop_season_id'] as String?) ?? '',
      answer: json['answer'] as String?,
      insufficientReason: json['insufficient_reason'] as String?,
      limitations: (json['limitations'] is List)
          ? (json['limitations'] as List).whereType<String>().toList()
          : const [],
      citations: [
        for (final c in maps(json['citations']))
          SeasonQuestionCitation(
            title: (c['title'] as String?) ?? '',
            sourceType: (c['source_type'] as String?) ?? '',
            section: c['section'] as String?,
            documentVersion: c['document_version'] as String?,
          ),
      ],
      facts: [
        for (final f in maps(json['trusted_facts']))
          SeasonQuestionFact(
            kind: (f['kind'] as String?) ?? '',
            value: f['value'],
            unit: f['unit'] as String?,
            provenance: f['provenance'] is Map
                ? Map<String, Object?>.from(f['provenance'] as Map)
                : const {},
          ),
      ],
      storedRecommendations: [
        for (final s in maps(json['signals']))
          if (s['rule_code'] is String)
            SeasonStoredRecommendation(
              ruleCode: s['rule_code'] as String,
              title: (s['title'] as String?) ?? (s['rule_code'] as String),
              category: s['category'] as String?,
              reason: s['reason'] as String?,
              co2eBeforeKg: number(s['co2e_total_kg_before']),
              co2eAfterKg: number(s['co2e_total_kg_after']),
            ),
      ],
      systemComposed: systemComposed,
      llmCalls: provenance is Map && provenance['llm_calls'] is int
          ? provenance['llm_calls'] as int
          : 0,
    );
  }
}

enum SeasonQuestionFailure {
  offline,
  timeout,
  unauthenticated,
  notFound,
  notEnabled,
  actionUnavailable,
  invalid,
  disabled,
  generationUnavailable,
  citationBlocked,
  quota,
  server,
}

class SeasonQuestionException implements Exception {
  const SeasonQuestionException(this.failure,
      {this.statusCode, this.retryAfterSeconds});
  final SeasonQuestionFailure failure;
  final int? statusCode;

  /// 429 only: seconds until the account may ask again (`Retry-After`).
  final int? retryAfterSeconds;

  /// Retry makes sense only for transient failures.
  bool get retryable => switch (failure) {
        SeasonQuestionFailure.offline ||
        SeasonQuestionFailure.timeout ||
        SeasonQuestionFailure.citationBlocked ||
        SeasonQuestionFailure.server =>
          true,
        _ => false,
      };

  @override
  String toString() => 'SeasonQuestionException($failure, $statusCode)';
}

/// The request was cancelled by the caller (screen closed / new question).
class SeasonQuestionCancelled implements Exception {
  const SeasonQuestionCancelled();
}

/// A cancellable in-flight question.
class SeasonQuestionRequest {
  SeasonQuestionRequest(this.future, this._cancel);
  final Future<SeasonQuestionAnswer> future;
  final void Function() _cancel;
  void cancel() => _cancel();
}

abstract class SeasonQuestionAsker {
  SeasonQuestionRequest ask(
    String cropSeasonId, {
    required String question,
    required SeasonQuestionIntent intent,
  });
}

/// `POST /v1/crop-seasons/{id}/questions` (backend/api.py). Scope comes from
/// the JWT only; the body carries nothing but the question and intent. The
/// server keeps every gate (cohort, rate limit, 20 s deadline, tenant scope,
/// READ-only lock); this client only maps its answers to messages.
class SeasonQuestionApi implements SeasonQuestionAsker {
  SeasonQuestionApi(
    this._tokenProvider, {
    http.Client Function()? clientFactory,
    String? baseUrl,
    this.timeout = const Duration(seconds: 45),
  })  : _clientFactory = clientFactory ?? http.Client.new,
        _baseUrl = baseUrl ?? AppConfig.backendBaseUrl;

  final String? Function() _tokenProvider;
  final http.Client Function() _clientFactory;
  final String _baseUrl;
  final Duration timeout;

  @override
  SeasonQuestionRequest ask(
    String cropSeasonId, {
    required String question,
    required SeasonQuestionIntent intent,
  }) {
    // One client per request: closing it aborts the socket, which is how the
    // screen cancels a question when it is left.
    final client = _clientFactory();
    var cancelled = false;
    final completer = Completer<SeasonQuestionAnswer>();
    void settle(Object error) {
      if (!completer.isCompleted) completer.completeError(error);
    }

    () async {
      final token = _tokenProvider();
      if (token == null) {
        settle(const SeasonQuestionException(
            SeasonQuestionFailure.unauthenticated));
        return;
      }
      final uri = Uri.parse(
          '$_baseUrl/v1/crop-seasons/${Uri.encodeComponent(cropSeasonId)}/questions');
      try {
        final response = await client
            .post(uri,
                headers: {
                  'Authorization': 'Bearer $token',
                  'Accept': 'application/json',
                  'Content-Type': 'application/json',
                },
                body: jsonEncode({'question': question, 'intent': intent.wire}))
            .timeout(timeout);
        if (cancelled) return settle(const SeasonQuestionCancelled());
        final decoded = response.bodyBytes.isEmpty
            ? null
            : jsonDecode(utf8.decode(response.bodyBytes));
        final body =
            decoded is Map<String, dynamic> ? decoded : <String, dynamic>{};
        if (response.statusCode >= 200 && response.statusCode < 300) {
          if (!completer.isCompleted) {
            completer.complete(SeasonQuestionAnswer.fromJson(body));
          }
          return;
        }
        settle(SeasonQuestionException(_failureFor(response.statusCode, body),
            statusCode: response.statusCode,
            retryAfterSeconds: response.statusCode == 429
                ? int.tryParse(response.headers['retry-after'] ?? '')
                : null));
      } on TimeoutException {
        settle(cancelled
            ? const SeasonQuestionCancelled()
            : const SeasonQuestionException(SeasonQuestionFailure.timeout));
      } on FormatException {
        settle(cancelled
            ? const SeasonQuestionCancelled()
            : const SeasonQuestionException(SeasonQuestionFailure.server));
      } catch (_) {
        // Socket/client errors: never surface their text (may contain URLs).
        settle(cancelled
            ? const SeasonQuestionCancelled()
            : const SeasonQuestionException(SeasonQuestionFailure.offline));
      } finally {
        client.close();
      }
    }();

    return SeasonQuestionRequest(completer.future, () {
      if (cancelled) return;
      cancelled = true;
      client.close();
      settle(const SeasonQuestionCancelled());
    });
  }

  static SeasonQuestionFailure _failureFor(
      int status, Map<String, dynamic> body) {
    final detail = body['detail'];
    String? code;
    if (detail is Map) {
      final error = detail['error'];
      if (error is Map) code = error['code'] as String?;
      if (error is String) code = error;
    }
    switch (code) {
      case 'backend_not_configured':
        return SeasonQuestionFailure.disabled;
      case 'generation_unavailable':
        return SeasonQuestionFailure.generationUnavailable;
      case 'question_not_enabled':
        return SeasonQuestionFailure.notEnabled;
      case 'action_tier_disabled':
        return SeasonQuestionFailure.actionUnavailable;
      case 'question_timeout':
        return SeasonQuestionFailure.timeout;
    }
    return switch (status) {
      401 => SeasonQuestionFailure.unauthenticated,
      403 || 404 => SeasonQuestionFailure.notFound,
      422 => SeasonQuestionFailure.invalid,
      429 => SeasonQuestionFailure.quota,
      502 => SeasonQuestionFailure.citationBlocked,
      _ => SeasonQuestionFailure.server,
    };
  }
}
