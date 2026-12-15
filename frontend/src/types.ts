// Khớp hợp đồng agent-api (docs/API-SPEC.md)

export type Role = "viewer" | "analyst" | "admin";

export interface Session {
  username: string;
  role: Role;
  token: string;
}

export interface Interrupt {
  action: string;
  account_id: string;
  requested_vnd: number;
  reason: string;
  message: string;
}

export interface ChatResponse {
  thread_id: string;
  status: "done" | "approval_required";
  answer: string;
  tool_calls: string[];
  denied_tools: string[];
  interrupt?: Interrupt;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "error";
  content: string;
  toolCalls?: string[];
  deniedTools?: string[];
  interrupt?: Interrupt;
  decided?: "approved" | "rejected";
}

export interface Thread {
  id: string;
  title: string;
  updatedAt: number;
  messages: ChatMessage[];
}
