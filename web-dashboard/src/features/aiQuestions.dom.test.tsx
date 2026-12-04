// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import type { QuestionAnswer } from '../api/questions'

// A hand-rolled fake: Vitest 5 reports a rejected promise returned by a vi.fn() as
// unhandled even when the component catches it, so the calls are recorded here.
type Impl = (...args: any[]) => Promise<QuestionAnswer>
const fake = vi.hoisted(() => ({ calls: [] as any[][], queue: [] as Impl[], impl: (async () => { throw new Error('unset') }) as Impl }))
vi.mock('../api/questions', () => ({
  askSeasonQuestion: (...args: any[]) => { fake.calls.push(args); return (fake.queue.shift() ?? fake.impl)(...args) },
}))
const ask = {
  get calls() { return fake.calls },
  resolve(value: QuestionAnswer) { fake.impl = async () => value },
  returns(promise: Promise<QuestionAnswer>) { fake.impl = () => promise },
  once(impl: Impl) { fake.queue.push(impl) },
  implement(impl: Impl) { fake.impl = impl },
  reset() { fake.calls.length = 0; fake.queue.length = 0; fake.impl = async () => { throw new Error('unset') } },
}

import { FAOSTAT_SUGGESTION, QA_PRIVACY_NOTICE, QA_PRIVACY_NOTICE_RULES, QUESTION_TIMEOUT_MS, SeasonQuestionPanel } from './aiQuestions'
import { AiRuleRecommendationsCapability } from './aiQuestionsVisibility'

const answer = (over: Partial<QuestionAnswer> = {}): QuestionAnswer => ({
  status: 'generated', intent: 'explain', cropSeasonId: 's1',
  answer: 'Tổng phát thải khí nhà kính đã tính cho vụ: 2.900 kg CO2e.',
  limitations: ['Câu trả lời được hệ thống soạn từ dữ liệu đã ghi nhận và tài liệu đã duyệt; đây không phải lời khuyên canh tác.'],
  insufficientReason: null,
  citations: [{ sourceId: 'src', chunkId: 'c1', documentId: 'doc', documentVersion: 'v1', title: 'Hướng dẫn tưới AWD',
                section: 'Tưới nước', sourceType: 'guideline', url: 'https://example.invalid/awd', publishedAt: '2025-11-10' }],
  facts: [{ factId: 'current.carbon.total_co2e_kg', kind: 'carbon_total', value: 2900, unit: 'kg CO2e', source: 'carbon_service' }],
  recommendations: [], storedRecommendations: [], answerSource: 'system_composed', model: null,
  answerKind: 'carbon_engine', evidenceRequired: false, ...over,
})

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

beforeEach(() => ask.reset())
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllEnvs() })

