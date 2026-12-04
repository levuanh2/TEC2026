"""D8 closure, strategy B: READ-tier answers are composed by trusted server code.

D8 (docs/rag/RAG_V1_ARCHITECTURE.md §11): an INFORMATIONAL answer has no recommendation slot,
but free text written by a model can still phrase advice ("Bạn nên rút nước định kỳ."), and no
keyword list can be a security boundary against that. Strategy B removes the free text instead
of trying to detect it: an INFORMATIONAL generation is never sent to a model. Its answer is
assembled here, from fixed Vietnamese sentences that only DESCRIBE, plus `{{fact:<id>}}`
placeholders and citations of retrieved chunks. The output then goes through the same schema,
citation, fact-reference, prose and intent-policy gates as any generator output, and the
trusted renderer substitutes the values. There is no path by which retrieved text, the
question or a model can add a sentence.

`CapabilityRoutedGenerator` is the only generator a composition root may hand to
`RagOrchestrator`: INFORMATIONAL -> `TrustedInformationalComposer` (always), ACTION_PRODUCING
-> the injected provider adapter, which Core V1 only reaches with WRITE authority (D1).
`test_rag_architecture.py` enforces both.

Known, accepted limitation: the answer does not paraphrase the question. A model that writes
READ-tier prose needs strategy C (a semantic policy guard with its own evaluation set).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .answers import GenerationInput
from .contracts import AnswerGenerator
from .errors import GenerationUnavailable
from .intents import GenerationCapability, RagIntent
from .models import EvidenceChunk, FactKind, GroundedFact
from .question_scope import TOPICS, fold, question_topics
from .reference import FIRST_YEAR_ID, LAST_YEAR_ID, PREFIX as REFERENCE_PREFIX, asked_years, year_fact_id

#: How many retrieved chunks an informational answer cites (the panel lists them).
MAX_CITED_CHUNKS = 3
#: How many comparison seasons/benchmarks a COMPARE answer names.
MAX_COMPARISONS = 3

LIMITATION_SYSTEM_COMPOSED = (
    "Câu trả lời được hệ thống soạn từ dữ liệu đã ghi nhận và tài liệu đã duyệt; đây không phải lời khuyên canh tác."
)
LIMITATION_NO_EVIDENCE = "Chưa có đoạn tài liệu đã duyệt nào khớp với câu hỏi này."
LIMITATION_NO_CARBON = "Vụ này chưa có kết quả tính phát thải đã lưu."
ANSWER_OUT_OF_SCOPE = ("Câu hỏi này nằm ngoài phạm vi số liệu đã ghi nhận và tài liệu đã duyệt của vụ "
                       "(hệ thống không trả lời về thuốc bảo vệ thực vật, thời tiết hay dữ liệu của đơn vị khác).")
ANSWER_UNCLEAR_TOPIC = ("Chưa xác định được câu hỏi hỏi về số liệu cụ thể nào; dưới đây là tóm tắt số liệu "
                        "đã ghi nhận của vụ. Có thể hỏi cụ thể về phát thải, sản lượng, nước tưới, phân bón, "
                        "chi phí hoặc trạng thái.")

LIMITATION_NATIONAL = (
    "Số liệu quốc gia lấy từ FAOSTAT của Tổ chức Lương thực và Nông nghiệp Liên Hợp Quốc (FAO), là giá trị "
    "ước tính theo phương pháp mặc định của FAO; đây không phải số liệu của vụ hay của hộ nào."
)
ANSWER_NATIONAL_UNAVAILABLE = "Hệ thống chưa nạp bộ số liệu thống kê quốc gia nên chưa trả lời được câu hỏi này."
#: Words that tie a national question back to the caller's own season ("so với vụ này").
_SEASON_MARKERS = ("vu nay", "vu cua", "vu lua cua", "ruong", "thua", "cua toi", "nha toi", "cua minh",
                   "cua ho", "cua nha")
#: Carbon Engine breakdown source -> what it is, in words (prose may hold no digit, so no CH4/N2O).
_BREAKDOWN_LABELS = {
    ("ch4_rice_cultivation", "ch4"): "khí mê-tan từ ruộng lúa ngập nước",
    ("n2o_fertilizer_direct", "n2o"): "khí nitơ ôxít từ phân đạm bón cho ruộng",
    ("straw_burning", "ch4"): "khí mê-tan do đốt rơm rạ",
    ("straw_burning", "n2o"): "khí nitơ ôxít do đốt rơm rạ",
}
_METHOD_SENTENCE = (
    "Carbon Engine tính theo phương pháp mặc định của IPCC cho canh tác lúa: khí mê-tan phụ thuộc chế độ nước, "
    "số ngày canh tác và cách xử lý rơm rạ; khí nitơ ôxít phụ thuộc lượng đạm bón."
)

_COMPLETENESS_LABELS = {
    "water": "lượng nước tưới",
    "fertilizer": "phân bón",
    "cost": "chi phí",
    "carbon": "kết quả tính phát thải",
}


def _p(fact_id: str) -> str:
    return "{{fact:" + fact_id + "}}"


class _Answer:
    def __init__(self, facts: Sequence[GroundedFact]) -> None:
        self._facts = {fact.fact_id: fact for fact in facts}
        self.sentences: list[str] = []
        self.fact_refs: list[str] = []
        self.limitations: list[str] = [LIMITATION_SYSTEM_COMPOSED]
        self.topics: frozenset[str] = frozenset()
        self.question: str = ""

    def fact(self, fact_id: str) -> GroundedFact | None:
        return self._facts.get(fact_id)

    def has_value(self, fact_id: str) -> bool:
        fact = self._facts.get(fact_id)
        return fact is not None and fact.value is not None

    def say(self, text: str, *fact_ids: str) -> None:
        self.sentences.append(text)
        for fact_id in fact_ids:
            if fact_id not in self.fact_refs:
                self.fact_refs.append(fact_id)

    def facts_of(self, kind: FactKind) -> list[GroundedFact]:
        return [fact for fact in self._facts.values() if fact.kind is kind]


def _cite(answer: _Answer, evidence: Sequence[EvidenceChunk]) -> list[dict[str, str]]:
    refs = [{"source_id": c.source_id, "chunk_id": c.chunk_id} for c in evidence[:MAX_CITED_CHUNKS]]
    if refs:
        answer.say("Các đoạn tài liệu đã duyệt liên quan đến câu hỏi được dẫn ở phần nguồn bên dưới.")
    else:
        answer.limitations.append(LIMITATION_NO_EVIDENCE)
    return refs


#: Fixed Vietnamese wording of the `crop_status` enum (baseline migration); an unknown
#: value falls back to the placeholder so the trusted renderer shows it verbatim.
_SEASON_STATUS_TEXT = {
    "planned": "Vụ đang ở trạng thái kế hoạch, chưa bắt đầu canh tác.",
    "active": "Vụ đang canh tác.",
    "harvested": "Vụ đã thu hoạch.",
    "closed": "Vụ đã kết thúc.",
    "cancelled": "Vụ đã bị huỷ.",
}


def _explain(answer: _Answer) -> None:
    """Only the topics the question asks about (all of them for "how is this season doing?");
    a topic with no recorded value is said to be missing, never skipped silently."""
    asked = answer.topics - {"national"}
    if "national" in answer.topics:
        _national(answer)
        folded = fold(answer.question)
        if not asked or not any(marker in folded for marker in _SEASON_MARKERS):
            return  # a national question is not answered with this season's numbers
    topics = asked or frozenset(TOPICS) - {"national"}
    if "status" in topics and answer.has_value("current.season.status"):
        status = answer.fact("current.season.status").value  # type: ignore[union-attr]
        answer.say(_SEASON_STATUS_TEXT.get(str(status), f"Trạng thái ghi nhận của vụ: {_p('current.season.status')}."),
                   "current.season.status")
    if "water" in topics:
        if answer.has_value("current.season.ipcc_water_regime"):
            answer.say(f"Chế độ nước ghi nhận theo phương pháp luận: {_p('current.season.ipcc_water_regime')}.",
                       "current.season.ipcc_water_regime")
        if answer.has_value("current.metrics.water_m3"):
            answer.say(f"Lượng nước tưới đã ghi nhận: {_p('current.metrics.water_m3')}.", "current.metrics.water_m3")
        elif answer.fact("current.metrics.water_m3") is not None:
            answer.say("Vụ chưa có đủ số liệu lượng nước tưới đã ghi nhận.", "current.metrics.water_m3")
    if "carbon" in topics or "mrv" in topics:
        if answer.has_value("current.carbon.total_co2e_kg"):
            answer.say(f"Tổng phát thải khí nhà kính đã tính cho vụ: {_p('current.carbon.total_co2e_kg')}.",
                       "current.carbon.total_co2e_kg")
        else:
            answer.limitations.append(LIMITATION_NO_CARBON)
            if asked:
                answer.say("Vụ chưa có kết quả tính phát thải đã lưu.")
        if "carbon" in topics and answer.has_value("current.metrics.co2e_per_kg"):
            answer.say(f"Cường độ phát thải trên sản lượng: {_p('current.metrics.co2e_per_kg')}.",
                       "current.metrics.co2e_per_kg")
        if "carbon" in asked and answer.has_value("current.carbon.total_co2e_kg"):
            _carbon_breakdown(answer)
    if "mrv" in asked:
        carbon = answer.fact("current.carbon.total_co2e_kg")
        if carbon is not None and carbon.provenance.get("mrv_compliant") is True:
            answer.say("Kết quả phát thải đã lưu được hệ thống đánh dấu đạt yêu cầu MRV.", carbon.fact_id)
        elif carbon is not None:
            # corrects a false premise ("why did it pass MRV?") instead of explaining it
            answer.say("Kết quả phát thải của vụ là ước tính theo hệ số mặc định và chưa đạt yêu cầu MRV.",
                       carbon.fact_id)
    if "yield" in topics:
        if answer.has_value("current.metrics.yield_kg"):
            answer.say(f"Sản lượng đã ghi nhận: {_p('current.metrics.yield_kg')}.", "current.metrics.yield_kg")
        elif answer.fact("current.metrics.yield_kg") is not None:
            answer.say("Vụ chưa ghi nhận sản lượng thu hoạch.", "current.metrics.yield_kg")
    if "fertilizer" in topics and asked:
        if answer.has_value("current.metrics.fertilizer_kg"):
            answer.say(f"Lượng phân bón đã ghi nhận: {_p('current.metrics.fertilizer_kg')}.",
                       "current.metrics.fertilizer_kg")
        elif answer.fact("current.metrics.fertilizer_kg") is not None:
            answer.say("Vụ chưa có đủ số liệu phân bón đã ghi nhận.", "current.metrics.fertilizer_kg")
    if "cost" in topics and asked:
        if answer.has_value("current.metrics.cost_per_kg"):
            answer.say(f"Chi phí trên sản lượng đã ghi nhận: {_p('current.metrics.cost_per_kg')}.",
                       "current.metrics.cost_per_kg")
        elif answer.fact("current.metrics.cost_per_kg") is not None:
            answer.say("Vụ chưa có đủ số liệu chi phí để tính chi phí trên sản lượng.", "current.metrics.cost_per_kg")
    if not answer.sentences:
        answer.say("Vụ này chưa có dữ liệu đã ghi nhận đủ để mô tả.")


def _carbon_breakdown(answer: _Answer) -> None:
    """Explain the stored total: one sentence per Carbon Engine breakdown line, then the method."""
    for fact in answer.facts_of(FactKind.CARBON_BREAKDOWN):
        source = str(fact.provenance.get("source") or "")
        label = (_BREAKDOWN_LABELS.get((source, str(fact.provenance.get("gas") or "")))
                 or ("nhiên liệu dùng cho máy móc" if source.startswith("fuel_") else None))
        if label and fact.value is not None:
            answer.say(f"Trong đó, {label}: {_p(fact.fact_id)}.", fact.fact_id)
    answer.say(_METHOD_SENTENCE)


def _national(answer: _Answer) -> None:
    """FAOSTAT national rice figures for the years asked (or the latest year). A year outside the
    data is said to be unavailable: never a guess, an interpolation or a projection."""
    if answer.fact(LAST_YEAR_ID) is None:
        answer.say(ANSWER_NATIONAL_UNAVAILABLE)
        return
    asked = asked_years(answer.question)
    years = [y for y in asked if answer.fact(year_fact_id(y, "year")) is not None]
    if len(years) < len(asked):
        answer.say(f"Bộ số liệu FAOSTAT của hệ thống chỉ có từ năm {_p(FIRST_YEAR_ID)} đến năm {_p(LAST_YEAR_ID)}; "
                   "năm được hỏi nằm ngoài khoảng này nên hệ thống không đưa ra số ước đoán hay dự báo.",
                   FIRST_YEAR_ID, LAST_YEAR_ID)
    if not asked:
        years = sorted(int(f.fact_id.split(".")[2]) for f in answer.facts_of(FactKind.REFERENCE_STATISTIC)
                       if f.fact_id.startswith(REFERENCE_PREFIX + ".") and f.fact_id.endswith(".year")
                       and f.fact_id.split(".")[2].isdigit())[-1:]
    for year in years:
        year_id, ch4_id = year_fact_id(year, "year"), year_fact_id(year, "ch4_kt")
        area_id, per_ha_id = year_fact_id(year, "harvested_area_ha"), year_fact_id(year, "ch4_kg_per_ha")
        answer.say(f"Theo FAOSTAT, phát thải khí mê-tan từ canh tác lúa của Việt Nam năm {_p(year_id)} là "
                   f"{_p(ch4_id)}.", year_id, ch4_id)
        if answer.has_value(area_id) and answer.has_value(per_ha_id):
            answer.say(f"Diện tích lúa thu hoạch cùng năm là {_p(area_id)}, tương đương khoảng {_p(per_ha_id)} "
                       "(hệ thống chia hai số đã công bố của cùng năm).", area_id, per_ha_id)
        else:
            answer.say("Bộ số liệu FAOSTAT này không có diện tích lúa thu hoạch của năm đó, nên hệ thống không "
                       "tính phát thải trên mỗi héc-ta và không tự điền số thiếu.", area_id)
    if not asked:
        answer.say(f"Đây là năm mới nhất trong bộ số liệu; có thể hỏi một năm cụ thể từ {_p(FIRST_YEAR_ID)} "
                   f"đến {_p(LAST_YEAR_ID)}.", FIRST_YEAR_ID, LAST_YEAR_ID)
    answer.limitations.append(LIMITATION_NATIONAL)


def _data_gap(answer: _Answer) -> None:
    if answer.fact("current.readiness.can_calculate") is not None:
        if answer.fact("current.readiness.can_calculate").value is True:  # type: ignore[union-attr]
            answer.say("Hệ thống đã có đủ dữ liệu đầu vào bắt buộc để tính phát thải cho vụ này.",
                       "current.readiness.can_calculate")
        else:
            answer.say("Hệ thống chưa thể tính phát thải cho vụ này vì còn thiếu dữ liệu đầu vào.",
                       "current.readiness.can_calculate")
    for fact in answer.facts_of(FactKind.CARBON_READINESS):
        if fact.fact_id.startswith("current.readiness.missing.") and fact.value is not None:
            # Carbon readiness labels are whole phrases ("Thiếu diện tích thửa", "Chưa ghi
            # sản lượng thu hoạch"); a "Còn thiếu:" prefix would read "Còn thiếu: Thiếu ...".
            answer.say(f"{_p(fact.fact_id)}.", fact.fact_id)
    for name, label in _COMPLETENESS_LABELS.items():
        fact_id = f"current.completeness.{name}"
        fact = answer.fact(fact_id)
        if fact is None:
            continue
        if fact.value is False:
            answer.say(f"Dữ liệu {label} của vụ chưa đầy đủ.", fact_id)
        elif fact.value is None:
            answer.say(f"Chưa xác định được mức đầy đủ của dữ liệu {label}.", fact_id)
    if not answer.sentences:
        answer.say("Hệ thống không ghi nhận dữ liệu còn thiếu cho vụ này.")


def _compare(answer: _Answer) -> None:
    if answer.has_value("current.metrics.co2e_per_kg"):
        answer.say(f"Cường độ phát thải trên sản lượng của vụ này: {_p('current.metrics.co2e_per_kg')}.",
                   "current.metrics.co2e_per_kg")
    named = 0
    for fact in answer.facts_of(FactKind.COMPARISON_SEASON):
        if named < MAX_COMPARISONS and fact.fact_id.endswith(".metrics.co2e_per_kg"):
            answer.say(f"Một vụ đối chiếu bạn được xem có cường độ phát thải trên sản lượng: {_p(fact.fact_id)}.",
                       fact.fact_id)
            named += 1
    for fact in answer.facts_of(FactKind.BENCHMARK):
        if named < MAX_COMPARISONS:
            answer.say(f"Mức tham chiếu đã công bố: {_p(fact.fact_id)}.", fact.fact_id)
            named += 1
    if not named:
        # A comparison basis exists (the orchestrator checked) but has no comparable value:
        # still reference one comparison fact so the answer is about the comparison.
        basis = (answer.facts_of(FactKind.COMPARISON_SEASON) + answer.facts_of(FactKind.BENCHMARK))[:1]
        for fact in basis:
            answer.say("Vụ đối chiếu chưa có đủ số liệu để đặt cạnh vụ này.", fact.fact_id)
    answer.limitations.append("Hệ thống chỉ đặt các số liệu cạnh nhau, không tự kết luận vụ nào tốt hơn.")


_COMPOSERS = {
    RagIntent.EXPLAIN: _explain,
    RagIntent.DATA_GAP: _data_gap,
    RagIntent.COMPARE: _compare,
    RagIntent.EVIDENCE: lambda answer: None,
}


class TrustedInformationalComposer:
    """`AnswerGenerator` for INFORMATIONAL capability only; no model, no I/O.

    Reads only `request.facts` (already restricted to INFORMATIONAL_SAFE facts by
    `GenerationInput`) and the retrieved chunks' ids. The question text and chunk content
    are never copied into the answer.
    """

    def generate(self, request: GenerationInput) -> Mapping[str, Any]:
        if request.capability is not GenerationCapability.INFORMATIONAL:
            raise GenerationUnavailable("the trusted composer only answers informational intents")
        compose = _COMPOSERS.get(request.intent)
        if compose is None:
            raise GenerationUnavailable(f"no informational composition for intent {request.intent}")
        topics, out_of_scope, generic = question_topics(request.question)
        if out_of_scope:
            return {"status": "insufficient_evidence", "answer": ANSWER_OUT_OF_SCOPE,
                    "limitations": [LIMITATION_SYSTEM_COMPOSED]}
        answer = _Answer(request.facts)
        answer.topics = topics
        answer.question = request.question
        if request.intent is RagIntent.EXPLAIN and not topics and not generic:
            # In scope but no recognised topic: never a silent generic answer -- say so first,
            # then summarize (a false refusal of "Vụ này ổn không?" helps nobody).
            answer.say(ANSWER_UNCLEAR_TOPIC)
        compose(answer)
        # Fact intents answer from the season's recorded data: a document that merely shares a
        # word with the question is not cited as if it answered it. Only EVIDENCE cites.
        evidence_refs = _cite(answer, request.evidence) if request.intent is RagIntent.EVIDENCE else []
        if request.intent is RagIntent.EVIDENCE and not evidence_refs:
            return {"status": "insufficient_evidence", "answer": LIMITATION_NO_EVIDENCE,
                    "limitations": [LIMITATION_SYSTEM_COMPOSED]}
        return {
            "status": "generated",
            "answer": " ".join(answer.sentences),
            "evidence_refs": evidence_refs,
            "fact_refs": [{"fact_id": fact_id} for fact_id in answer.fact_refs],
            "limitations": answer.limitations,
            "confidence": None,
        }


class CapabilityRoutedGenerator:
    """The only generator a composition root passes to `RagOrchestrator`.

    INFORMATIONAL always goes to the trusted composer; a provider adapter is reachable only
    for ACTION_PRODUCING, i.e. Core V1 WRITE authority (D1). Without one, action intents are
    `GenerationUnavailable` (503), never silently answered by something else.
    """

    def __init__(self, *, action: AnswerGenerator | None = None) -> None:
        self._informational = TrustedInformationalComposer()
        self._action = action

    @property
    def action_configured(self) -> bool:
        return self._action is not None

    def generate(self, request: GenerationInput) -> Mapping[str, Any]:
        if request.capability is GenerationCapability.INFORMATIONAL:
            return self._informational.generate(request)
        if self._action is None:
            raise GenerationUnavailable("no action generator is configured")
        return self._action.generate(request)
