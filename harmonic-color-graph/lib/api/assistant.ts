import { API_BASE_PATH } from "@/lib/api/client"

export type AssistantCandidate = {
  chords: string[]
  score: number | null
  fact_ids: string[]
  color: Record<string, unknown> | null
  explanation: string | null
  source_tool: string
}
export type AssistantResponse = {
  route: "recommend" | "explain" | "generate" | "similar" | "compare" | "clarify"
  key: string | null
  message: string
  claims: { text: string; fact_ids: string[]; theory_labels: string[] }[]
  candidates: AssistantCandidate[]
  analysis_options: Record<string, unknown>[]
  playback: Record<string, unknown> | null
  fact_ids: string[]
  facts: Record<string, { tool: string; source?: string; subject?: string; count?: number | null }>
  tool_results: Record<string, unknown>
  errors: string[]
  fallback: boolean
}
export type CandidatePreview = {
  schema_version: 1
  candidates: { chords: string[]; fact_ids: string[]; source_tool: string }[]
  fact_ids: string[]
}
export type AssistantClaim = AssistantResponse["claims"][number]
export type AssistantStep = { node: string; status: "started" | "completed" }
export type AssistantEvent =
  | { kind: "step"; value: AssistantStep }
  | { kind: "candidates"; value: CandidatePreview }
  | { kind: "claim"; value: { index: number; claim: AssistantClaim } }
  | { kind: "partial"; value: string }
  | { kind: "final"; value: AssistantResponse }

export class AssistantQueryError extends Error {
  constructor(message: string, readonly status?: number) { super(message) }
}

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function eventPayload(kind: string, value: unknown): AssistantEvent | null {
  if (!object(value)) throw new AssistantQueryError("The assistant stream was incomplete.")
  if (kind === "step") {
    if (typeof value.node !== "string" || !["started", "completed"].includes(String(value.status))) {
      throw new AssistantQueryError("The assistant sent an invalid progress event.")
    }
    return { kind: "step", value: { node: value.node, status: value.status as AssistantStep["status"] } }
  }
  if (kind === "candidates") {
    const strings = (items: unknown, max: number, length: number): items is string[] =>
      Array.isArray(items) && items.length > 0 && items.length <= max &&
      items.every((item) => typeof item === "string" && item.length > 0 && item.length <= length)
    if (value.schema_version !== 1 || !strings(value.fact_ids, 1280, 200) ||
      !Array.isArray(value.candidates) || !value.candidates.length || value.candidates.length > 20 ||
      !value.candidates.every((item) => object(item) && strings(item.chords, 16, 80) &&
        strings(item.fact_ids, 64, 200) && item.fact_ids.every((id) => (value.fact_ids as string[]).includes(id)) &&
        typeof item.source_tool === "string" && item.source_tool.length > 0 && item.source_tool.length <= 80)) {
      throw new AssistantQueryError("The assistant sent invalid candidate data.")
    }
    return { kind: "candidates", value: value as CandidatePreview }
  }
  if (kind === "claim") {
    // Each claim already passed the server's grounding validator before it was sent.
    const strings = (items: unknown): items is string[] =>
      Array.isArray(items) && items.every((item) => typeof item === "string" && item.length > 0)
    if (typeof value.index !== "number" || !Number.isInteger(value.index) || value.index < 0 || value.index > 7 ||
      typeof value.text !== "string" || !value.text || value.text.length > 500 ||
      !strings(value.fact_ids) || !value.fact_ids.length || !strings(value.theory_labels)) {
      throw new AssistantQueryError("The assistant sent an invalid explanation claim.")
    }
    return { kind: "claim", value: { index: value.index, claim: { text: value.text, fact_ids: value.fact_ids, theory_labels: value.theory_labels } } }
  }
  if (kind === "partial") {
    if (typeof value.text !== "string") throw new AssistantQueryError("The assistant sent invalid text.")
    return { kind: "partial", value: value.text }
  }
  if (kind === "error") {
    const error = object(value.error) ? value.error : {}
    throw new AssistantQueryError(typeof error.message === "string" ? error.message : "The assistant could not complete this query.")
  }
  if (kind === "final") {
    const response = value.response
    if (!object(response) || typeof response.message !== "string" ||
      typeof response.route !== "string" || !Array.isArray(response.candidates) ||
      !Array.isArray(response.claims)) {
      throw new AssistantQueryError("The assistant sent an invalid result.")
    }
    return { kind: "final", value: response as AssistantResponse }
  }
  return null
}

/** Read frames across arbitrary network chunks, including CRLF and split UTF-8. */
export async function queryAssistant(
  query: string,
  onEvent: (event: AssistantEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`${API_BASE_PATH}/v2/ai/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ query }),
    signal,
  })
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null)
    const error = object(payload) && object(payload.error) ? payload.error : {}
    const message = typeof error.message === "string" ? error.message : "The assistant is temporarily unavailable."
    throw new AssistantQueryError(message, response.status)
  }
  if (!response.body) throw new AssistantQueryError("The assistant stream is unavailable.")

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""
  let kind = ""
  let data: string[] = []
  let finished = false
  let queryId: string | undefined
  function dispatch() {
    if (!data.length) { kind = ""; return }
    let payload: unknown
    try { payload = JSON.parse(data.join("\n")) }
    catch { throw new AssistantQueryError("The assistant sent invalid stream data.") }
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError")
    if (object(payload) && typeof payload.query_id === "string") {
      if (queryId !== undefined && payload.query_id !== queryId) {
        throw new AssistantQueryError("The assistant sent data for a different query.")
      }
      queryId = payload.query_id
    }
    if (kind === "candidates" && (!object(payload) || typeof payload.query_id !== "string")) {
      throw new AssistantQueryError("The assistant candidate event has no query identity.")
    }
    const event = eventPayload(kind, payload)
    if (event) {
      onEvent(event)
      if (event.kind === "final") finished = true
    }
    kind = ""
    data = []
  }
  try {
    while (true) {
      const { done, value } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      let end = buffer.indexOf("\n")
      while (end !== -1) {
        const line = buffer.slice(0, end).replace(/\r$/, "")
        buffer = buffer.slice(end + 1)
        if (!line) {
          dispatch()
          // A validated final frame terminates the application protocol.
          // Waiting for transport EOF can hang or reject an already delivered
          // result when a proxy keeps the connection open or closes it badly.
          if (finished) return
        }
        else if (line.startsWith("event:")) kind = line.slice(6).trim()
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart())
        end = buffer.indexOf("\n")
      }
      if (done) {
        if (buffer.trim()) throw new AssistantQueryError("The assistant stream ended mid-event.")
        if (data.length) dispatch()
        break
      }
    }
  } finally {
    void reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
  if (!finished) throw new AssistantQueryError("The assistant stream ended before a result arrived.")
}
