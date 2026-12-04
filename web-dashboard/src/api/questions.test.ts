import { afterEach, describe, expect, it, vi } from 'vitest'
import { setAccessToken, setWriteListener } from './client'
import { askSeasonQuestion, mapAnswer } from './questions'

const BODY = {
  status: 'generated', intent: 'explain', mode: 'ask', crop_season_id: 's1', answer: 'Trả lời',
  citations: [{ source_id: 's', chunk_id: 'c', document_id: 'd', title: 'T', source_type: 'guideline',
                url: 'javascript:alert(1)' }],
  trusted_facts: [], limitations: [], provenance: { answer_source: 'system_composed', llm_calls: 0, persisted: false },
}

describe('askSeasonQuestion', () => {
  afterEach(() => { vi.unstubAllGlobals(); setAccessToken(null); setWriteListener(null) })

  it('POSTs only question + intent with the user JWT, and does not mark cached reads stale', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(BODY), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock); setAccessToken('user-jwt')
    const onWrite = vi.fn(); setWriteListener(onWrite)
    await askSeasonQuestion('s1', { question: 'Q', intent: 'explain' })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toMatch(/\/v1\/crop-seasons\/s1\/questions$/)
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({ question: 'Q', intent: 'explain' })
    expect(init.headers.get('Authorization')).toBe('Bearer user-jwt')
    expect(onWrite).not.toHaveBeenCalled()
  })

  it('a what-if question carries its scenario', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(BODY), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await askSeasonQuestion('s1', { question: 'Q', intent: 'what_if', whatIfScenario: 'awd' })
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ question: 'Q', intent: 'what_if', what_if_scenario: 'awd' })
  })

  it('never offers a non-https citation link', () => {
    expect(mapAnswer(BODY).citations[0].url).toBeNull()
    expect(mapAnswer({ ...BODY, citations: [{ ...BODY.citations[0], url: 'https://example.invalid/x' }] }).citations[0].url)
      .toBe('https://example.invalid/x')
  })

  it('maps the stored M05 rule outcomes apart from the generated suggestions', () => {
    const mapped = mapAnswer({ ...BODY, signals: [{ rule_code: 'data.completeness.water', type: 'data_task',
                                                    title: 'Bổ sung lượng nước tưới', status: 'generated', reason: 'x' }] })
    expect(mapped.storedRecommendations).toEqual([{ ruleCode: 'data.completeness.water', type: 'data_task',
                                                    title: 'Bổ sung lượng nước tưới', status: 'generated',
                                                    reason: 'x', co2eBeforeKg: null, co2eAfterKg: null }])
    expect(mapAnswer(BODY).storedRecommendations).toEqual([])
  })

  it('keeps the Carbon Engine before/after totals of a stored rule outcome only when they are numbers', () => {
    const mapped = mapAnswer({ ...BODY, signals: [
      { rule_code: 'awd', type: 'optimization', title: 'T', co2e_total_kg_before: 2900, co2e_total_kg_after: 2300 },
      { rule_code: 'b', type: 'optimization', title: 'T', co2e_total_kg_before: '1', co2e_total_kg_after: null },
    ] })
    expect(mapped.storedRecommendations.map((s) => [s.co2eBeforeKg, s.co2eAfterKg])).toEqual([[2900, 2300], [null, null]])
  })

  it('maps the trusted provenance of a reference statistic', () => {
    const mapped = mapAnswer({ ...BODY, trusted_facts: [{ fact_id: 'reference.faostat_vn_rice.2019.ch4_kt',
      kind: 'reference_statistic', value: 1315.193, unit: 'kt CH4', source: 'faostat',
      provenance: { source: 'FAOSTAT (FAO)', method: 'FAO TIER 1' } }] })
    expect(mapped.facts[0].provenance).toEqual({ source: 'FAOSTAT (FAO)', method: 'FAO TIER 1' })
  })

  it('Round 21: maps answer_kind + evidence_required, and derives them from an older server body', () => {
    expect(mapAnswer({ ...BODY, answer_kind: 'carbon_engine', evidence_required: false }))
      .toMatchObject({ answerKind: 'carbon_engine', evidenceRequired: false })
    expect(mapAnswer({ ...BODY, intent: 'evidence', answer_kind: 'knowledge', evidence_required: true }))
      .toMatchObject({ answerKind: 'knowledge', evidenceRequired: true })
    expect(mapAnswer({ ...BODY, answer_kind: 'something_else' })).toMatchObject({ answerKind: null, evidenceRequired: false })
    // no answer_kind (server before Round 21): same rule as backend rag_qa.ANSWER_KINDS
    expect(mapAnswer({ ...BODY, intent: 'data_gap' })).toMatchObject({ answerKind: 'season_data', evidenceRequired: false })
    expect(mapAnswer({ ...BODY, intent: 'evidence' })).toMatchObject({ answerKind: 'knowledge', evidenceRequired: true })
    expect(mapAnswer({ ...BODY, intent: 'recommend', signals: [{ rule_code: 'awd', type: 'optimization' }] }))
      .toMatchObject({ answerKind: 'carbon_engine', evidenceRequired: false })
    expect(mapAnswer({ ...BODY, intent: 'recommend', provenance: { answer_source: 'model_generated' } }))
      .toMatchObject({ answerKind: 'knowledge', evidenceRequired: true })
  })

  it('maps the error envelope', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(
      { detail: { error: { code: 'generation_unavailable', message: 'm' } } }), { status: 503 })))
    await expect(askSeasonQuestion('s1', { question: 'Q', intent: 'recommend' }))
      .rejects.toMatchObject({ status: 503, code: 'generation_unavailable' })
  })
})
