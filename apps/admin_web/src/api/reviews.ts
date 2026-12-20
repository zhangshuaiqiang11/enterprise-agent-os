import http from './http'

import type {
  ReviewTask,
  ReviewDecision,
  ReviewResult,
  ListResult,
} from '../types'

export async function getReviewsApi() {
  const { data } = await http.get<
    ListResult<ReviewTask>
  >('/ops/reviews')

  return data
}

export async function submitDecisionApi(
  threadId: string,
  decision: ReviewDecision,
) {
  const { data } = await http.post<ReviewResult>(
    `/ops/reviews/${encodeURIComponent(threadId)}/decision`,
    { decision },
  )

  return data
}