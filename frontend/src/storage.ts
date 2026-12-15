// Tiện ích trình duyệt: nhớ phiên đăng nhập và danh sách thread theo người dùng.
// Nguồn sự thật của hội thoại là checkpoint Postgres phía agent-api; đây chỉ là bản hiển thị.
import type { Session, Thread } from "./types";

const SESSION_KEY = "day28.session";
const threadsKey = (user: string) => `day28.threads.${user}`;

function safeGet<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function safeSet(key: string, value: unknown): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode / storage bị chặn */
  }
}

export const loadSession = () => safeGet<Session | null>(SESSION_KEY, null);
export const saveSession = (s: Session | null) => safeSet(SESSION_KEY, s);
export const loadThreads = (user: string) => safeGet<Thread[]>(threadsKey(user), []);
export const saveThreads = (user: string, threads: Thread[]) => safeSet(threadsKey(user), threads);
