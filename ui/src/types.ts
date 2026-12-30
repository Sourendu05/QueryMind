// What the API sends, as far as the page uses it.

export type Role = "approver" | "viewer";
export type Row = Record<string, unknown>;

export interface Blocker extends Row {
  waiter_pid: number;
  blocker_pid: number;
}

export interface Proposal {
  action: "create_index" | "vacuum" | "analyze" | "reindex";
  table: string;
  columns: string[];
  index: string | null;
  why: string;
  test_query: string | null;
  handle: string | null; // "own": this case's own test query
  cost_before: number | null;
  cost_after: number | null;
  sql: string;
  approval_minutes: number;
}

export interface Execution {
  executed?: boolean;
  failed?: boolean;
  passed?: boolean | null;
  reason?: string | null;
  improvement_percent?: number;
  same_results?: boolean | null; // null: the data changed meanwhile
  before?: Row;
  after?: Row;
}

/** One health number. The value is empty when it could not be measured; reason says why. */
export interface Reading {
  name: string;
  unit: string;
  source: string;
  measured_at: string;
  status: "ok" | "unavailable";
  value: number | null;
  reason: string | null;
  limit: number | null;
  high: boolean;
}

export interface QueryCost {
  planner_cost: number | null;
  real_ms: number | null;
  expected_rows: number | null;
  real_rows: number | null;
  blocks_from_disk: number | null;
  blocks_from_memory: number | null;
}

export interface Case {
  case_id: string;
  status: string;
  working: boolean;
  stopping?: boolean;
  source?: string;
  expires_at?: string | null;
  database: string;
  question: string;
  diagnosis: {
    diagnosis: string;
    answer: string;
    evidence: string[];
    runbook_ids: string[];
    table: string | null;
    risk: string;
    trade_offs: string[];
  } | null;
  decision: { reasons: string[]; next_steps: string[] } | null;
  execution: Execution | null;
  proposal: Proposal | null;
  undo: string;
  follow_up: string | null;
  trace: { step: number; by: string; tool: string; reason: string | null }[] | null;
  queries?: Record<string, string>; // the text behind each query handle
  blockers: Blocker[] | null;
  lock_seen?: { at: string; rows: Blocker[] } | null; // it may have ended since
  plan: Row[] | null;
  query_cost?: QueryCost | null;
  health?: Reading[] | null;
  query_stats: Row[] | null;
  own_query: string | null;
  assumed: string[] | null;
  activity: { long_transactions: Row[]; waits: Row[] } | null;
  memory: Row | null;
  tables: Row[] | null;
  indexes: Row[] | null;
  replication: { status: string; reason: string | null; data: Row[] | null } | null;
  runbooks: { doc_id: string; version: string; text: string }[] | null;
}

export interface CaseInList {
  case_id: string;
  database: string;
  status: string;
  question: string;
  source: string;
  automatic: boolean;
  stopped: boolean;
  rejected: boolean;
  created_at: string;
  expires_at: string | null;
}

export interface AuditLine {
  id: number;
  at: string;
  actor: string;
  event: string;
  case_id: string | null;
  case_deleted: boolean;
  database: string | null;
  detail: Row;
}

export type ModeName = "watch" | "ask" | "auto";

export interface Database {
  name: string;
  connected: boolean;
  problem: string | null;
  ms: number | null;
  version?: string;
  standby?: boolean;
  connections_used?: number;
  connections_maximum?: number;
  encrypted?: boolean;
  query_statistics?: boolean;
  index_dry_run?: boolean;
  sql_box: boolean;
  can_change: boolean;
  warnings: string[];
  mode: ModeName;
  actions?: string[];
  daily_limit?: number | null;
  used_today?: number;
  expires_at?: string | null;
  note?: string | null;
  test_queries?: boolean;
}
