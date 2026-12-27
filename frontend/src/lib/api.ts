/**
 * Typed API client matching FastAPI backend schemas 1-for-1.
 * Decimal fields returned by Pydantic v2 are serialized as strings.
 */

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL?.trim() || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

// --- Domain Enums (matching app/db/models.py & app/schemas/chat.py) ---

export type PaymentMode = "upi" | "cash" | "unknown";
export type ExpenseStatus = "draft" | "verified" | "needs_review";
export type TransactionType =
  | "expense"
  | "reimbursement"
  | "refund"
  | "transfer"
  | "income"
  | "ignored";
export type BudgetPeriod = "week" | "month";

// --- Analytics Schemas (app/api/routes/analytics.py) ---

export interface CategorySpend {
  category: string;
  total: string;
}

export interface AnalyticsSummaryResponse {
  year: number;
  month: number;
  gross_spend: string;
  total_reimbursed: string;
  net_spend: string;
  upi_total: string;
  cash_total: string;
  unknown_total: string;
  category_breakdown: CategorySpend[];
  verified_through: string | null;
}

// --- Chat & Budget Schemas (app/schemas/chat.py) ---

export interface NudgeAlert {
  priority: number;
  type: string;
  message: string;
}

export interface ChatNudgesResponse {
  alerts: NudgeAlert[];
}

export interface CategoryTotal {
  category: string;
  total: string;
}

export interface TopExpense {
  id: string;
  amount: string;
  description: string;
  occurred_at: string;
}

export interface ChatSummaryResponse {
  period: BudgetPeriod;
  category_totals: CategoryTotal[];
  top_expenses: TopExpense[];
  budget_variance: string;
  pending_drafts: number;
  review: string;
}

export interface BudgetSettings {
  period: BudgetPeriod;
  spend_limit: string;
  created_at: string;
  updated_at: string;
}

export interface BudgetUpdatePayload {
  period?: BudgetPeriod;
  spend_limit?: string;
}

// --- Expense Schemas (app/schemas/expense.py) ---

export interface ExpenseCreatePayload {
  amount: string;
  occurred_at: string;
  description?: string;
  payment_mode?: PaymentMode;
  status?: ExpenseStatus;
  transaction_type?: TransactionType;
  category?: string | null;
  utr_id?: string | null;
  source?: string;
  is_split?: boolean;
  parent_transaction_id?: string | null;
}

export interface ExpenseResponse {
  id: string;
  amount: string;
  occurred_at: string;
  description: string;
  category: string | null;
  utr_id: string | null;
  source: string;
  payment_mode: PaymentMode;
  status: ExpenseStatus;
  is_deleted: boolean;
  transaction_type: TransactionType;
  is_split: boolean;
  parent_transaction_id: string | null;
}

// --- Error Handling ---

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

interface ValidationErrorItem {
  loc?: Array<string | number>;
  msg?: string;
}

function extractErrorMessage(status: number, body: unknown): string {
  if (typeof body === "object" && body !== null && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail.trim();
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const messages = detail
        .map((item) => {
          if (typeof item === "string") return item;
          if (typeof item === "object" && item !== null) {
            const err = item as ValidationErrorItem;
            const loc = Array.isArray(err.loc)
              ? err.loc.filter((part) => part !== "body").join(".")
              : "";
            if (loc && err.msg) return `${loc}: ${err.msg}`;
            if (err.msg) return err.msg;
          }
          return null;
        })
        .filter((msg): msg is string => Boolean(msg));
      if (messages.length > 0) {
        return messages.join("; ");
      }
    }
    if (typeof detail === "object" && detail !== null) {
      return JSON.stringify(detail);
    }
  }

  if (typeof body === "string" && body.trim()) {
    return body.trim();
  }

  switch (status) {
    case 400:
      return "Invalid request. Please check your input.";
    case 409:
      return "A conflicting record already exists.";
    case 413:
      return "Uploaded file exceeds the size limit.";
    case 422:
      return "Unable to process the submitted data.";
    case 502:
      return "Upstream AI service returned an error. Please try again.";
    case 503:
      return "Service is temporarily unavailable.";
    default:
      return `Request failed with status ${status}.`;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const isFormData = init.body instanceof FormData;
  if (!isFormData && init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      0,
      `Could not reach backend at ${API_BASE_URL}. Ensure the API server is running.`,
    );
  }

  const contentType = response.headers.get("content-type") ?? "";
  let body: unknown = null;
  if (response.status !== 204) {
    if (contentType.includes("application/json")) {
      body = await response.json().catch(() => null);
    } else {
      body = await response.text().catch(() => null);
    }
  }

  if (!response.ok) {
    throw new ApiError(response.status, extractErrorMessage(response.status, body), body);
  }

  return body as T;
}

