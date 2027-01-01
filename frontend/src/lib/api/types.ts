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
  rate_paise: number | null;
  taxable_value_paise: number | null;
  tax_rate: string | null;
  cgst_amount_paise: number | null;
  sgst_amount_paise: number | null;
  igst_amount_paise: number | null;
  cess_amount_paise: number | null;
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
  taxable_total_paise?: number | null;
  cgst_total_paise?: number | null;
  sgst_total_paise?: number | null;
  igst_total_paise?: number | null;
  cess_total_paise?: number | null;
  round_off_paise?: number | null;
  grand_total_paise?: number | null;
  line_items?: InvoiceLineCorrectionItem[];
}