describe('SeasonQuestionPanel', () => {
  it('sends only the question and intent, then shows answer, provenance, citations and facts', async () => {
    ask.resolve(answer())
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.change(screen.getByLabelText('Câu hỏi của bạn'), { target: { value: 'Vụ này thế nào?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi câu hỏi' }))
    expect(await screen.findByText(/2\.900 kg CO2e/)).toBeTruthy()
    expect(ask.calls[0].slice(0, 2)).toEqual(['s1', { question: 'Vụ này thế nào?', intent: 'explain' }])
    expect(ask.calls[0][2]).toBeInstanceOf(AbortSignal)
    expect(screen.getByText(/không dùng mô hình AI/)).toBeTruthy()
    const link = screen.getByRole('link', { name: /Mở nguồn/ })
    expect(link.getAttribute('href')).toBe('https://example.invalid/awd')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
    expect(screen.getByText(/current\.carbon\.total_co2e_kg/)).toBeTruthy()
  })

  it('a suggested question asks at once with its intent', async () => {
    ask.resolve(answer({ intent: 'data_gap' }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này còn thiếu dữ liệu gì?' }))
    await waitFor(() => expect(ask.calls[0]?.slice(0, 2)).toEqual(['s1', { question: 'Vụ này còn thiếu dữ liệu gì?', intent: 'data_gap' }]))
  })

  it('Enter submits; Shift+Enter does not', async () => {
    ask.resolve(answer())
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    const box = screen.getByLabelText('Câu hỏi của bạn')
    fireEvent.change(box, { target: { value: 'Câu hỏi' } })
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true })
    expect(ask.calls).toHaveLength(0)
    fireEvent.keyDown(box, { key: 'Enter' })
    await waitFor(() => expect(ask.calls).toHaveLength(1))
  })

  it('shows the approved privacy notice to farmers and managers, before any question is asked', () => {
    for (const audience of ['farmer', 'manager'] as const) {
      render(<SeasonQuestionPanel seasonId="s1" audience={audience} />)
      const note = screen.getByRole('note', { name: 'Thông báo quyền riêng tư' })
      expect(note.textContent).toBe(QA_PRIVACY_NOTICE)
      for (const phrase of ['không gửi nội dung câu hỏi đến mô hình AI bên ngoài', 'chưa cung cấp khuyến nghị canh tác tự động',
        'Nội dung câu hỏi không được lưu', 'chưa đạt yêu cầu MRV', 'báo cho quản trị viên HTX']) {
        expect(note.textContent).toContain(phrase)
      }
      expect(ask.calls).toHaveLength(0)
      cleanup()
    }
  })

  it('a manager is never offered the action intent', () => {
    render(<SeasonQuestionPanel seasonId="s1" audience="manager" />)
    expect(screen.queryByLabelText('Gợi ý hành động')).toBeNull()
    expect(screen.getByLabelText('Giải thích vụ')).toBeTruthy()
  })

  it('a farmer may choose it when the action tier is on; the server still decides', () => {
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" actionTier />)
    expect(screen.getByLabelText('Gợi ý hành động')).toBeTruthy()
  })

  it('READ-only build (default): a farmer is not offered the action intent', () => {
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    expect(screen.queryByLabelText('Gợi ý hành động')).toBeNull()
    expect(screen.getByLabelText('Giải thích vụ')).toBeTruthy()
  })

  it('READ-only build: an action question is not auto-routed to recommend and says why', async () => {
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.change(screen.getByLabelText('Câu hỏi của bạn'), { target: { value: 'Tôi nên làm gì để giảm phát thải?' } })
    expect(screen.getByText(/Giai đoạn thử nghiệm chưa có gợi ý hành động/)).toBeTruthy()
    expect(screen.queryByText(/chỉ dành cho nông hộ có quyền ghi/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Gửi câu hỏi' }))
    await waitFor(() => expect(ask.calls[0]?.[1]).toEqual({ question: 'Tôi nên làm gì để giảm phát thải?', intent: 'explain' }))
  })

  it('shows a loading state while waiting', async () => {
    const pending = deferred<QuestionAnswer>()
    ask.returns(pending.promise)
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này đang thế nào?' }))
    expect(await screen.findByRole('status', { name: 'Đang soạn câu trả lời' })).toBeTruthy()
    await act(async () => { pending.resolve(answer()) })
    expect(screen.queryByRole('status', { name: 'Đang soạn câu trả lời' })).toBeNull()
  })

  it('insufficient evidence is shown as such, with no citation invented', async () => {
    ask.resolve(answer({ status: 'insufficient_evidence', answer: 'Chưa có tài liệu đã duyệt đủ để trả lời câu hỏi này.',
                                   intent: 'evidence', answerKind: 'knowledge', evidenceRequired: true,
                                   citations: [], facts: [], insufficientReason: 'no_evidence_retrieved' }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: /tưới ngập khô xen kẽ/ }))
    expect(await screen.findByText(/Chưa có tài liệu đã duyệt nào khớp/)).toBeTruthy()
    expect(screen.queryByRole('link', { name: /Mở nguồn/ })).toBeNull()
  })

  it.each([
    [503, 'backend_not_configured', /chưa được bật/, false],
    [503, 'generation_unavailable', /chưa sẵn sàng/, false],
    [503, 'action_tier_disabled', /chỉ hỗ trợ câu hỏi giải thích/, false],
    [429, 'question_rate_limited', /hỏi quá nhiều câu/, false],
    [503, 'question_rate_limit_unavailable', /tạm thời chưa nhận câu hỏi/, false],
    [403, 'question_not_enabled', /chưa mở cho tài khoản này/, false],
    [404, 'not_found', /không có quyền/, false],
    [502, 'citation_mismatch', /kiểm tra nguồn dẫn/, true],
    [0, 'offline', /Không có kết nối/, true],
  ] as const)('error %s %s: a Vietnamese message, retry only when it can help', async (status, code, text, retry) => {
    ask.implement(async () => { throw new ApiError(status, code, 'internal detail') })
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này đang thế nào?' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toMatch(text)
    expect(!!screen.queryByRole('button', { name: 'Thử lại' })).toBe(retry)
    expect(alert.textContent).not.toContain('internal detail')
  })

  it('403 question_not_enabled from an open panel (cohort changed): one request, no retry, no automatic resend', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      ask.implement(async () => { throw new ApiError(403, 'question_not_enabled', 'internal detail') })
      render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
      fireEvent.click(screen.getByRole('button', { name: 'Vụ này đang thế nào?' }))
      expect((await screen.findByRole('alert')).textContent).toMatch(/chưa mở cho tài khoản này/)
      await act(async () => { vi.advanceTimersByTime(QUESTION_TIMEOUT_MS * 2) })
      expect(ask.calls).toHaveLength(1)
      expect(screen.queryByRole('button', { name: 'Thử lại' })).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('times out on its own and offers a retry with the same intent', async () => {
    vi.useFakeTimers()
    ask.implement((_s: string, _r: unknown, signal: AbortSignal) => new Promise((_res, rej) => {
      signal.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')))
    }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này còn thiếu dữ liệu gì?' }))
    await act(async () => { vi.advanceTimersByTime(QUESTION_TIMEOUT_MS + 1) })
    expect(screen.getByRole('alert').textContent).toMatch(/Quá thời gian/)
    ask.resolve(answer({ intent: 'data_gap' }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Thử lại' })) })
    expect(ask.calls[1][1]).toEqual({ question: 'Vụ này còn thiếu dữ liệu gì?', intent: 'data_gap' })
  })

  it('an answer for the previous season never appears after switching season', async () => {
    const first = deferred<QuestionAnswer>()
    ask.once(() => first.promise)
    const { rerender } = render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này đang thế nào?' }))
    rerender(<SeasonQuestionPanel seasonId="s2" audience="farmer" />)
    await act(async () => { first.resolve(answer({ cropSeasonId: 's1' })) })
    expect(screen.queryByText(/2\.900 kg CO2e/)).toBeNull()
    expect((ask.calls[0][2] as AbortSignal).aborted).toBe(true)
  })

  it('a newer question wins over a slower older one', async () => {
    const slow = deferred<QuestionAnswer>()
    ask.once(() => slow.promise); ask.once(async () => answer({ answer: 'Câu trả lời mới' }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này đang thế nào?' }))
    const box = screen.getByLabelText('Câu hỏi của bạn')
    fireEvent.change(box, { target: { value: 'Câu khác' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(await screen.findByText('Câu trả lời mới')).toBeTruthy()
    await act(async () => { slow.resolve(answer({ answer: 'Câu trả lời cũ' })) })
    expect(screen.queryByText('Câu trả lời cũ')).toBeNull()
  })

  // -- typed questions (not only the suggestion chips) -------------------------

  it('a typed question pre-selects the matching intent until the user picks one', async () => {
    ask.resolve(answer({ intent: 'data_gap' }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    const box = screen.getByLabelText('Câu hỏi của bạn')
    fireEvent.change(box, { target: { value: 'Ruộng tôi còn thiếu số liệu nào?' } })
    expect((screen.getByLabelText('Dữ liệu còn thiếu') as HTMLInputElement).checked).toBe(true)
    expect(screen.getByText(/theo nội dung câu hỏi/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Gửi câu hỏi' }))
    await waitFor(() => expect(ask.calls[0]?.[1]).toEqual({ question: 'Ruộng tôi còn thiếu số liệu nào?', intent: 'data_gap' }))
    // an explicit choice is never overridden by later typing
    fireEvent.click(screen.getByLabelText('So sánh'))
    fireEvent.change(box, { target: { value: 'Tài liệu nào nói về AWD?' } })
    expect((screen.getByLabelText('So sánh') as HTMLInputElement).checked).toBe(true)
  })

  it('a manager asking for an action is told it is farmer-only and never gets the action intent', () => {
    render(<SeasonQuestionPanel seasonId="s1" audience="manager" />)
    fireEvent.change(screen.getByLabelText('Câu hỏi của bạn'), { target: { value: 'HTX nên làm gì để giảm phát thải?' } })
    expect(screen.getByText(/chỉ dành cho nông hộ có quyền ghi/)).toBeTruthy()
    expect(screen.queryByLabelText('Gợi ý hành động')).toBeNull()
    expect((screen.getByLabelText('Giải thích vụ') as HTMLInputElement).checked).toBe(true)
  })

  // -- deterministic vs AI vs stored M05 ------------------------------------------

  it('a system-composed answer says it is a fixed template, not AI, and names the intent answered', async () => {
    ask.resolve(answer({ intent: 'data_gap' }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này còn thiếu dữ liệu gì?' }))
    expect(await screen.findByText('Hệ thống soạn — không dùng AI')).toBeTruthy()
    expect(screen.getByText(/mẫu cố định/)).toBeTruthy()
    expect(screen.getByText(/Loại câu hỏi: Dữ liệu còn thiếu/)).toBeTruthy()
    expect(screen.queryByText('Trợ lý AI viết')).toBeNull()
  })

  it('an AI explanation is labelled as such and tied to the stored M05 recommendation it explains', async () => {
    ask.resolve(answer({
      intent: 'recommend', answerSource: 'model_generated', model: 'm',
      answer: 'Tài liệu đã duyệt mô tả tưới ngập khô xen kẽ.',
      recommendations: [{ title: 'Cân nhắc tưới ngập khô xen kẽ', actions: ['Theo dõi mực nước'], ruleCode: 'water.awd_from_continuous_flooding' }],
      storedRecommendations: [{ ruleCode: 'water.awd_from_continuous_flooding', type: 'optimization', title: 'Chuyển sang tưới AWD', status: 'generated' }],
    }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" actionTier />)
    fireEvent.click(screen.getByLabelText('Gợi ý hành động'))
    fireEvent.change(screen.getByLabelText('Câu hỏi của bạn'), { target: { value: 'Tôi nên làm gì?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi câu hỏi' }))
    expect(await screen.findByText('Trợ lý AI viết')).toBeTruthy()
    expect(screen.getByText(/Dựa trên khuyến nghị đã lưu: Chuyển sang tưới AWD/)).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Khuyến nghị đã lưu của hệ thống quy tắc' })).toBeTruthy()
    expect(screen.queryByText(/mẫu cố định/)).toBeNull()
  })

  it('no stored rule: the action request is insufficient and shows no suggestion', async () => {
    ask.resolve(answer({
      status: 'insufficient_evidence', intent: 'recommend', insufficientReason: 'no_rule_signal', citations: [], facts: [],
      answer: 'Vụ này chưa có khuyến nghị nào do hệ thống quy tắc ghi nhận, nên trợ lý không đưa ra gợi ý hành động.',
    }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" actionTier />)
    fireEvent.click(screen.getByLabelText('Gợi ý hành động'))
    fireEvent.change(screen.getByLabelText('Câu hỏi của bạn'), { target: { value: 'Tôi nên làm gì?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi câu hỏi' }))
    expect(await screen.findByText(/chưa có khuyến nghị nào/)).toBeTruthy()
    expect(screen.queryByRole('heading', { name: /Trợ lý AI giải thích/ })).toBeNull()
  })

  it('Round 17: model-free recommend lists the stored rule outcomes with reason and Carbon Engine totals', async () => {
    ask.resolve(answer({ intent: 'recommend', status: 'generated', facts: [], citations: [],
      answer: 'Dưới đây là các khuyến nghị do hệ thống quy tắc của Carbon Engine tính từ dữ liệu đã ghi nhận của vụ.',
      storedRecommendations: [{ ruleCode: 'awd', type: 'optimization', title: 'Cân nhắc tưới AWD', status: 'generated',
                                reason: 'Vụ đang tưới ngập liên tục.', co2eBeforeKg: 2900, co2eAfterKg: 2300 }] }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" actionTier />)
    fireEvent.click(screen.getByRole('button', { name: 'Tôi nên làm gì để giảm phát thải cho vụ này?' }))
    expect(await screen.findByText('Cân nhắc tưới AWD')).toBeTruthy()
    expect(ask.calls[0][1]).toEqual({ question: 'Tôi nên làm gì để giảm phát thải cho vụ này?', intent: 'recommend' })
    expect(screen.getByText('Vụ đang tưới ngập liên tục.')).toBeTruthy()
    expect(screen.getByText(/2\.900 → 2\.300 kg CO2e/)).toBeTruthy()
    expect(screen.getByText('Hệ thống soạn — không dùng AI')).toBeTruthy()
    // Round 21: a Carbon Engine answer never claims that approved documents are missing.
    expect(screen.queryByText(/Chưa có tài liệu đã duyệt/)).toBeNull()
    expect(screen.getByText(/Nguồn trả lời: Carbon Engine/)).toBeTruthy()
    expect(screen.getByText('Câu trả lời lấy từ kết quả của Carbon Engine, không cần trích dẫn tài liệu.')).toBeTruthy()
  })

  it('Round 21: a journal answer says so; only a document answer says no approved document matched', async () => {
    ask.resolve(answer({ intent: 'data_gap', citations: [], answerKind: 'season_data', evidenceRequired: false,
      answer: 'Vụ này còn thiếu ngày thu hoạch.' }))
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này còn thiếu dữ liệu gì?' }))
    expect(await screen.findByText('Câu trả lời lấy từ nhật ký canh tác của vụ, không cần trích dẫn tài liệu.')).toBeTruthy()
    expect(screen.getByText(/Nguồn trả lời: Dữ liệu nhật ký nông hộ/)).toBeTruthy()
    expect(screen.queryByText(/Chưa có tài liệu đã duyệt/)).toBeNull()
  })

  it('Round 17: the action suggestion is never offered to a manager or a READ-only farmer', () => {
    render(<SeasonQuestionPanel seasonId="s1" audience="manager" actionTier />)
    expect(screen.queryByRole('button', { name: /Tôi nên làm gì/ })).toBeNull()
    cleanup()
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" actionTier={false} />)
    expect(screen.queryByRole('button', { name: /Tôi nên làm gì/ })).toBeNull()
  })

  it('Round 19: the FAOSTAT suggestion is hidden unless the build enables reference statistics', () => {
    vi.stubEnv('VITE_AI_QA_REFERENCE_STATISTICS_ENABLED', '')
    try {
      render(<SeasonQuestionPanel seasonId="s1" audience="farmer" actionTier={false} />)
      expect(screen.queryByRole('button', { name: FAOSTAT_SUGGESTION })).toBeNull()
      expect(screen.queryByText(/số liệu thống kê FAOSTAT/)).toBeNull()
    } finally { vi.unstubAllEnvs() }
  })

  it('Round 17: a FAOSTAT answer names its statistical source, apart from documents', async () => {
    vi.stubEnv('VITE_AI_QA_REFERENCE_STATISTICS_ENABLED', 'true')
    ask.resolve(answer({ citations: [], answerKind: 'reference_statistics',
      answer: 'Theo FAOSTAT, phát thải khí mê-tan từ canh tác lúa của Việt Nam năm 2019 là 1.315,193 kt CH4.',
      facts: [{ factId: 'reference.faostat_vn_rice.2019.ch4_kt', kind: 'reference_statistic', value: 1315.193,
                unit: 'kt CH4', source: 'faostat',
                provenance: { source: 'FAOSTAT (FAO)', dataset: 'Rice cultivation, Viet Nam', method: 'FAO TIER 1',
                              emission_flag: 'Estimated value' } }] }))
    render(<SeasonQuestionPanel seasonId="s1" audience="manager" />)
    fireEvent.click(screen.getByRole('button', { name: 'Phát thải mê-tan từ lúa của Việt Nam năm 2019 theo FAOSTAT?' }))
    expect(await screen.findByText('Nguồn số liệu thống kê')).toBeTruthy()
    expect(screen.getByText('FAOSTAT (FAO) · Rice cultivation, Viet Nam · FAO TIER 1 · giá trị ước tính')).toBeTruthy()
    expect(screen.getByText('Câu trả lời lấy từ số liệu thống kê công khai, không cần trích dẫn tài liệu.')).toBeTruthy()
    expect(screen.queryByText(/Chưa có tài liệu đã duyệt/)).toBeNull()
  })

  it('unmount (sign-out / identity change remounts the tree) aborts and drops the answer', async () => {
    const pending = deferred<QuestionAnswer>()
    ask.returns(pending.promise)
    const { unmount } = render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    fireEvent.click(screen.getByRole('button', { name: 'Vụ này đang thế nào?' }))
    unmount()
    expect((ask.calls[0][2] as AbortSignal).aborted).toBe(true)
    render(<SeasonQuestionPanel seasonId="s1" audience="farmer" />)
    await act(async () => { pending.resolve(answer()) })
    expect(screen.queryByText(/2\.900 kg CO2e/)).toBeNull()
  })

  describe('Round 18: rule recommendations only for accounts the server lists', () => {
    afterEach(() => vi.unstubAllEnvs())
    const panel = (capability: boolean, audience: 'farmer' | 'manager' = 'farmer') => render(
      <AiRuleRecommendationsCapability.Provider value={capability}>
        <SeasonQuestionPanel seasonId="s1" audience={audience} />
      </AiRuleRecommendationsCapability.Provider>)
    const notice = () => screen.getByRole('note', { name: 'Thông báo quyền riêng tư' }).textContent

    it('build flag on + listed farmer: action intent and the rules notice', () => {
      vi.stubEnv('VITE_AI_QA_RULE_RECOMMENDATIONS_ENABLED', 'true')
      panel(true)
      expect(screen.getByLabelText('Gợi ý hành động', { exact: true })).toBeTruthy()
      expect(notice()).toBe(QA_PRIVACY_NOTICE_RULES)
      expect(notice()).not.toContain('chưa cung cấp khuyến nghị canh tác tự động')
      for (const phrase of ['không gửi nội dung câu hỏi đến mô hình AI bên ngoài', 'không phải khuyến nghị canh tác chính thức',
        'Nội dung câu hỏi không được lưu', 'chưa đạt yêu cầu MRV', 'báo cho quản trị viên HTX']) expect(notice()).toContain(phrase)
    })

    it.each([
      ['build flag on, account not listed', 'true', false, 'farmer'],
      ['account listed, build flag off', 'false', true, 'farmer'],
      ['manager, even if listed', 'true', true, 'manager'],
    ] as const)('%s: no action intent and the approved notice unchanged', (_name, flag, capability, audience) => {
      vi.stubEnv('VITE_AI_QA_RULE_RECOMMENDATIONS_ENABLED', flag)
      panel(capability, audience)
      expect(screen.queryByLabelText('Gợi ý hành động', { exact: true })).toBeNull()
      expect(screen.queryByText('Tôi nên làm gì để giảm phát thải cho vụ này?')).toBeNull()
      expect(notice()).toBe(QA_PRIVACY_NOTICE)
    })
  })
})