// --- Phase 1 Endpoint Helpers ---

export interface AnalyticsQuery {
  year?: number;
  month?: number;
}

export function getAnalyticsSummary(
  query: AnalyticsQuery = {},
  signal?: AbortSignal,
): Promise<AnalyticsSummaryResponse> {
  const params = new URLSearchParams();
  if (query.year !== undefined) params.set("year", String(query.year));
  if (query.month !== undefined) params.set("month", String(query.month));
  const qs = params.toString();
  return request<AnalyticsSummaryResponse>(
    `/analytics/summary${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export function getNudges(signal?: AbortSignal): Promise<ChatNudgesResponse> {
  return request<ChatNudgesResponse>("/chat/nudges", { signal });
}

export function getChatSummary(
  period: BudgetPeriod,
  signal?: AbortSignal,
): Promise<ChatSummaryResponse> {
  const params = new URLSearchParams({ period });
  return request<ChatSummaryResponse>(`/chat/summary?${params.toString()}`, {
    signal,
  });
}

export function updateBudgetSettings(
  payload: BudgetUpdatePayload,
): Promise<BudgetSettings> {
  return request<BudgetSettings>("/chat/settings/budget", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function createExpense(
  payload: ExpenseCreatePayload,
): Promise<ExpenseResponse> {
  return request<ExpenseResponse>("/expenses", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function createExpensesFromVoice(
  audioBlob: Blob,
  filename: string,
): Promise<ExpenseResponse[]> {
  const formData = new FormData();
  formData.append("file", audioBlob, filename);
  return request<ExpenseResponse[]>("/expenses/voice", {
    method: "POST",
    body: formData,
  });
}

// --- Phase 2: Imports & Reconciliation Schemas (app/services/pdf_ingestion.py, app/api/routes/review.py) ---

export interface PdfIngestionSummary {
  total_rows: number;
  inserted: number;
  merged: number;
  skipped: number;
  needs_review: number;
  ignored: number;
  skipped_malformed_rows: number;
  parsed_debit_total: string;
  statement_total_debits: string | null;
  checksum_passed: boolean;
  discrepancy: string;
  needs_review_ids: string[];
}

export interface ReviewItemResponse {
  expense: ExpenseResponse;
  candidates: ExpenseResponse[];
}

export type ReviewResolveAction = "merge" | "keep_both";

export interface ReviewResolveRequest {
  action: ReviewResolveAction;
  target_draft_id?: string | null;
}

export interface ReviewResolveResponse {
  action: ReviewResolveAction;
  resolved_expense: ExpenseResponse;
  merged_or_deleted_id: string | null;
  verified_ids: string[];
}

// --- Phase 2 Endpoint Helpers ---

export function importPdfStatement(file: File): Promise<PdfIngestionSummary> {
  const formData = new FormData();
  formData.append("file", file, file.name);
  return request<PdfIngestionSummary>("/imports/pdf", {
    method: "POST",
    body: formData,
  });
}

export function getReviewQueue(
  signal?: AbortSignal,
): Promise<ReviewItemResponse[]> {
  return request<ReviewItemResponse[]>("/review", { signal });
}

export function resolveReviewItem(
  expenseId: string,
  payload: ReviewResolveRequest,
): Promise<ReviewResolveResponse> {
  return request<ReviewResolveResponse>(`/review/${expenseId}/resolve`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// --- Phase 3: Ledger & AI Assistant Schemas (app/api/routes/expenses.py, app/schemas/chat.py) ---

export interface ExpensesQuery {
  status?: ExpenseStatus;
  payment_mode?: PaymentMode;
  transaction_type?: TransactionType;
  start_date?: string;
  end_date?: string;
}

export interface ExpenseUpdatePayload {
  amount?: string;
  category?: string | null;
  occurred_at?: string;
  description?: string;
  utr_id?: string | null;
  source?: string;
  payment_mode?: PaymentMode;
  status?: ExpenseStatus;
  transaction_type?: TransactionType;
  is_split?: boolean;
  parent_transaction_id?: string | null;
  is_deleted?: boolean;
}

export interface ChatHistoryItem {
  role: "user" | "assistant";
  content: string;
}

export interface BudgetSnapshot {
  period: BudgetPeriod;
  spend_limit: string;
  current_period_spend: string;
  remaining_budget: string;
  today_logged_count: number;
  pending_draft_count: number;
}

export interface ChatResponse {
  reply: string;
  transcript: string | null;
  action_taken: string | null;
  budget_snapshot: BudgetSnapshot | null;
  status: string | null;
  is_deleted: boolean | null;
}

export interface SendChatMessagePayload {
  message?: string;
  transcript?: string;
  audio?: { blob: Blob; filename: string };
  history?: ChatHistoryItem[];
}

// --- Phase 3 Endpoint Helpers ---

export function getExpenses(
  params: ExpensesQuery = {},
  signal?: AbortSignal,
): Promise<ExpenseResponse[]> {
  const qs = new URLSearchParams();
  if (params.status) qs.set("status", params.status);
  if (params.payment_mode) qs.set("payment_mode", params.payment_mode);
  if (params.transaction_type)
    qs.set("transaction_type", params.transaction_type);
  if (params.start_date) qs.set("start_date", params.start_date);
  if (params.end_date) qs.set("end_date", params.end_date);
  const query = qs.toString();
  return request<ExpenseResponse[]>(`/expenses${query ? `?${query}` : ""}`, {
    signal,
  });
}

export function updateExpense(
  id: string,
  payload: ExpenseUpdatePayload,
): Promise<ExpenseResponse> {
  return request<ExpenseResponse>(`/expenses/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/**
 * Soft-deletes an expense via PATCH /expenses/{id} ({ is_deleted: true }).
 * Backend enforces soft-deletes only (no HTTP DELETE endpoint).
 */
export function deleteExpense(id: string): Promise<ExpenseResponse> {
  return updateExpense(id, { is_deleted: true });
}

/**
 * Links an incoming payback (reimbursement/income/refund) to a split parent expense.
 * Backend route takes parent_transaction_id in the URL path and reimbursement_id in the body.
 */
export function linkReimbursement(
  reimbursementId: string,
  parentTransactionId: string,
): Promise<ExpenseResponse> {
  return request<ExpenseResponse>(
    `/expenses/${parentTransactionId}/link-reimbursement`,
    {
      method: "POST",
      body: JSON.stringify({ reimbursement_id: reimbursementId }),
    },
  );
}

export function sendChatMessage(
  payload: SendChatMessagePayload,
): Promise<ChatResponse> {
  const formData = new FormData();
  if (payload.message && payload.message.trim()) {
    formData.append("message", payload.message.trim());
  }
  if (payload.transcript && payload.transcript.trim()) {
    formData.append("transcript", payload.transcript.trim());
  }
  if (payload.audio) {
    formData.append("audio", payload.audio.blob, payload.audio.filename);
  }
  if (payload.history && payload.history.length > 0) {
    formData.append("history", JSON.stringify(payload.history));
  }
  return request<ChatResponse>("/chat/chat", {
    method: "POST",
    body: formData,
  });
}
