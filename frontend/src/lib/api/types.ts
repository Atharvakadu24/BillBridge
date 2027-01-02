export type MembershipRole = "owner" | "accountant" | "viewer";

export interface OrganizationSummary {
  organization_id: string;
  organization_name: string;
  role: MembershipRole;
}

export interface OrganizationListResponse {
  organizations: OrganizationSummary[];
}

export interface LoginResponse {
  user_id: string;
  email: string;
  full_name: string | null;
}

export interface RegisterResponse {
  user_id: string;
  email: string;
  full_name: string | null;
  organization_id: string;
  organization_name: string;
  role: MembershipRole;
}

export interface ClientResponse {
  id: string;
  org_id: string;
  name: string;
  gstin: string | null;
  state_code: string | null;
  ledger_mapping: Record<string, unknown>;
  archived_at: string | null;
  created_at: string;
}

export interface ClientListResponse {
  clients: ClientResponse[];
  limit: number;
  offset: number;
}

export interface ClientCreatePayload {
  name: string;
  gstin?: string | null;
  state_code?: string | null;
  ledger_mapping?: Record<string, unknown>;
}

export interface DocumentUploadResponse {
  document_id: string;
  job_id: string;
  org_id: string;
  client_id: string;
  original_name: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  job_status: string;
  created_at: string;
  idempotent_replay: boolean;
}

export interface InvoiceLine {
  id: string;
  line_number: number;
  description: string | null;
  hsn_sac_code: string | null;
  quantity: string | null;
  unit: string | null;
  rate_paise: number | null;
  taxable_value_paise: number | null;
  tax_rate: string | null;
  cgst_amount_paise: number | null;
  sgst_amount_paise: number | null;
  igst_amount_paise: number | null;
  cess_amount_paise: number | null;
}

export interface InvoiceCorrection {
  id: string;
  corrected_by: string;
  previous_version: number;
  new_version: number;
  field_changes: Array<Record<string, unknown>>;
  line_changes: Array<Record<string, unknown>>;
  revalidation_status: string;
  created_at: string;
}

export interface InvoiceDecision {
  id: string;
  decision: "approved" | "rejected" | string;
  decided_by: string;
  previous_version: number;
  new_version: number;
  reason: string | null;
  created_at: string;
}

export interface ValidationFindingRecord {
  rule_code?: string;
  severity?: "error" | "warning" | "info" | string;
  status?: string;
  field_path?: string | null;
  message?: string;
  [key: string]: unknown;
}

export interface InvoiceSummary {
  id: string;
  org_id: string;
  client_id: string;
  document_id: string;
  status: string;
  version: number;
  routing_outcome: string;
  validation_status: string;
  has_manual_corrections: boolean;
  supplier_name: string | NoneOrString;
  supplier_gstin: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  grand_total_paise: number | null;
  currency: string | null;
  created_at: string;
  updated_at: string;
}

type NoneOrString = string | null;

export interface InvoiceListResponse {
  invoices: InvoiceSummary[];
  limit: number;
  offset: number;
}

export interface InvoiceDetail {
  id: string;
  org_id: string;
  client_id: string;
  document_id: string;
  extraction_result_id: string;
  grounding_result_id: string;
  validation_result_id: string;
  confidence_result_id: string;
  status: string;
  version: number;
  routing_outcome: string;
  validation_status: string;
  has_manual_corrections: boolean;
  revalidated_at: string | null;
  revalidated_version: number | null;
  approved_by: string | null;
  approved_at: string | null;
  rejected_by: string | null;
  rejected_at: string | null;
  rejection_reason: string | null;
  supplier_name: string | null;
  supplier_gstin: string | null;
  buyer_name: string | null;
  buyer_gstin: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  place_of_supply: string | null;
  taxable_total_paise: number | null;
  cgst_total_paise: number | null;
  sgst_total_paise: number | null;
  igst_total_paise: number | null;
  cess_total_paise: number | null;
  round_off_paise: number | null;
  grand_total_paise: number | null;
  currency: string | null;
  latest_revalidation_findings: ValidationFindingRecord[] | null;
  created_at: string;
  updated_at: string;
  lines: InvoiceLine[];
  correction_history: InvoiceCorrection[];
  decision_history: InvoiceDecision[];
}

export interface InvoiceLineCorrectionItem {
  description: string | null;
  hsn_sac_code: string | null;
  quantity: string | null;
  unit: string | null;
  rate: string | null;
  taxable_value: string | null;
  tax_rate: string | null;
  cgst_amount: string | null;
  sgst_amount: string | null;
  igst_amount: string | null;
  cess_amount: string | null;
}

export interface InvoiceCorrectionPayload {
  expected_version: number;
  supplier_name?: string | null;
  supplier_gstin?: string | null;
  buyer_name?: string | null;
  buyer_gstin?: string | null;
  invoice_number?: string | null;
  invoice_date?: string | null;
  place_of_supply?: string | null;
  taxable_total?: string | null;
  cgst_total?: string | null;
  sgst_total?: string | null;
  igst_total?: string | null;
  cess_total?: string | null;
  round_off?: string | null;
  grand_total?: string | null;
  currency?: string | null;
  line_items?: InvoiceLineCorrectionItem[];
}

export interface BoundingBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export type GroundingStatus = "grounded" | "ambiguous" | "ungrounded" | "missing";

export interface GroundingCandidate {
  matched_text: string;
  page_index: number;
  bboxes: BoundingBox[];
  ocr_confidence: number | null;
  match_method: "exact" | "normalized" | "fuzzy";
  similarity: number;
}

export interface FieldGroundingResult {
  field_path: string;
  proposed_value: string | null;
  status: GroundingStatus;
  matched_text: string | null;
  page_index: number | null;
  bboxes: BoundingBox[];
  ocr_confidence: number | null;
  match_method: "exact" | "normalized" | "fuzzy" | "none";
  ambiguity_reason: string | null;
  candidates: GroundingCandidate[];
}

export interface GroundingSummary {
  total_fields: number;
  grounded_count: number;
  ambiguous_count: number;
  ungrounded_count: number;
  missing_count: number;
}

export interface InvoiceGroundingResponse {
  invoice_id: string;
  document_id: string;
  grounding_result_id: string;
  schema_version: string;
  extraction_schema_version: string;
  preprocessing_schema_version: string;
  fields: FieldGroundingResult[];
  summary: GroundingSummary;
}

export interface DocumentSummaryResponse {
  document_id: string;
  org_id: string;
  client_id: string;
  uploaded_by: string;
  original_name: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  page_count: number | null;
  created_at: string;
  job_id: string | null;
  job_status: string | null;
  job_stage: string | null;
  last_error: string | null;
  invoice_id: string | null;
}

export interface DocumentListResponse {
  documents: DocumentSummaryResponse[];
  limit: number;
  offset: number;
}
